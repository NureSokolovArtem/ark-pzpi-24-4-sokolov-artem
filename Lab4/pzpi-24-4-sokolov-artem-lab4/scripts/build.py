import argparse
from hashlib import sha256
from pathlib import Path
import os
import shutil
import subprocess
from urllib.request import Request, urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
ZIG_DIR = "zig-x86_64-windows-0.15.2"
ZIG_URL = f"https://ziglang.org/download/0.15.2/{ZIG_DIR}.zip"
ZIG_SHA = "3a0ed1e8799a2f8ce2a6e6290a9ff22e6906f8227865911fb7ddeDC3cc14cb0c".lower()
JSON_URL = "https://github.com/nlohmann/json/releases/download/v3.12.0/json.hpp"
JSON_SHA = "aaf127c04cb31c406e5b04a63f1ae89369fccde6d8fa7cdda1ed4f32dfc5de63"


def checksum(file):
    with file.open("rb") as stream:
        return sha256_stream(stream)


def sha256_stream(stream):
    digest = sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def get_file(file, url, digest):
    if file.is_file() and checksum(file) == digest:
        return
    temp = file.with_suffix(".download")
    req = Request(url, headers={"User-Agent": "Lab4-local-build"})
    with urlopen(req, timeout=50) as response, temp.open("wb") as out:
        shutil.copyfileobj(response, out)
    if checksum(temp) != digest:
        raise SystemExit(f"Checksum mismatch: {file.name}")
    temp.replace(file)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime", type=Path, default=ROOT / ".runtime")
    args = parser.parse_args()
    runtime = args.runtime.resolve()
    tools = runtime / "tools"
    tools.mkdir(parents=True, exist_ok=True)
    compiler = tools / ZIG_DIR / "zig.exe"
    if not compiler.is_file():
        zip_path = tools / "zig-windows.zip"
        get_file(zip_path, ZIG_URL, ZIG_SHA)
        with ZipFile(zip_path) as archive:
            if not all((tools / entry).resolve().is_relative_to(tools) for entry in archive.namelist()):
                raise SystemExit("Invalid Zig archive.")
            archive.extractall(tools)
    get_file(tools / "json.hpp", JSON_URL, JSON_SHA)
    exe = runtime / "lab4-node.exe"
    subprocess.run([
        str(compiler), "c++", "-target", "x86_64-windows-gnu", "-std=c++20", "-O2",
        "-Wall", "-Wextra", "-I", str(tools),
        *(str(ROOT / "src" / part) for part in ("main.cpp", "node.cpp", "transport.cpp")),
        "-lwinhttp", "-o", str(exe),
    ], env={**os.environ, "ZIG_GLOBAL_CACHE_DIR": str(tools / "zig-cache")}, check=True)
    print("lab4-node.exe compiled.")


if __name__ == "__main__":
    main()
