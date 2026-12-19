"""Body Watch - desktop app entry point.

Starts the collector thread, the local API server, and an app window (Edge in
--app mode: no tabs, no address bar, no browser chrome). Closing the window
stops everything.

    python app.py                  # normal start
    python app.py --port 8799      # fixed port
    python app.py --headless       # server only, no window
"""

import argparse
import os
import subprocess
import sys
import tempfile
import threading
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import server  # noqa: E402

EDGE_CANDIDATES = [
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft/Edge/Application/msedge.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Edge/Application/msedge.exe",
]


def find_edge() -> Path | None:
    for candidate in EDGE_CANDIDATES:
        if candidate.is_file():
            return candidate
    return None


def profile_dir() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "BodyWatch"
    base.mkdir(parents=True, exist_ok=True)
    return base / "profile"


def launch_window(url: str) -> subprocess.Popen | None:
    edge = find_edge()
    if not edge:
        webbrowser.open(url)
        return None
    args = [
        str(edge),
        f"--app={url}",
        f"--user-data-dir={profile_dir()}",
        "--window-size=1440,960",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--disable-background-networking",
    ]
    return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main() -> None:
    ap = argparse.ArgumentParser(description="Body Watch desktop app")
    ap.add_argument("--port", type=int, default=8765, help="0 picks a free port")
    ap.add_argument("--interval", type=int, default=300, help="seconds between BLE cycles")
    ap.add_argument("--headless", action="store_true", help="no app window")
    ap.add_argument("--skip-first-sync", action="store_true")
    args = ap.parse_args()

    state = server.State(interval=args.interval)
    try:
        httpd = server.make_server(state, args.port)
    except OSError:
        print(f"port {args.port} is busy - falling back to a free one")
        httpd = server.make_server(state, 0)
    port = httpd.server_address[1]
    url = f"http://127.0.0.1:{port}/"

    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    threading.Thread(target=server.collector_loop, args=(state,), kwargs={"first": not args.skip_first_sync},
                     daemon=True).start()
    print(f"Body Watch listening on {url}")

    if args.headless:
        try:
            while True:
                threading.Event().wait(1)
        except KeyboardInterrupt:
            pass
        finally:
            state.stop.set()
            httpd.shutdown()
        return

    window = launch_window(url)
    print("window open - close it to quit")
    try:
        if window is not None:
            window.wait()
        else:
            while True:
                threading.Event().wait(1)
    except KeyboardInterrupt:
        if window is not None:
            window.terminate()
    finally:
        state.stop.set()
        httpd.shutdown()
        print("stopped")


if __name__ == "__main__":
    main()
