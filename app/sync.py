"""Один полный проход синхронизации CSV с остатками FBS."""
import logging
import time
from datetime import datetime, timezone

from app.csv_reader import CsvValidationError, read_stocks
from app.wb_client import WBAPIError, WBClient


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _build_targets(stocks, barcode_map):
    """Build one update per chrtId, rejecting ambiguous barcode aliases."""
    by_chrt_id = {}
    for barcode, chrt_id in barcode_map.items():
        by_chrt_id.setdefault(chrt_id, []).append(barcode)

    if not stocks:
        return [
            (", ".join(sorted(barcodes)), chrt_id, 0)
            for chrt_id, barcodes in sorted(by_chrt_id.items())
        ]

    missing = sorted(set(stocks) - set(barcode_map))
    if missing:
        preview = ", ".join(missing[:20])
        suffix = "..." if len(missing) > 20 else ""
        raise RuntimeError(
            f"Не найдены карточки WB для {len(missing)} баркодов: "
            f"{preview}{suffix}. Обновления не отправлялись."
        )

    targets = []
    ambiguous = []
    for chrt_id, barcodes in sorted(by_chrt_id.items()):
        present = sorted(barcode for barcode in barcodes if barcode in stocks)
        if not present:
            continue

        if len(barcodes) > 1:
            absent = sorted(set(barcodes) - set(present))
            if absent:
                ambiguous.append(
                    f"chrtId {chrt_id}: в CSV есть {', '.join(present)}, "
                    f"отсутствуют {', '.join(absent)}"
                )
                continue

            amounts = {stocks[barcode] for barcode in present}
            if len(amounts) > 1:
                details = ", ".join(
                    f"{barcode}={stocks[barcode]}" for barcode in present
                )
                ambiguous.append(f"chrtId {chrt_id}: разные остатки ({details})")
                continue

        targets.append((", ".join(present), chrt_id, stocks[present[0]]))

    if ambiguous:
        preview = "; ".join(ambiguous[:10])
        suffix = "..." if len(ambiguous) > 10 else ""
        raise RuntimeError(
            "Неоднозначное соответствие баркодов и chrtId. "
            "Синхронизация остановлена до отправки изменений: "
            f"{preview}{suffix}"
        )

    return targets


def run_sync(config, logger=None, dry_run=None):
    logger = logger or logging.getLogger("sync")
    started = time.monotonic()
    result = {
        "status": "running",
        "started_at": utc_now(),
        "finished_at": None,
        "duration_seconds": None,
        "total": 0,
        "updated": 0,
        "errors": [],
        "message": "",
    }

    # Manual checks and --once can force dry_run=True. Scheduled writes require
    # BOTH DRY_RUN=false and ALLOW_REAL_WRITES=true (two explicit opt-ins).
    real_writes_authorized = (
        not getattr(config, "DRY_RUN", True)
        and getattr(config, "ALLOW_REAL_WRITES", False)
    )
    # An explicit dry_run=True can only make execution safer; False never
    # bypasses the two configuration switches.
    dry_run = dry_run is True or not real_writes_authorized

    try:
        stocks = read_stocks(config.STOCKS_CSV)
        is_empty_export = len(stocks) == 0

        client = WBClient(
            token=config.TOKEN,
            marketplace_url=config.MARKETPLACE_URL,
            content_url=config.CONTENT_URL,
            timeout=config.REQUEST_TIMEOUT,
            logger=logging.getLogger("wb"),
        )
        barcode_map = client.get_barcode_map()

        if is_empty_export:
            logger.warning(
                "Получен корректный пустой CSV с заголовком. "
                "Подготовлено обнуление остатков всех уникальных размеров карточек продавца."
            )

        targets = _build_targets(stocks, barcode_map)
        result["total"] = len(targets)

        if dry_run:
            for index, (barcode, chrt_id, amount) in enumerate(targets, start=1):
                logger.info(
                    "DRY RUN %s/%s barcodes=%s chrtId=%s amount=%s; PUT пропущен",
                    index, len(targets), barcode, chrt_id, amount,
                )
            result["status"] = "completed"
            result["message"] = (
                f"Проверка завершена в DRY_RUN. Подготовлено обновлений: "
                f"{len(targets)}. Запросы изменения остатков не отправлялись."
            )
        else:
            logger.warning(
                "DRY_RUN отключён и ALLOW_REAL_WRITES=true: разрешены реальные PUT-запросы."
            )
            for index, (barcode, chrt_id, amount) in enumerate(targets, start=1):
                try:
                    response = client.update_stock(
                        config.WAREHOUSE_ID, chrt_id, amount
                    )
                    result["updated"] += 1
                    logger.info(
                        "STOCK UPDATED %s/%s barcodes=%s chrtId=%s amount=%s http=%s",
                        index, len(targets), barcode, chrt_id, amount,
                        response.status_code,
                    )
                except WBAPIError as error:
                    message = (
                        f"Баркоды {barcode}, chrtId {chrt_id}, остаток {amount}: {error}"
                    )
                    result["errors"].append(message)
                    logger.error("%s", message)
                    if error.status_code in (401, 403):
                        raise RuntimeError(
                            f"Остановка прохода: API отклонил авторизацию (HTTP "
                            f"{error.status_code}). Проверьте токен и его категории."
                        ) from error
                except Exception as error:
                    message = (
                        f"Баркоды {barcode}, chrtId {chrt_id}, остаток {amount}: {error}"
                    )
                    result["errors"].append(message)
                    logger.exception("Ошибка при обновлении остатка: %s", message)

            result["status"] = "completed" if not result["errors"] else "completed_with_errors"
            result["message"] = (
                "Синхронизация завершена"
                if not result["errors"]
                else f"Синхронизация завершена с ошибками: {len(result['errors'])}"
            )
    except CsvValidationError as error:
        result["status"] = "failed"
        result["errors"].extend(error.errors)
        result["message"] = "CSV не прошёл проверку. В WB ничего не отправлялось."
        logger.error("%s", result["message"])
        for item in error.errors:
            logger.error("CSV: %s", item)
    except Exception as error:
        result["status"] = "failed"
        result["errors"].append(str(error))
        result["message"] = str(error)
        logger.exception("Синхронизация прервана")

    result["finished_at"] = utc_now()
    result["duration_seconds"] = round(time.monotonic() - started, 2)
    logger.info(
        "SYNC FINISHED status=%s updated=%s/%s errors=%s duration=%ss",
        result["status"], result["updated"], result["total"],
        len(result["errors"]), result["duration_seconds"],
    )
    return result
