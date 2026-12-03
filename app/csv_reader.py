"""Строгий разбор выгрузки с колонками «баркод;остаток»."""
import csv
from pathlib import Path


class CsvValidationError(Exception):
    """CSV содержит некорректные данные или имеет неверную структуру."""

    def __init__(self, errors):
        self.errors = errors
        super().__init__("\n".join(errors))


def read_stocks(path):
    """
    Вернуть dict {barcode: amount}.

    Отсутствующий путь и файл размером 0 байт — ошибки конфигурации.
    Корректный CSV только с заголовком — явная пустая выгрузка,
    которая по требованиям задания означает обнуление остатков.
    """
    file_path = Path(path)
    if not file_path.is_file():
        raise CsvValidationError([
            f"CSV-файл не найден или путь указывает не на файл: {file_path}"
        ])

    try:
        if file_path.stat().st_size == 0:
            raise CsvValidationError([
                f"CSV-файл пуст (0 байт): {file_path}. "
                "Для намеренного обнуления используйте CSV с заголовком "
                "«баркод;остаток» без строк товаров."
            ])
    except OSError as error:
        raise CsvValidationError([
            f"Не удалось проверить CSV-файл {file_path}: {error}"
        ])

    stocks = {}
    errors = []

    try:
        with file_path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, delimiter=";")
            try:
                header = next(reader)
            except StopIteration:
                raise CsvValidationError([
                    f"В CSV отсутствует заголовок: {file_path}"
                ])

            normalized = [value.strip().lower() for value in header]
            if normalized != ["баркод", "остаток"]:
                raise CsvValidationError([
                    "Некорректный заголовок. Ожидается: баркод;остаток"
                ])

            for row in reader:
                line_number = reader.line_num
                if not row or all(not value.strip() for value in row):
                    continue
                if len(row) != 2:
                    errors.append(
                        f"Строка {line_number}: ожидалось 2 колонки, получено {len(row)}"
                    )
                    continue

                barcode, raw_amount = (value.strip() for value in row)
                if not barcode or not barcode.isascii() or not barcode.isdigit():
                    errors.append(
                        f"Строка {line_number}: некорректный баркод '{barcode}'"
                    )
                    continue
                if not raw_amount or not raw_amount.isascii() or not raw_amount.isdigit():
                    errors.append(
                        f"Строка {line_number}: остаток '{raw_amount}' для {barcode} "
                        "должен быть целым неотрицательным числом"
                    )
                    continue

                amount = int(raw_amount)
                if barcode in stocks:
                    if stocks[barcode] != amount:
                        errors.append(
                            f"Строка {line_number}: конфликтующий дубль {barcode}: "
                            f"ранее {stocks[barcode]}, сейчас {amount}"
                        )
                    continue
                stocks[barcode] = amount

    except CsvValidationError:
        raise
    except OSError as error:
        raise CsvValidationError([
            f"Не удалось открыть CSV-файл {file_path}: {error}"
        ])
    except UnicodeDecodeError as error:
        raise CsvValidationError([
            f"Не удалось прочитать CSV: ожидается UTF-8 ({error})"
        ])
    except csv.Error as error:
        raise CsvValidationError([f"Ошибка структуры CSV: {error}"])

    if errors:
        raise CsvValidationError(errors)
    return stocks
