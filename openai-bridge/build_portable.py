"""Build the x64 Windows kit from the official embedded CPython and binary wheels."""

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import urllib.request
from zipfile import ZipFile


SOURCE = Path(__file__).resolve().parent
REPO = SOURCE.parent
PYTHON_VERSION = "3.14.8"
RUNTIME_SHA256 = "a93abe456ab01bd96d7a085b3cdb6566b3063f4241360d114142fbdb07f0a310"
RUNTIME_URL = (
    f"https://www.python.org/ftp/python/{PYTHON_VERSION}/"
    f"python-{PYTHON_VERSION}-embed-amd64.zip"
)
START = r"""@echo off
setlocal
set "XIAOAI_BUNDLED=1"
set "mode=Menu"
if /i "%~1"=="-Mode" set "mode=%~2"
"%~dp0runtime\python.exe" -X utf8 "%~dp0openai-bridge\windows_start.py" "%mode%"
set "result=%ERRORLEVEL%"
if "%~1"=="" if not "%result%"=="0" pause
exit /b %result%
"""


def build(destination):
    if os.name != "nt" or sys.version_info[:2] != (3, 14) or struct.calcsize("P") != 8:
        raise SystemExit("Build this package with 64-bit CPython 3.14 on Windows.")
    if destination.exists():
        raise SystemExit("Output already exists. Choose a new directory.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as scratch:
        scratch = Path(scratch)
        kit = scratch / "kit"
        kit.mkdir()
        archive = scratch / "python.zip"
        with urllib.request.urlopen(RUNTIME_URL, timeout=90) as incoming, archive.open("wb") as output:
            shutil.copyfileobj(incoming, output)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != RUNTIME_SHA256:
            raise SystemExit("Embedded Python archive failed SHA-256 verification.")

        runtime = kit / "runtime"
        with ZipFile(archive) as bundle:
            bundle.extractall(runtime)
        # The isolated interpreter reads only these paths. Scripts also use it
        # for child processes and unit tests, independent of system Python.
        (runtime / "python314._pth").write_text(
            "python314.zip\n.\npackages\n../openai-bridge\n", encoding="ascii")
        subprocess.run([
            sys.executable, "-m", "pip", "--isolated", "--disable-pip-version-check", "install",
            "--index-url", "https://pypi.org/simple", "--only-binary=:all:", "--no-compile",
            "--target", str(runtime / "packages"),
            "-r", str(SOURCE / "requirements-pc.txt"), "-r", str(SOURCE / "requirements-pairing.txt"),
        ], check=True)

        app = kit / "openai-bridge"
        app.mkdir()
        for pattern in ("*.py", "*.md"):
            for source in sorted(SOURCE.glob(pattern)):
                if source.name != Path(__file__).name:
                    shutil.copyfile(source, app / source.name)
        for required in ("windows_start.py", "local_tutor.py", "tutor.py", "pc_voice.py"):
            if not (app / required).is_file():
                raise SystemExit(f"Missing app file: {required}")
        (kit / "xiaoai-plus").mkdir()
        shutil.copyfile(REPO / "xiaoai-plus" / "config.ini.example",
                        kit / "xiaoai-plus" / "config.ini.example")
        shutil.copyfile(REPO / "LICENSE", kit / "LICENSE")
        (kit / "Start-Windows.cmd").write_bytes(START.replace("\n", "\r\n").encode("ascii"))
        kit.rename(destination)
    print(f"Created Windows kit: {destination}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output.resolve())
