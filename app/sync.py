"""Синхронизация остатков FBS по складам, заказов и маркировки."""
import hashlib
import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from app.csv_reader import CsvValidationError, read_stocks
from app.wb_client import WBAPIError, WBClient


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_marking_state(path):
    file_path = Path(path)
    if not file_path.is_file():
        return {"eligible_orders": {}, "used_codes": []}
    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("state must be object")
        data.setdefault("eligible_orders", {})
        data.setdefault("used_codes", [])
        return data
    except (OSError, ValueError) as error:
        raise RuntimeError(f"Не удалось прочитать состояние маркировки {file_path}: {error}")


def _save_marking_state(path, state):
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = file_path.with_suffix(file_path.suffix + ".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(file_path)


def _load_marking_codes(path):
    file_path = Path(path)
    if not file_path.is_file():
        return {}
    codes = {}
    # GS1 uses ASCII group separator (\x1d) inside DataMatrix codes.
    # splitlines() treats it as a line break and corrupts the SGTIN.
    # Split only on actual newline characters.
    for line_number, raw in enumerate(file_path.read_text(encoding="utf-8-sig").split("\n"), 1):
        code = raw.strip()
        if not code:
            continue
        match = re.search(r"01(\d{14})", code)
        if not match:
            raise RuntimeError(f"Файл маркировки: строка {line_number} не содержит AI (01) с GTIN-14")
        barcode = match.group(1)[1:]
        codes.setdefault(barcode, [])
        if code not in codes[barcode]:
            codes[barcode].append(code)
    return codes


def _order_article(order):
    product = order.get("product") or {}
    return str(order.get("article") or product.get("article") or "").strip()


def _order_skus(order):
    product = order.get("product") or {}
    return [str(value).strip() for value in (order.get("skus") or product.get("skus") or [])]


def _meta_sgtin_values(meta_details):
    values = set()
    for item in meta_details or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or item.get("type") or "").lower()
        if key == "sgtin" and item.get("value"):
            raw_value = item["value"]
            if isinstance(raw_value, list):
                values.update(str(value) for value in raw_value if value)
            else:
                values.add(str(raw_value))
    return values


def _code_fingerprint(code):
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _meta_has_sgtin_slot(meta_details):
    return any(
        isinstance(item, dict)
        and str(item.get("key") or item.get("type") or "").lower() == "sgtin"
        for item in (meta_details or [])
    )




def _build_targets(stocks, barcode_map, warehouse_map, order_counts, logger, missing_report=None):
    unknown = sorted(stocks.warehouse_names - set(warehouse_map))
    if unknown:
        raise RuntimeError(
            "В CSV обнаружены неизвестные склады: " + ", ".join(unknown) +
            ". Для них не будут отправляться обновления."
        )

    by_warehouse_chrt = {}
    missing_barcodes = []
    for (warehouse_name, barcode), amount in stocks.items():
        chrt_id = barcode_map.get(barcode)
        if chrt_id is None:
            missing_barcodes.append(f"{barcode} (склад {warehouse_name})")
            continue
        by_warehouse_chrt.setdefault((warehouse_name, chrt_id), []).append((barcode, amount))
    if missing_barcodes:
        missing_barcodes = sorted(missing_barcodes)
        if missing_report is not None:
            missing_report.extend(missing_barcodes)
        preview = ", ".join(missing_barcodes[:20])
        suffix = "..." if len(missing_barcodes) > 20 else ""
        logger.warning(
            "Пропущено %s записей CSV без карточек WB: %s%s. "
            "Они исключены из расчёта; сопоставленные товары продолжают обрабатываться.",
            len(missing_barcodes), preview, suffix,
        )

    targets = []
    for (warehouse_name, chrt_id), items in sorted(by_warehouse_chrt.items()):
        amounts = {amount for _, amount in items}
        if len(amounts) > 1:
            details = ", ".join(f"{barcode}={amount}" for barcode, amount in items)
            logger.error(
                "Конфликт баркодов одного chrtId: склад '%s', chrtId %s, %s. "
                "Для безопасности остаток установлен в 0.",
                warehouse_name, chrt_id, details,
            )
            stock_amount = 0
        else:
            stock_amount = items[0][1]
        warehouse_id = str(warehouse_map[warehouse_name])
        ordered = order_counts.get((warehouse_id, int(chrt_id)), 0)
        final_amount = max(0, int(stock_amount) - int(ordered))
        targets.append({
            "warehouse": warehouse_name,
            "warehouse_id": warehouse_id,
            "barcodes": [barcode for barcode, _ in items],
            "chrt_id": int(chrt_id),
            "source_amount": int(stock_amount),
            "orders": int(ordered),
            "amount": final_amount,
        })
    return targets


