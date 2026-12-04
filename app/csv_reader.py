"""Разбор выгрузки остатков по складам с построчной нормализацией."""
import csv
import math
from pathlib import Path


class CsvValidationError(Exception):
    def __init__(self, errors):
        self.errors = errors
        super().__init__("\n".join(errors))


class StockData(dict):
    """Словарь {(название склада, баркод): остаток} с диагностикой."""
    def __init__(self):
        super().__init__()
        self.warnings = []
        self.warehouse_names = set()


def _amount(raw):
    value = raw.strip().lower().replace(",", ".")
    if value in ("", "н/д"):
        return 0, "пустое/недоступное значение заменено на 0"
    try:
        number = float(value)
    except ValueError:
        raise ValueError("не число")
    if not math.isfinite(number):
        raise ValueError("не конечное число")
    if number < 0:
        return 0, "отрицательный остаток заменён на 0"
    if not number.is_integer():
        return math.floor(number), "дробный остаток округлён вниз"
    return int(number), None


def read_stocks(path):
    file_path = Path(path)
    if not file_path.is_file():
        raise CsvValidationError([f"CSV-файл не найден или путь указывает не на файл: {file_path}"])
    try:
        if file_path.stat().st_size == 0:
            raise CsvValidationError([f"CSV-файл пуст (0 байт): {file_path}"])
    except OSError as error:
        raise CsvValidationError([f"Не удалось проверить CSV-файл {file_path}: {error}"])

    stocks = StockData()
    raw_values = {}
    lines_by_key = {}
    try:
        with file_path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, delimiter=";")
            try:
                header = [item.strip().lower() for item in next(reader)]
            except StopIteration:
                raise CsvValidationError([f"В CSV отсутствует заголовок: {file_path}"])
            if header != ["баркод", "склад", "остаток"]:
                raise CsvValidationError([
                    "Некорректный заголовок. Ожидается: баркод;склад;остаток"
                ])
            for row in reader:
                line = reader.line_num
                if not row or all(not item.strip() for item in row):
                    continue
                if len(row) != 3:
                    stocks.warnings.append(
                        f"Строка {line}: ожидалось 3 колонки, получено {len(row)}; строка пропущена"
                    )
                    continue
                barcode, warehouse, raw = (item.strip() for item in row)
                if not barcode.isascii() or not barcode.isdigit():
                    stocks.warnings.append(
                        f"Строка {line}: некорректный баркод '{barcode}', строка пропущена"
                    )
                    continue
                if not warehouse:
                    stocks.warnings.append(f"Строка {line}: не указан склад для {barcode}; строка пропущена")
                    continue
                try:
                    amount, note = _amount(raw)
                except ValueError:
                    stocks.warnings.append(
                        f"Строка {line}: некорректный остаток '{raw}' для {barcode} на складе '{warehouse}'; строка пропущена"
                    )
                    continue
                if note:
                    stocks.warnings.append(
                        f"Строка {line}: {barcode}, склад '{warehouse}', значение '{raw}': {note}"
                    )
                key = (warehouse, barcode)
                stocks.warehouse_names.add(warehouse)
                raw_values.setdefault(key, []).append((amount, raw, line))
                lines_by_key.setdefault(key, []).append(line)
    except CsvValidationError:
        raise
    except (OSError, UnicodeDecodeError, csv.Error) as error:
        raise CsvValidationError([f"Не удалось прочитать CSV {file_path}: {error}"])

    for (warehouse, barcode), values in raw_values.items():
        distinct = {item[0] for item in values}
        if len(distinct) > 1:
            details = ", ".join(f"{raw or '<пусто>'} (строка {line})" for _, raw, line in values)
            stocks[(warehouse, barcode)] = 0
            stocks.warnings.append(
                f"КОНФЛИКТ ДУБЛЯ: баркод {barcode}, склад '{warehouse}', значения: {details}. "
                "Установлен остаток 0; требуется исправить исходную выгрузку."
            )
        else:
            stocks[(warehouse, barcode)] = values[0][0]
    return stocks
