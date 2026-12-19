"""Minimal MOYOUNG-V2 client for oraimo Watch 6R - read-only queries only.

Written from scratch to validate the protocol independently of the upstream SDK.
Frames: FE EA <0x20 + (total>>8)> <total & 0xFF> <cmd> <payload...>
Write channel: FEE2 (write-without-response). Replies: FEE3 notifications.

Sent commands are restricted to READ_ONLY below. No settings writes, no HR
trigger, no firmware/DFU. Every frame (both directions) is appended to
ble/log/frames.jsonl for later analysis.
"""

import asyncio
import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

from bleak import BleakClient, BleakScanner

FEE1 = "0000fee1-0000-1000-8000-00805f9b34fb"  # activity: read + notify
FEE2 = "0000fee2-0000-1000-8000-00805f9b34fb"  # command write
FEE3 = "0000fee3-0000-1000-8000-00805f9b34fb"  # protocol replies
FEA1 = "0000fea1-0000-1000-8000-00805f9b34fb"  # compact steps
BATTERY = "00002a19-0000-1000-8000-00805f9b34fb"
HR = "00002a37-0000-1000-8000-00805f9b34fb"
MANUFACTURER = "00002a29-0000-1000-8000-00805f9b34fb"
FIRMWARE = "00002a26-0000-1000-8000-00805f9b34fb"
SOFTWARE = "00002a28-0000-1000-8000-00805f9b34fb"

READ_ONLY = frozenset({33, 36, 37, 38, 39, 40, 41, 42, 43, 45, 46, 50, 51,
                       53, 55, 57, 89, 129, 130, 131, 136, 164})

LOG = Path(__file__).with_name("log") / "frames.jsonl"


def _log(direction: str, uuid: str, data: bytes) -> None:
    LOG.parent.mkdir(exist_ok=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "t": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "dir": direction,
            "uuid": uuid.split("-")[0],
            "hex": data.hex(" "),
        }) + "\n")


def build_packet(cmd: int, payload: bytes = b"") -> bytes:
    total = 5 + len(payload)
    hi = (0x20 + (total >> 8)) & 0xFF
    return b"\xFE\xEA" + bytes((hi, total & 0xFF, cmd)) + payload


def u24(b: bytes) -> int:
    return int.from_bytes(b, "little")


class Watch:
    def __init__(self, ble: BleakClient) -> None:
        self.ble = ble
        self.buf = bytearray()
        self.inbox: asyncio.Queue[tuple[int, bytes]] = asyncio.Queue()

    async def attach(self) -> None:
        await self.ble.start_notify(FEE3, self._on_frame)

    def _on_frame(self, _sender, data: bytearray) -> None:
        raw = bytes(data)
        _log("in", FEE3, raw)
        self.buf.extend(raw)
        while len(self.buf) >= 4:
            if self.buf[:2] != b"\xFE\xEA":
                del self.buf[0]
                continue
            total = ((self.buf[2] - 0x20) << 8) | self.buf[3]
            if total < 5:
                del self.buf[0]
                continue
            if len(self.buf) < total:
                break
            frame = bytes(self.buf[:total])
            del self.buf[:total]
            self.inbox.put_nowait((frame[4], frame[5:]))

    async def query(self, cmd: int, payload: bytes = b"", timeout: float = 4.0):
        if cmd not in READ_ONLY:
            raise ValueError(f"0x{cmd:02X} not in read-only allowlist")
        frame = build_packet(cmd, payload)
        await self.ble.write_gatt_char(FEE2, frame, response=False)
        _log("out", FEE2, frame)
        want = payload[0] if cmd in (51, 53, 89) and payload else None
        try:
            while True:
                rcmd, rpay = await asyncio.wait_for(self.inbox.get(), timeout)
                if rcmd != cmd:
                    continue
                if want is not None and (not rpay or rpay[0] != want):
                    continue
                return rpay
        except asyncio.TimeoutError:
            return None


def show(label: str, payload: bytes | None) -> None:
    if payload is None:
        print(f"  {label:24s} <no reply / timeout>")
    else:
        print(f"  {label:24s} {payload.hex(' ')}   ({len(payload)}B)")


async def run(address: str) -> None:
    async with BleakClient(address, timeout=20.0) as ble:
        w = Watch(ble)
        await w.attach()

        name = (await ble.read_gatt_char(MANUFACTURER)).decode(errors="replace").strip("\x00")
        print(f"\n--- GATT reads ---")
        print(f"  manufacturer             {name!r}")
        print(f"  firmware                 {(await ble.read_gatt_char(FIRMWARE)).decode(errors='replace')!r}")
        print(f"  software                 {(await ble.read_gatt_char(SOFTWARE)).decode(errors='replace')!r}")
        batt = (await ble.read_gatt_char(BATTERY))[0]
        print(f"  battery                  {batt}%")

        activity = bytes(await ble.read_gatt_char(FEE1))
        steps, dist, kcal = u24(activity[0:3]), u24(activity[3:6]), u24(activity[6:9])
        print(f"  live activity (FEE1)     {activity.hex(' ')}")
        print(f"    -> steps={steps} dist={dist} m kcal={kcal}  "
              f"({dist / steps:.3f} m/step)" if steps else "")

        compact = bytes(await ble.read_gatt_char(FEA1))
        print(f"  compact steps (FEA1)     {compact.hex(' ')}  -> {u24(compact[1:4])}")

        print(f"\n--- protocol queries (cmd, raw payload, decoded) ---")

        r = await w.query(38); show("0x26 step goal", r)
        if r and len(r) >= 4:
            print(f"    -> {u24(r[:4])} steps/day")

        r = await w.query(46); show("0x2E version", r)
        r = await w.query(42); show("0x2A units", r)
        r = await w.query(39); show("0x27 time format", r)

        for idx, dayname in ((1, "yesterday"), (2, "day before")):
            r = await w.query(51, bytes((idx,)))
            show(f"0x33 activity {dayname}", r)
            if r and len(r) >= 10:
                s, d, k = u24(r[1:4]), u24(r[4:7]), u24(r[7:10])
                print(f"    -> steps={s} dist={d} m kcal={k}")

        for idx in range(8):
            r = await w.query(53, bytes((idx,)))
            label = f"0x35 HR block {idx}"
            if not r:
                show(label, r)
                continue
            samples = [v for v in r[1:73] if v > 0]
            stats = (f"n={len(samples)} min={min(samples)} med={int(statistics.median(samples))} "
                     f"max={max(samples)}") if samples else "all zero"
            print(f"  {label:24s} bytes={len(r):3d}  idx={r[0]}  {stats}")

        r = await w.query(50, timeout=6.0)
        show("0x32 today sleep", r)
        r = await w.query(89, bytes((0,)), timeout=6.0)
        show("0x59 hourly activity", r)


async def main() -> None:
    addr = sys.argv[1] if len(sys.argv) > 1 else None
    if not addr:
        found = await BleakScanner.discover(timeout=10.0)
        for d in found:
            if d.name and "oraimo watch 6r" in d.name.lower():
                addr = d.address
                break
        if not addr:
            print("watch not found")
            return
    print(f"target {addr}")
    await run(addr)


if __name__ == "__main__":
    asyncio.run(main())
