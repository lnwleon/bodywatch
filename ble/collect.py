"""Headless collector - no UI, just fills the database.

The desktop app (app.py) runs its own collector, so you only need this if you
want data without opening the window.

    python collect.py                 # one cycle
    python collect.py --loop          # keep going
"""

import argparse
import asyncio
import time

import log_watch


async def main() -> None:
    ap = argparse.ArgumentParser(description="oraimo Watch 6R headless collector")
    ap.add_argument("--loop", action="store_true")
    ap.add_argument("--interval", type=int, default=300)
    args = ap.parse_args()

    while True:
        try:
            info = await log_watch.collect_once()
            print(f"{time.strftime('%H:%M:%S')} run {info['run_id']} steps {info['steps']} "
                  f"battery {info['battery']}% hr blocks {info['hr_blocks']}/8")
        except Exception as exc:  # noqa: BLE001
            print(f"{time.strftime('%H:%M:%S')} failed: {exc}")

        if not args.loop:
            return
        await asyncio.sleep(max(30, args.interval))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nstopped")