def _prepare_marking(client, config, real_writes, logger, orders=None, statuses=None, new_orders=None):
    """Запоминает доступность SGTIN у новых заказов и прикрепляет к confirm."""
    state_path = getattr(config, "MARKING_STATE_FILE", "./marking_state.json")
    state = _load_marking_state(state_path)
    eligible = state["eligible_orders"]
    marked_articles = set(getattr(config, "MARKED_ARTICLES", {"TS-0163", "TS-0482"}))
    codes = _load_marking_codes(getattr(config, "MARKING_CODES_FILE", "./data/коды_маркировки.txt"))
    if not codes:
        logger.warning("Файл кодов маркировки отсутствует или пуст; маркировка пропущена")
        return {"eligible": 0, "assigned": 0, "errors": []}

    errors = []
    if new_orders is None:
        new_orders = client.get_new_orders()
    for order in new_orders:
        article = _order_article(order)
        if article not in marked_articles:
            continue
        meta_keys = {str(value).lower() for value in (order.get("requiredMeta") or [])}
        meta_keys.update(str(value).lower() for value in (order.get("optionalMeta") or []))
        if "sgtin" not in meta_keys:
            errors.append(f"Заказ {order.get('id')} ({article}): WB не сообщил доступность SGTIN в requiredMeta/optionalMeta")
            continue
        order_id = str(order.get("id"))
        matching = sorted(set(_order_skus(order)) & set(codes))
        if not matching:
            errors.append(f"Заказ {order_id} ({article}): нет кода маркировки для его баркода")
            continue
        eligible[order_id] = {"barcode": matching[0], "article": article}

    if orders is None:
        orders = client.get_fbs_orders()
    if statuses is None:
        order_ids = [int(order["id"]) for order in orders if order.get("id") is not None]
        statuses = client.get_order_statuses(order_ids) if order_ids else {}
    confirmed = []
    for order in orders:
        order_id = str(order.get("id"))
        status = statuses.get(int(order_id), {}).get("supplierStatus")
        if status != "confirm" or _order_article(order) not in marked_articles:
            continue
        if order_id in eligible:
            confirmed.append((order, eligible[order_id]))
        else:
            matching = sorted(set(_order_skus(order)) & set(codes))
            if matching:
                # Для уже подтверждённых до запуска сервиса заказов доступность
                # SGTIN дополнительно проверяется через POST /orders/meta.
                confirmed.append((order, {"barcode": matching[0], "article": _order_article(order)}))
            else:
                errors.append(
                    f"Заказ {order_id} ({_order_article(order)}): нет SGTIN для баркодов заказа"
                )

    assigned = 0
    if confirmed:
        meta_by_id = client.get_order_meta([int(order["id"]) for order, _ in confirmed])
        used_codes = set(state.get("used_codes", []))
        for order, candidate in confirmed:
            order_id = int(order["id"])
            details = meta_by_id.get(order_id, [])
            existing_codes = _meta_sgtin_values(details)
            if existing_codes:
                used_codes.update(_code_fingerprint(value) for value in existing_codes)
                eligible.pop(str(order_id), None)
                continue
            if not _meta_has_sgtin_slot(details):
                errors.append(
                    f"Заказ {order_id}: WB не вернул поле sgtin в метаданных; код не отправлялся"
                )
                continue
            barcode = candidate["barcode"]
            available_codes = codes.get(barcode, [])
            code = next(
                (value for value in available_codes if _code_fingerprint(value) not in used_codes),
                None,
            )
            if not code:
                errors.append(f"Заказ {order_id}: закончились свободные SGTIN для баркода {barcode}")
                continue
            if real_writes:
                try:
                    client.add_sgtin(order_id, code)
                    assigned += 1
                    used_codes.add(_code_fingerprint(code))
                    eligible.pop(str(order_id), None)
                    logger.info("SGTIN закреплён: orderId=%s article=%s barcode=%s", order_id,
                                candidate.get("article"), barcode)
                except WBAPIError as error:
                    if error.status_code == 429:
                        raise
                    errors.append(f"Не удалось закрепить SGTIN за заказом {order_id}: {error}")
            else:
                logger.info("DRY RUN: SGTIN будет закреплён за orderId=%s barcode=%s",
                            order_id, barcode)
    state["eligible_orders"] = eligible
    state["used_codes"] = sorted(used_codes if confirmed else set(state.get("used_codes", [])))
    _save_marking_state(state_path, state)
    return {"eligible": len(eligible), "assigned": assigned, "errors": errors}


