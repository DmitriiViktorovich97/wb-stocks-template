"""HTTP-клиент учебного WB API с подробным логированием и повторами."""
import logging
import time
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import quote

import requests


class WBAPIError(Exception):
    def __init__(self, status_code, method, url, response_text):
        self.status_code = status_code
        self.method = method
        self.url = url
        self.response_text = response_text
        super().__init__(
            f"WB API вернул HTTP {status_code} для {method} {url}: {response_text[:1000]}"
        )


class WBClient:
    RETRYABLE_STATUS_CODES = {408, 425, 429}
    # Общий лимитер Marketplace API для всех экземпляров клиента в процессе.
    # Прокси может применять общий лимит сразу ко всем методам (/orders,
    # /orders/status, /stocks и т.д.), поэтому ключуемся по базовому URL,
    # а не по отдельному endpoint.
    _marketplace_rate_state = {}

    def __init__(self, token, marketplace_url, content_url, timeout=30, logger=None):
        self.marketplace_url = marketplace_url.rstrip("/")
        self.content_url = content_url.rstrip("/")
        self.timeout = timeout
        self.token = token
        self.logger = logger or logging.getLogger("wb")
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": token,
            "Accept": "application/json",
            "Content-Type": "application/json",
        })

    @staticmethod
    def _retry_after(response, fallback):
        # WB указывает точное время повтора именно в X-Ratelimit-Retry.
        value = response.headers.get("X-Ratelimit-Retry") or response.headers.get("Retry-After")
        if not value:
            return fallback
        try:
            return max(1.0, float(value)) + 1.0
        except ValueError:
            try:
                target = parsedate_to_datetime(value)
                if target.tzinfo is None:
                    target = target.replace(tzinfo=timezone.utc)
                return max(1.0, (target - datetime.now(timezone.utc)).total_seconds()) + 1.0
            except (TypeError, ValueError, OverflowError):
                return fallback

    def _marketplace_rate_key(self, url):
        prefix = self.marketplace_url + "/api/"
        return self.marketplace_url if url.startswith(prefix) else None

    def _wait_marketplace_rate_limit(self, url):
        key = self._marketplace_rate_key(url)
        if key is None:
            return
        state = self._marketplace_rate_state.get(key)
        if not state or state["interval"] <= 0:
            return
        wait = state["last"] + state["interval"] - time.monotonic()
        if wait > 0:
            self.logger.warning(
                "Пауза общего лимита Marketplace API: %.1f сек. "
                "(интервал рассчитан по заголовкам 429)",
                wait,
            )
            time.sleep(wait)

    def _redact(self, value):
        return str(value).replace(self.token, "***REDACTED***") if self.token else str(value)

    def request(self, method, url, *, json_body=None, retry_transient=True, sensitive_body=False):
        attempt = 0
        while True:
            attempt += 1
            self._wait_marketplace_rate_limit(url)
            safe_headers = dict(self.session.headers)
            safe_headers["Authorization"] = "***REDACTED***"
            logged_body = {"sgtins": ["***REDACTED***"]} if sensitive_body else json_body
            self.logger.info(
                "HTTP REQUEST attempt=%s method=%s url=%s headers=%s json=%s",
                attempt, method, url, safe_headers, logged_body,
            )
            try:
                response = self.session.request(
                    method, url, json=json_body, timeout=self.timeout
                )
            except requests.RequestException:
                self.logger.exception(
                    "HTTP NETWORK ERROR attempt=%s method=%s url=%s",
                    attempt, method, url,
                )
                if not retry_transient:
                    raise
                delay = min(60, 2 ** min(attempt - 1, 6))
                self.logger.warning("Повтор запроса через %.1f сек.", delay)
                time.sleep(delay)
                continue

            marketplace_rate_key = self._marketplace_rate_key(url)
            if marketplace_rate_key is not None:
                state = self._marketplace_rate_state.setdefault(
                    marketplace_rate_key, {"interval": 0.0, "last": 0.0}
                )
                state["last"] = time.monotonic()
                if response.status_code == 429:
                    try:
                        retry = self._retry_after(response, 0.0)
                        reset = float(response.headers.get("X-Ratelimit-Reset", "0"))
                        burst = max(1.0, float(response.headers.get("X-Ratelimit-Limit", "1")))
                        interval = max(retry, reset / burst + 1.0 if reset > 0 else 0.0)
                        if interval > 0:
                            state["interval"] = max(state["interval"], interval)
                        self.logger.warning(
                            "Marketplace API сообщил общий лимит: retry=%s reset=%s burst=%s; "
                            "следующие запросы к Marketplace будут разнесены минимум на %.1f сек.",
                            response.headers.get("X-Ratelimit-Retry"),
                            response.headers.get("X-Ratelimit-Reset"),
                            response.headers.get("X-Ratelimit-Limit"),
                            state["interval"],
                        )
                    except (TypeError, ValueError):
                        pass

            response_text = self._redact(response.text)
            if sensitive_body and isinstance(json_body, dict):
                for secret_value in json_body.get("sgtins", []):
                    response_text = response_text.replace(str(secret_value), "***REDACTED***")
            response_headers = {key: self._redact(value) for key, value in response.headers.items()}
            self.logger.info(
                "HTTP RESPONSE attempt=%s method=%s url=%s status=%s headers=%s body=%s",
                attempt, method, url, response.status_code,
                response_headers, response_text,
            )

            if response.ok:
                return response

            retryable = (
                response.status_code in self.RETRYABLE_STATUS_CODES
                or response.status_code >= 500
            )
            if retry_transient and retryable:
                # После сообщения о блокировке повторять запросы бессмысленно:
                # каждый 4XX в Marketplace дополнительно расходует лимит.
                if response.status_code == 429 and "banned for repeated 429" in response_text.lower():
                    raise WBAPIError(response.status_code, method, url, response_text)
                if attempt >= 3:
                    raise WBAPIError(response.status_code, method, url, response_text)
                fallback = min(60, 2 ** min(attempt - 1, 6))
                delay = self._retry_after(response, fallback)
                self.logger.warning(
                    "WB API временно недоступен (HTTP %s). Повтор строго по заголовку лимита через %.1f сек.",
                    response.status_code, delay,
                )
                time.sleep(delay)
                continue

            raise WBAPIError(
                response.status_code, method, url, response_text
            )

    def get_cards_page(self, cursor=None):
        page_cursor = {"limit": 100}
        if cursor:
            page_cursor.update({
                "updatedAt": cursor["updatedAt"],
                "nmID": cursor["nmID"],
            })
        body = {
            "settings": {
                "cursor": page_cursor,
                "filter": {"withPhoto": -1},
                "sort": {"ascending": True},
            }
        }
        response = self.request(
            "POST",
            f"{self.content_url}/content/v2/get/cards/list",
            json_body=body,
        )
        try:
            data = response.json()
        except ValueError as error:
            raise RuntimeError("WB Content API вернул невалидный JSON") from error
        if not isinstance(data, dict) or not isinstance(data.get("cards"), list):
            raise RuntimeError(f"Неожиданный ответ Content API: {data}")
        return data

    def get_barcode_map(self):
        """Полная выгрузка карточек и сопоставление barcode -> chrtId."""
        barcode_map = {}
        cursor = None
        seen_cursors = set()
        page_number = 0

        while True:
            data = self.get_cards_page(cursor)
            page_number += 1
            cards = data["cards"]
            page_cursor = data.get("cursor") or {}
            self.logger.info(
                "Получена страница карточек %s: cards=%s cursor=%s",
                page_number, len(cards), page_cursor,
            )

            for card in cards:
                for size in card.get("sizes") or []:
                    chrt_id = size.get("chrtID", size.get("chrtId"))
                    if chrt_id is None:
                        continue
                    for sku in size.get("skus") or []:
                        barcode = str(sku).strip()
                        if not barcode:
                            continue
                        existing = barcode_map.get(barcode)
                        if existing is not None and existing != int(chrt_id):
                            raise RuntimeError(
                                f"Баркод {barcode} привязан к нескольким chrtId: "
                                f"{existing} и {chrt_id}"
                            )
                        barcode_map[barcode] = int(chrt_id)

            total = int(page_cursor.get("total", len(cards)))
            if total < 100:
                break

            updated_at = page_cursor.get("updatedAt")
            nm_id = page_cursor.get("nmID")
            if updated_at is None or nm_id is None:
                raise RuntimeError(
                    "Content API не вернул cursor.updatedAt/nmID для следующей страницы"
                )
            cursor_key = (str(updated_at), int(nm_id))
            if cursor_key in seen_cursors:
                raise RuntimeError(
                    f"Content API повторил курсор {cursor_key}; остановлена пагинация"
                )
            seen_cursors.add(cursor_key)
            cursor = {"updatedAt": updated_at, "nmID": nm_id}

        self.logger.info(
            "Сопоставление карточек завершено: %s уникальных баркодов",
            len(barcode_map),
        )
        return barcode_map

    def _stocks_url(self, warehouse_id):
        return (
            f"{self.marketplace_url}/api/v3/stocks/"
            f"{quote(str(warehouse_id), safe='')}"
        )

    def update_stocks(self, warehouse_id, stocks):
        """Обновить пакет остатков одного склада (до 1000 chrtId за запрос)."""
        normalized = [
            {"chrtId": int(item["chrtId"]), "amount": int(item["amount"])}
            for item in stocks
        ]
        if not normalized:
            return None
        if len(normalized) > 1000:
            raise ValueError("За один запрос WB можно отправить не более 1000 остатков")
        return self.request(
            "PUT", self._stocks_url(warehouse_id),
            json_body={"stocks": normalized},
        )

    def get_stocks(self, warehouse_id, chrt_ids):
        """Прочитать фактически сохранённые остатки для проверки PUT."""
        ids = list(dict.fromkeys(int(value) for value in chrt_ids))
        if not ids:
            return []
        if len(ids) > 1000:
            raise ValueError("За один запрос WB можно прочитать не более 1000 chrtId")
        response = self.request(
            "POST", self._stocks_url(warehouse_id),
            json_body={"chrtIds": ids},
        )
        data = response.json()
        if isinstance(data, dict):
            values = data.get("stocks")
        else:
            values = data
        if not isinstance(values, list):
            raise RuntimeError(f"Неожиданный ответ API остатков: {data}")
        return values

    def update_stock(self, warehouse_id, chrt_id, amount):
        """Совместимость со старым одиночным вызовом."""
        return self.update_stocks(
            warehouse_id, [{"chrtId": chrt_id, "amount": amount}]
        )


    def get_fbs_orders(self):
        """Получить заказы FBS за последние 90 дней с постраничной выборкой."""
        now = datetime.now(timezone.utc)
        start = now - timedelta(days=89)
        orders = []
        cursor_start = start
        while cursor_start < now:
            cursor_end = min(cursor_start + timedelta(days=29, seconds=86399), now)
            date_from = int(cursor_start.timestamp())
            date_to = int(cursor_end.timestamp())
            next_id = 0
            while True:
                url = (
                    f"{self.marketplace_url}/api/v3/orders?limit=1000&next={next_id}"
                    f"&dateFrom={date_from}&dateTo={date_to}"
                )
                response = self.request("GET", url)
                try:
                    data = response.json()
                except ValueError as error:
                    raise RuntimeError("WB Orders API вернул невалидный JSON") from error
                batch = data.get("orders")
                if not isinstance(batch, list):
                    raise RuntimeError(f"Неожиданный ответ Orders API: {data}")
                orders.extend(batch)
                next_value = data.get("next", 0)
                if not batch or not next_value or int(next_value) == int(next_id):
                    break
                next_id = int(next_value)
            cursor_start = cursor_end + timedelta(seconds=1)
        self.logger.info("Получено сборочных заданий FBS за 90 дней: %s", len(orders))
        return orders

    def get_order_statuses(self, order_ids):
        """Получить статусы FBS-заказов пакетами до 1000 ID."""
        result = {}
        ids = list(dict.fromkeys(int(value) for value in order_ids))
        for offset in range(0, len(ids), 1000):
            batch = ids[offset:offset + 1000]
            response = self.request(
                "POST",
                f"{self.marketplace_url}/api/v3/orders/status",
                json_body={"orders": batch},
            )
            data = response.json()
            for order in data.get("orders", []):
                result[int(order["id"])] = order
        return result

    def get_order_meta(self, order_ids):
        """Получить метаданные маркировки FBS-заказов пакетами до 100."""
        result = {}
        ids = list(dict.fromkeys(int(value) for value in order_ids))
        for offset in range(0, len(ids), 100):
            batch = ids[offset:offset + 100]
            response = self.request(
                "POST",
                f"{self.marketplace_url}/api/marketplace/v3/orders/meta",
                json_body={"orders": batch},
            )
            data = response.json()
            for order in data.get("orders", []):
                result[int(order["id"])] = order.get("metaDetails", [])
        return result

    def get_new_orders(self):
        response = self.request(
            "GET", f"{self.marketplace_url}/api/v3/orders/new"
        )
        data = response.json()
        if not isinstance(data, dict) or not isinstance(data.get("orders"), list):
            raise RuntimeError(f"Неожиданный ответ новых FBS-заказов: {data}")
        return data["orders"]

    def add_sgtin(self, order_id, code):
        return self.request(
            "PUT",
            f"{self.marketplace_url}/api/v3/orders/{int(order_id)}/meta/sgtin",
            json_body={"sgtins": [code]},
            sensitive_body=True,
        )
