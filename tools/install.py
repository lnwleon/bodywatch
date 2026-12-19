"""Installs Body Watch on this laptop.

Copies the app into %LOCALAPPDATA%\\BodyWatch\\app and creates a desktop and a
Start Menu shortcut that launch it without a console window.

    python tools/install.py
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
TARGET = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "BodyWatch"
APP = TARGET / "app"

CODE_DIRS = {"ble": ["*.py"], "web": ["*"], "assets": ["*.ico"]}
KEEP_ON_REINSTALL = {"watch.db", "frames.jsonl"}


def python_executable() -> Path:
    exe = Path(sys.executable)
    windowless = exe.with_name("pythonw.exe")
    return windowless if windowless.exists() else exe


def copy_app() -> None:
    APP.mkdir(parents=True, exist_ok=True)
    for folder in CODE_DIRS:
        src = PROJECT / folder
        if not src.exists():
            continue
        for item in src.iterdir():
            if item.name in ("__pycache__", "data", "log"):
                continue
            dest = APP / folder / item.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if item.is_dir():
                shutil.copytree(item, dest, dirs_exist_ok=True)
            elif item.name == "config.json" and dest.exists():
                continue          # user settings survive a reinstall
            else:
                shutil.copy2(item, dest)

    # inherit the history collected so far, without clobbering newer data
    (APP / "ble" / "data").mkdir(parents=True, exist_ok=True)
    (APP / "ble" / "log").mkdir(parents=True, exist_ok=True)
    for rel in (Path("data") / "watch.db", Path("log") / "frames.jsonl"):
        src = PROJECT / "ble" / rel
        dest = APP / "ble" / rel
        if src.exists() and not dest.exists():
            shutil.copy2(src, dest)


def make_shortcuts() -> list[Path]:
    launcher = python_executable()
    entry = APP / "ble" / "app.py"
    icon = APP / "assets" / "icon.ico"
    workdir = APP / "ble"

    script = f"""
$ws = New-Object -ComObject WScript.Shell
function New-Shortcut($path) {{
  $sc = $ws.CreateShortcut($path)
  $sc.TargetPath = '{launcher}'
  $sc.Arguments = '"{entry}"'
  $sc.WorkingDirectory = '{workdir}'
  $sc.IconLocation = '{icon},0'
  $sc.Description = 'Body Watch - your heart rate and steps'
  $sc.WindowStyle = 1
  $sc.Save()
}}
$desktop = [Environment]::GetFolderPath('Desktop')
$programs = [Environment]::GetFolderPath('Programs')
New-Shortcut (Join-Path $desktop 'Body Watch.lnk')
New-Shortcut (Join-Path $programs 'Body Watch.lnk')
Write-Output (Join-Path $desktop 'Body Watch.lnk')
"""

    with tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False, encoding="utf-8") as fh:
        fh.write(script)
        path = fh.name

    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path],
            capture_output=True, text=True, check=True,
        ).stdout
    finally:
        Path(path).unlink(missing_ok=True)

    return [Path(line.strip()) for line in out.splitlines() if line.strip().endswith(".lnk")]


def main() -> None:
    print(f"installing to {APP}")
    copy_app()
    links = make_shortcuts()
    print(f"python: {python_executable()}")
    for link in links:
        print(f"shortcut: {link}")
    print("\ndone - launch 'Body Watch' from the desktop.")


if __name__ == "__main__":
    main()