def run_sync(config, logger=None, dry_run=None):
    logger = logger or logging.getLogger("sync")
    started = time.monotonic()
    result = {
        "status": "running", "started_at": utc_now(), "finished_at": None,
        "duration_seconds": None, "total": 0, "updated": 0, "errors": [],
        "message": "", "warehouses": {}, "orders_count": 0, "marking_assigned": 0,
    }
    authorized = not getattr(config, "DRY_RUN", True) and getattr(config, "ALLOW_REAL_WRITES", False)
    real_writes = authorized and dry_run is not True
    try:
        stocks = read_stocks(config.STOCKS_CSV)
        for warning in stocks.warnings:
            logger.warning("CSV: %s", warning)
            result["errors"].append(warning)

        client = WBClient(
            token=config.TOKEN, marketplace_url=config.MARKETPLACE_URL,
            content_url=config.CONTENT_URL, timeout=config.REQUEST_TIMEOUT,
            logger=logging.getLogger("wb"),
        )
        barcode_map = client.get_barcode_map()

        # Сначала фиксируем новые задания для маркировки, затем читаем текущие статусы.
        new_orders = client.get_new_orders()

        # Заказы учитываются только на том seller warehouse, который указан в самом заказе.
        orders = client.get_fbs_orders()
        ids = [int(order["id"]) for order in orders if order.get("id") is not None]
        statuses = client.get_order_statuses(ids) if ids else {}
        missing_statuses = sorted(set(ids) - set(statuses))
        if missing_statuses:
            preview = ", ".join(str(value) for value in missing_statuses[:20])
            raise RuntimeError(
                f"WB не вернул статусы для {len(missing_statuses)} заказов: {preview}. "
                "Синхронизация остановлена, чтобы не рассчитать остатки без заказов."
            )
        order_counts = {}
        for order in orders:
            order_id = int(order.get("id", 0))
            status = statuses.get(order_id, {}).get("supplierStatus")
            if status not in ("new", "confirm"):
                continue
            warehouse_id = str(order.get("warehouseId", ""))
            chrt_id = order.get("chrtId")
            if not warehouse_id or chrt_id is None:
                logger.warning("Заказ %s без warehouseId/chrtId; не вычитаю из остатков", order_id)
                continue
            if warehouse_id not in {str(value) for value in config.WAREHOUSE_MAP.values()}:
                continue
            key = (warehouse_id, int(chrt_id))
            order_counts[key] = order_counts.get(key, 0) + 1
        result["orders_count"] = sum(order_counts.values())

        missing_barcodes = []
        targets = _build_targets(
            stocks, barcode_map, config.WAREHOUSE_MAP, order_counts, logger, missing_barcodes
        )
        if missing_barcodes:
            preview = ", ".join(missing_barcodes[:20])
            suffix = "..." if len(missing_barcodes) > 20 else ""
            result["errors"].append(
                f"Пропущено {len(missing_barcodes)} записей без карточек WB: {preview}{suffix}"
            )
        result["total"] = len(targets)

        # Сначала проверяем маркировку, чтобы ошибка файла/метаданных не возникла
        # уже после того, как часть остатков была записана.
        marking = _prepare_marking(client, config, real_writes, logger, orders, statuses, new_orders)
        result["marking_assigned"] = marking["assigned"]
        result["errors"].extend(marking["errors"])

        # Группируем по складу и отправляем до 1000 размеров одним PUT.
        # После каждого PUT читаем эти же chrtId обратно и считаем обновлёнными
        # только те позиции, для которых WB подтвердил ожидаемый amount.
        by_warehouse = {}
        for target in targets:
            warehouse = target["warehouse"]
            result["warehouses"].setdefault(warehouse, {"total": 0, "updated": 0})
            result["warehouses"][warehouse]["total"] += 1
            by_warehouse.setdefault((warehouse, target["warehouse_id"]), []).append(target)

        for (warehouse, warehouse_id), warehouse_targets in by_warehouse.items():
            if not real_writes:
                for target in warehouse_targets:
                    logger.info(
                        "DRY RUN warehouse=%s(%s) barcodes=%s chrtId=%s source=%s orders=%s final=%s",
                        warehouse, warehouse_id, ",".join(target["barcodes"]),
                        target["chrt_id"], target["source_amount"], target["orders"], target["amount"],
                    )
                continue

            for offset in range(0, len(warehouse_targets), 1000):
                batch = warehouse_targets[offset:offset + 1000]
                try:
                    client.update_stocks(
                        warehouse_id,
                        [{"chrtId": item["chrt_id"], "amount": item["amount"]} for item in batch],
                    )
                    stored = client.get_stocks(
                        warehouse_id, [item["chrt_id"] for item in batch]
                    )
                    actual_by_id = {
                        int(item["chrtId"]): int(item["amount"])
                        for item in stored
                        if isinstance(item, dict) and item.get("chrtId") is not None
                        and item.get("amount") is not None
                    }
                    mismatches = []
                    for target in batch:
                        actual = actual_by_id.get(target["chrt_id"])
                        if actual != target["amount"]:
                            mismatches.append(
                                f"chrtId={target['chrt_id']}: ожидали {target['amount']}, WB вернул {actual}"
                            )
                            continue
                        result["updated"] += 1
                        result["warehouses"][warehouse]["updated"] += 1
                        logger.info(
                            "STOCK VERIFIED warehouse=%s(%s) chrtId=%s amount=%s",
                            warehouse, warehouse_id, target["chrt_id"], actual,
                        )
                    if mismatches:
                        message = f"Склад {warehouse}: WB не подтвердил {len(mismatches)} остатков: " + "; ".join(mismatches[:20])
                        result["errors"].append(message)
                        logger.error("%s", message)
                except WBAPIError as error:
                    message = f"Склад {warehouse}, пакет с позиции {offset + 1}: {error}"
                    result["errors"].append(message)
                    logger.error("%s", message)
                    if error.status_code in (401, 403, 429):
                        raise RuntimeError(
                            f"Остановка прохода: WB ограничил или отклонил запросы (HTTP {error.status_code}). "
                            "Остальные пакеты не отправлялись."
                        ) from error

        result["status"] = "completed" if not result["errors"] else "completed_with_errors"
        result["message"] = (
            f"Синхронизация завершена. Обновлено {result['updated']} из {result['total']} позиций; "
            f"заказов вычтено: {result['orders_count']}; кодов маркировки закреплено: "
            f"{result['marking_assigned']}."
        )
        if not real_writes:
            result["message"] += " DRY_RUN: реальные изменения не отправлялись."
    except CsvValidationError as error:
        result["status"] = "failed"
        result["errors"].extend(error.errors)
        result["message"] = "CSV не прошёл структурную проверку; изменения в WB не отправлялись."
        logger.error("%s", result["message"])
    except Exception as error:
        result["status"] = "failed"
        result["errors"].append(str(error))
        result["message"] = str(error)
        logger.exception("Синхронизация прервана")

    result["finished_at"] = utc_now()
    result["duration_seconds"] = round(time.monotonic() - started, 2)
    logger.info(
        "SYNC FINISHED status=%s updated=%s/%s orders=%s marking=%s errors=%s duration=%ss",
        result["status"], result["updated"], result["total"], result["orders_count"],
        result["marking_assigned"], len(result["errors"]), result["duration_seconds"],
    )
    return result
