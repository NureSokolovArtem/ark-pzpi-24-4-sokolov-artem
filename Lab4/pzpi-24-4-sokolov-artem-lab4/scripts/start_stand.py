import argparse
from os import environ
from pathlib import Path
import sys
from threading import Timer
import webbrowser

import uvicorn


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", type=Path, required=True)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8002)
    parser.add_argument("--open", action="store_true", dest="open_browser")
    args = parser.parse_args()
    runtime = args.runtime.resolve()
    env_file = runtime / "backend.env"
    if not env_file.is_file() or not (runtime / "lab4-node.exe").is_file():
        parser.error("Потрібні backend.env і зібраний lab4-node.exe.")
    if not (args.backend / "app" / "main.py").is_file():
        parser.error("Укажіть папку сервера ЛР № 3.")
    if not 1 <= args.port <= 65535:
        parser.error("Некоректний порт.")
    environ["LAB3_ENV_FILE"] = str(env_file)
    environ["LAB4_RUNTIME"] = str(runtime)
    environ["LAB4_PORT"] = str(args.port)
    sys.path.insert(0, str(args.backend.resolve()))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    if args.open_browser:
        opener = Timer(3, webbrowser.open, args=[f"http://127.0.0.1:{args.port}/stand/"])
        opener.daemon = True
        opener.start()
    uvicorn.run("panel.server:app", host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
