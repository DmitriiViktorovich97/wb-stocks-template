"""Точка входа: python main.py   (флаг --once — один проход для «Проверки»)."""
import argparse
from app import config  # noqa: F401  (проверка настроек при старте)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="один проход и выход")
    args = ap.parse_args()
    # TODO: поднять страницу статуса, запустить цикл раз в INTERVAL секунд
    raise NotImplementedError


if __name__ == "__main__":
    main()
