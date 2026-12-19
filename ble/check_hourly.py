"""Compare 0x59 (hourly activity) day indices against 0x33 (daily totals).

Purpose: the hourly buckets from index 0 summed to 554 while the live step
counter said 2682, so either the index mapping is shifted or the unit differs.
This asks the watch directly instead of guessing.
"""

import asyncio
import os
import sys

from bleak import BleakClient
from watch import FEE3, Watch, u24

ADDR = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("BODYWATCH_ADDR", "")
if not ADDR:
    sys.exit("usage: python check_hourly.py <watch-bluetooth-address>  (or set BODYWATCH_ADDR)")


async def main() -> None:
    async with BleakClient(ADDR, timeout=20.0) as ble:
        w = Watch(ble)
        await w.attach()

        print("daily totals (0x33):")
        daily = {}
        for idx in (1, 2):
            r = await w.query(51, bytes((idx,)))
            if r and len(r) >= 10:
                daily[idx] = u24(r[1:4])
                print(f"  idx={idx}: steps={daily[idx]}  raw={r.hex(' ')}")

        print("\nhourly (0x59):")
        for idx in (0, 1, 2):
            r = await w.query(89, bytes((idx,)), timeout=6.0)
            if not r:
                print(f"  idx={idx}: no reply")
                continue
            echo = r[0]
            body = r[1:]
            body = body[:len(body) - (len(body) % 2)]
            buckets = [int.from_bytes(body[i:i + 2], "little") for i in range(0, len(body), 2)]
            total = sum(buckets)
            nonzero = {h: v for h, v in enumerate(buckets) if v}
            print(f"  idx={idx}: echoed_index={echo} buckets={len(buckets)} sum={total} "
                  f"nonzero_hours={nonzero}")
        print(f"\nfor reference: live counter and 0x33 idx=1 = {daily.get(1)}")


asyncio.run(main())
