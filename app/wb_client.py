"""HTTP-клиент учебного WB API с подробным логированием и повторами."""
import logging
import time
from datetime import datetime, timezone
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
        value = response.headers.get("Retry-After")
        if not value:
            return fallback
        try:
            return max(1.0, float(value))
        except ValueError:
            try:
                target = parsedate_to_datetime(value)
                if target.tzinfo is None:
                    target = target.replace(tzinfo=timezone.utc)
                return max(1.0, (target - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                return fallback

    def _redact(self, value):
        return str(value).replace(self.token, "***REDACTED***") if self.token else str(value)

    def request(self, method, url, *, json_body=None, retry_transient=True):
        attempt = 0
        while True:
            attempt += 1
            safe_headers = dict(self.session.headers)
            safe_headers["Authorization"] = "***REDACTED***"
            self.logger.info(
                "HTTP REQUEST attempt=%s method=%s url=%s headers=%s json=%s",
                attempt, method, url, safe_headers, json_body,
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

            response_text = self._redact(response.text)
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
                fallback = min(60, 2 ** min(attempt - 1, 6))
                delay = self._retry_after(response, fallback)
                self.logger.warning(
                    "WB API временно недоступен (HTTP %s). Повтор через %.1f сек.",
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

    def update_stock(self, warehouse_id, chrt_id, amount):
        url = (
            f"{self.marketplace_url}/api/v3/stocks/"
            f"{quote(str(warehouse_id), safe='')}"
        )
        return self.request(
            "PUT",
            url,
            json_body={"stocks": [{"chrtId": int(chrt_id), "amount": int(amount)}]},
        )
