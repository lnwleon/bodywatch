"""Hourly-bucket calibration test, in two phases.

    python walk_test.py before   # snapshot now
    ... walk about 120 steps ...
    python walk_test.py after    # compare

Two phases instead of a countdown, so the timing does not matter: the live step
counter tells us exactly how many steps you actually took in between.
"""

import asyncio
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from bleak import BleakClient
from watch import FEE1, Watch, u24

_argv = [a for a in sys.argv[1:] if a not in ("before", "after")]
ADDR = _argv[0] if _argv else os.environ.get("BODYWATCH_ADDR", "")
if not ADDR:
    sys.exit("usage: python walk_test.py before <watch-bluetooth-address>  (or set BODYWATCH_ADDR)")
STATE = Path(__file__).with_name("data") / "walk_state.json"


def buckets(payload: bytes) -> list[int]:
    body = payload[1:]
    body = body[:len(body) - (len(body) % 2)]
    return [int.from_bytes(body[i:i + 2], "little") for i in range(0, len(body), 2)]


async def probe() -> dict:
    async with BleakClient(ADDR, timeout=20.0) as ble:
        w = Watch(ble)
        await w.attach()
        live = u24(bytes(await ble.read_gatt_char(FEE1))[0:3])
        r = await w.query(89, bytes((0,)), timeout=6.0)
        return {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "live": live,
            "buckets": buckets(r) if r else [],
            "sum": sum(buckets(r)) if r else None,
        }


def show(tag: str, s: dict) -> None:
    print(f"{tag} {s['ts']}  live={s['live']}  sum={s['sum']}")
    print(f"  buckets: {s['buckets']}")


async def main() -> None:
    mode = (sys.argv[1] if len(sys.argv) > 1 else "before").lower()
    if mode not in ("before", "after"):
        print("usage: python walk_test.py before|after [address]")
        return

    current = await probe()
    show(mode.upper(), current)

    if mode == "before":
        STATE.parent.mkdir(exist_ok=True)
        STATE.write_text(json.dumps(current), encoding="utf-8")
        print("\nsaved. walk ~120 steps, then run:  python walk_test.py after")
        return

    if not STATE.exists():
        print("\nno 'before' snapshot - run: python walk_test.py before")
        return
    before = json.loads(STATE.read_text(encoding="utf-8"))
    steps_taken = current["live"] - before["live"]
    print(f"\nsteps taken between snapshots: {steps_taken}")

    b1, b2 = before["buckets"], current["buckets"]
    if not b1 or len(b1) != len(b2):
        print("bucket arrays not comparable")
        return

    changed = {i: (b1[i], b2[i]) for i in range(len(b1)) if b1[i] != b2[i]}
    print(f"changed buckets: {changed or 'none'}")
    print(f"bucket sum: {before['sum']} -> {current['sum']}  (delta {current['sum'] - before['sum']})")

    if changed:
        i = max(changed, key=lambda k: changed[k][1] - changed[k][0])
        d = changed[i][1] - changed[i][0]
        print(f"\nbucket {i} moved by +{d} for {steps_taken} real steps")
        print(f"  -> ratio {d / steps_taken:.2f} bucket-units per step" if steps_taken else "")
    else:
        print("\nno bucket moved: 0x59 is not a live step counter.")


asyncio.run(main())
