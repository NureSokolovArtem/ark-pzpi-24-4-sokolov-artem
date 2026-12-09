import argparse
from os import environ
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", type=Path, required=True)
    parser.add_argument("--runtime", type=Path, required=True)
    args = parser.parse_args()
    cfg = args.runtime.resolve() / "backend.env"
    if not cfg.is_file():
        parser.error("Створіть backend.env за зразком .env.example у каталозі виконання.")
    directory = args.backend.resolve()
    if not (directory / "alembic.ini").is_file():
        parser.error("Укажіть папку сервера ЛР № 3.")
    settings = {**environ, "LAB3_ENV_FILE": str(cfg)}
    for module in (("alembic", "upgrade", "head"), ("scripts.bootstrap_demo",)):
        subprocess.run([sys.executable, "-m", *module], cwd=directory, env=settings, check=True)


if __name__ == "__main__":
    main()
