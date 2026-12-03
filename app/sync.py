"""Один полный проход синхронизации CSV с остатками FBS."""
import logging
import time
from datetime import datetime, timezone

from app.csv_reader import CsvValidationError, read_stocks
from app.wb_client import WBAPIError, WBClient


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run_sync(config, logger=None):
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
                "Получен корректный CSV только с заголовком. "
                "Запускается обнуление остатков всех размеров в карточках продавца."
            )
            targets = [(barcode, chrt_id, 0) for barcode, chrt_id in barcode_map.items()]
        else:
            missing = sorted(set(stocks) - set(barcode_map))
            if missing:
                preview = ", ".join(missing[:20])
                suffix = "..." if len(missing) > 20 else ""
                raise RuntimeError(
                    f"Не найдены карточки WB для {len(missing)} баркодов: "
                    f"{preview}{suffix}. Обновления не отправлялись."
                )
            targets = [
                (barcode, barcode_map[barcode], amount)
                for barcode, amount in stocks.items()
            ]

        result["total"] = len(targets)
        for index, (barcode, chrt_id, amount) in enumerate(targets, start=1):
            try:
                response = client.update_stock(
                    config.WAREHOUSE_ID, chrt_id, amount
                )
                result["updated"] += 1
                logger.info(
                    "STOCK UPDATED %s/%s barcode=%s chrtId=%s amount=%s http=%s",
                    index, len(targets), barcode, chrt_id, amount,
                    response.status_code,
                )
            except WBAPIError as error:
                message = (
                    f"Баркод {barcode}, chrtId {chrt_id}, остаток {amount}: {error}"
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
                    f"Баркод {barcode}, chrtId {chrt_id}, остаток {amount}: {error}"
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
