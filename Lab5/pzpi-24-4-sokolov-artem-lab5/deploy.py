import argparse
from os import environ
from pathlib import Path
import re
import socket
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import urlopen
import webbrowser

from dotenv import dotenv_values
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ProgrammingError
import uvicorn

ROOT = Path(__file__).resolve().parent


def find_project(folder, filename):
    candidates = [path.parent for path in (ROOT.parents[1] / folder).glob("*/" + filename)]
    if len(candidates) != 1:
        raise SystemExit(f"Укажіть шлях до {folder} явно.")
    return candidates[0]


def prepare_database(settings):
    url = make_url(settings["DATABASE_URL"])
    name = url.database or ""
    if (url.drivername != "postgresql+psycopg" or url.host not in {"localhost", "127.0.0.1", "::1"}
            or not re.fullmatch(r"atrk_lab5_[a-z0-9_]{1,45}", name)):
        raise SystemExit("Потрібна локальна PostgreSQL і окрема база atrk_lab5_…")
    control = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with control.connect() as connection:
            connection.exec_driver_sql("SELECT pg_advisory_lock(505026)")
            try:
                present = connection.exec_driver_sql("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).scalar()
                if not present:
                    try:
                        connection.exec_driver_sql("CREATE DATABASE " + control.dialect.identifier_preparer.quote(name))
                    except ProgrammingError as exc:
                        if getattr(exc.orig, "sqlstate", None) != "42501":
                            raise
                        raise SystemExit(f"Створіть базу {name} в PostgreSQL і призначте власником роль з backend.env.") from None
            finally:
                connection.exec_driver_sql("SELECT pg_advisory_unlock(505026)")
    finally:
        control.dispose()
    print(f"[OK] PostgreSQL: {name}", flush=True)


def bootstrap(args):
    config = args.runtime / "backend.env"
    if not config.is_file():
        raise SystemExit("Створіть backend.env за зразком .env.example.")
    settings = dotenv_values(config)
    if not all(settings.get(key) for key in ("DATABASE_URL", "LAB3_ADMIN_PASSWORD",
                                           "LAB3_OPERATOR_PASSWORD", "LAB3_OBSERVER_PASSWORD")):
        raise SystemExit("Заповніть DATABASE_URL і три паролі стенда в backend.env.")
    environ.update({key: val for key, val in settings.items() if val is not None})
    environ.update(LAB3_ENV_FILE=str(config), LAB4_RUNTIME=str(args.runtime), LAB4_PORT=str(args.port))
    node = args.runtime / "lab4-node.exe"
    if not node.is_file() or args.build:
        subprocess.run([sys.executable, str(args.lab4 / "scripts" / "build.py"),
                        "--runtime", str(args.runtime)], check=True)
    prepare_database(settings)
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=args.lab3, check=True,
    )
    print("[OK] Міграції бази застосовано", flush=True)
    print("[OK] Виконуваний файл вузлів C++ готовий", flush=True)


def open_when_ready(address):
    deadline = monotonic() + 25
    while monotonic() < deadline:
        try:
            with urlopen(address, timeout=2):
                webbrowser.open(address)
                return
        except (OSError, URLError):
            sleep(0.4)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--lab3", type=Path)
    parser.add_argument("--lab4", type=Path)
    parser.add_argument("--runtime", type=Path, default=ROOT / ".runtime")
    parser.add_argument("--port", type=int, default=8004)
    parser.add_argument("--open", action="store_true", dest="open_browser")
    parser.add_argument("--build", action="store_true", help="Перезбирає клієнт C++")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Некоректний порт.")
    args.lab3 = (args.lab3 or find_project("Lab3", "alembic.ini")).resolve()
    args.lab4 = (args.lab4 or find_project("Lab4", "requirements.in")).resolve()
    args.runtime = args.runtime.resolve()
    address = f"http://127.0.0.1:{args.port}/demo/"
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            listener.bind(("127.0.0.1", args.port))
        except OSError:
            raise SystemExit(f"Локальний порт {args.port} уже використовується або недоступний.") from None
        bootstrap(args)
        sys.path[:0] = [str(args.lab4), str(args.lab3)]
        print(f"[OK] Відкрийте {address}", flush=True)
        if args.open_browser:
            Thread(target=open_when_ready, args=[address], daemon=True).start()
        config = uvicorn.Config(
            "server:app", host="127.0.0.1", port=args.port, access_log=False,
        )
        server = uvicorn.Server(config)
        server.run(sockets=[listener])


if __name__ == "__main__":
    main()
