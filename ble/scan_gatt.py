"""Read-only GATT explorer for oraimo Watch 6R (OSW-823).

Does NOT send vendor commands. The only write is the standard CCCD descriptor
write that bleak performs inside start_notify(), which merely enables the
notification stream. Nothing is changed on the watch.

Usage:
    pip install bleak
    python scan_gatt.py              # scan, pick best name match, explore
    python scan_gatt.py <ADDRESS>    # explore a specific device
"""

import asyncio
import datetime
import sys

from bleak import BleakClient, BleakScanner

NAME_HINTS = ("osw", "6r", "oraimo", "moyoung", "watch")
LISTEN_SECONDS = 45


def ts() -> str:
    return datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]


async def scan() -> dict:
    print("Scanning 10s (phone Bluetooth must be OFF, watch unpaired/idle)...\n")
    found = await BleakScanner.discover(timeout=10.0, return_adv=True)
    if not found:
        print("Nothing found. Is the watch awake and not connected to the phone?")
        return {}
    for addr, (dev, adv) in found.items():
        name = dev.name or adv.local_name or "?"
        print(f"  {addr}  rssi={adv.rssi:4d}  {name!r}")
        if adv.manufacturer_data:
            print(f"      mfr={ {k: v.hex() for k, v in adv.manufacturer_data.items()} }")
        if adv.service_uuids:
            print(f"      adv_uuids={adv.service_uuids}")
    return found


def pick(found: dict) -> str | None:
    for addr, (dev, adv) in found.items():
        name = (dev.name or adv.local_name or "").lower()
        if any(h in name for h in NAME_HINTS):
            return addr
    return None


async def explore(addr: str) -> None:
    print(f"\nConnecting to {addr} ...")
    async with BleakClient(addr, timeout=20.0) as client:
        print(f"Connected: {client.is_connected}")

        print("\n=== GATT table ===")
        notifiable = []
        for svc in client.services:
            print(f"[svc] {svc.uuid}  {svc.description}")
            for ch in svc.characteristics:
                props = ",".join(sorted(ch.properties))
                print(f"    [chr] {ch.uuid}  ({props})  handle={ch.handle}")
                for d in ch.descriptors:
                    print(f"        [dsc] {d.uuid}")
                if {"notify", "indicate"} & set(ch.properties):
                    notifiable.append(ch.uuid)

        print("\n=== Readable characteristics (read-only) ===")
        for svc in client.services:
            for ch in svc.characteristics:
                if "read" not in ch.properties:
                    continue
                try:
                    val = await client.read_gatt_char(ch)
                    print(f"  {ch.uuid}: {val.hex(' ')}  ({len(val)}B)")
                except Exception as exc:  # noqa: BLE001
                    print(f"  {ch.uuid}: read failed -> {exc!r}")

        print(f"\n=== Notifications, {LISTEN_SECONDS}s ===")
        if not notifiable:
            print("  no notify/indicate characteristics advertised")

        def make_cb(uuid: str):
            def cb(_sender, data: bytearray) -> None:
                print(f"{ts()} <- {uuid}  {len(data):3d}B  {bytes(data).hex(' ')}")
            return cb

        for uuid in notifiable:
            try:
                await client.start_notify(uuid, make_cb(uuid))
                print(f"  subscribed {uuid}")
            except Exception as exc:  # noqa: BLE001
                print(f"  subscribe {uuid} failed -> {exc!r}")

        print("  (press Ctrl+C to stop early)\n")
        try:
            await asyncio.sleep(LISTEN_SECONDS)
        except asyncio.CancelledError:
            pass
        finally:
            for uuid in notifiable:
                try:
                    await client.stop_notify(uuid)
                except Exception:  # noqa: BLE001
                    pass
    print("Disconnected.")


async def main() -> None:
    found = await scan()
    if not found:
        return
    addr = sys.argv[1] if len(sys.argv) > 1 else pick(found)
    if not addr:
        print("\nNo name match. Re-run: python scan_gatt.py <ADDRESS>")
        return
    await explore(addr)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nstopped")
