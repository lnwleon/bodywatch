"""One read-only collection cycle: watch -> SQLite.

Used by the desktop app, by collect.py (headless) and directly from the CLI.
Writes nothing to the watch; only allow-listed read commands are sent.
"""

import asyncio
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from bleak import BleakClient, BleakScanner
from payload import DEFAULT_SOURCE as SOURCE
from watch import BATTERY, FEE1, FEA1, FIRMWARE, MANUFACTURER, SOFTWARE, Watch, u24

DB = Path(__file__).with_name("data") / "watch.db"
NAME_NEEDLE = "oraimo watch 6r"

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_utc TEXT NOT NULL,
    address TEXT, firmware TEXT, software TEXT,
    battery_pct INTEGER, steps INTEGER, dist_m INTEGER, kcal INTEGER,
    source TEXT NOT NULL DEFAULT 'oraimo-watch-6r/ble',
    quality TEXT NOT NULL DEFAULT 'ok'
);
CREATE TABLE IF NOT EXISTS daily (
    run_id INTEGER NOT NULL, day_index INTEGER NOT NULL,
    steps INTEGER, dist_m INTEGER, kcal INTEGER,
    PRIMARY KEY (run_id, day_index)
);
CREATE TABLE IF NOT EXISTS hr (
    run_id INTEGER NOT NULL, block INTEGER NOT NULL, slot INTEGER NOT NULL,
    bpm INTEGER NOT NULL,
    PRIMARY KEY (run_id, block, slot)
);
CREATE TABLE IF NOT EXISTS sleep (
    run_id INTEGER NOT NULL, seq INTEGER NOT NULL,
    stage_code INTEGER, hour INTEGER, minute INTEGER,
    PRIMARY KEY (run_id, seq)
);
"""


# Columns added after the first release; older databases get them on connect.
RUN_COLUMNS = {
    "source": "TEXT NOT NULL DEFAULT 'oraimo-watch-6r/ble'",
    "quality": "TEXT NOT NULL DEFAULT 'ok'",
}


def _migrate(conn: sqlite3.Connection) -> None:
    have = {row[1] for row in conn.execute("PRAGMA table_info(runs)")}
    changed = False
    for name, ddl in RUN_COLUMNS.items():
        if name not in have:
            conn.execute(f"ALTER TABLE runs ADD COLUMN {name} {ddl}")
            changed = True
    if changed:
        conn.commit()


def connect_db() -> sqlite3.Connection:
    DB.parent.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB)
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


async def find_watch(attempts: int = 3) -> str | None:
    for attempt in range(attempts):
        for device in await BleakScanner.discover(timeout=10.0):
            if device.name and NAME_NEEDLE in device.name.lower():
                return device.address
        if attempt + 1 < attempts:
            await asyncio.sleep(2.0)
    return None


def last_known_address() -> str | None:
    """Address from the newest run - lets us skip the scan entirely."""
    try:
        conn = connect_db()
        row = conn.execute(
            "SELECT address FROM runs WHERE address IS NOT NULL AND address != ''"
            " ORDER BY id DESC LIMIT 1"
        ).fetchone()
        conn.close()
    except sqlite3.Error:
        return None
    return row[0] if row else None


async def open_watch() -> tuple[str, BleakClient]:
    """Direct connect to the last known address, scanning only as a fallback."""
    known = last_known_address()
    if known:
        try:
            ble = BleakClient(known, timeout=20.0)
            await ble.connect()
            return known, ble
        except Exception:  # noqa: BLE001 - stale address, adapter not ready, watch asleep
            pass

    addr = await find_watch()
    if not addr:
        raise RuntimeError("watch not found - is it nearby, awake, and disconnected from the phone?")
    ble = BleakClient(addr, timeout=20.0)
    await ble.connect()
    return addr, ble


async def collect_once() -> dict:
    addr, ble = await open_watch()
    try:
        return await _collect(ble, addr)
    finally:
        try:
            await ble.disconnect()
        except Exception:  # noqa: BLE001
            pass


async def _collect(ble: BleakClient, addr: str) -> dict:
    w = Watch(ble)
    await w.attach()

    manufacturer = (await ble.read_gatt_char(MANUFACTURER)).decode(errors="replace").strip("\x00")
    if manufacturer != "MOYOUNG-V2":
        raise RuntimeError(f"unexpected manufacturer {manufacturer!r}")

    firmware = (await ble.read_gatt_char(FIRMWARE)).decode(errors="replace").strip("\x00")
    software = (await ble.read_gatt_char(SOFTWARE)).decode(errors="replace").strip("\x00")
    battery = (await ble.read_gatt_char(BATTERY))[0]

    live = bytes(await ble.read_gatt_char(FEE1))
    steps, dist, kcal = u24(live[0:3]), u24(live[3:6]), u24(live[6:9])
    compact = u24(bytes(await ble.read_gatt_char(FEA1))[1:4])

    conn = connect_db()
    cur = conn.execute(
        "INSERT INTO runs (ts_utc, address, firmware, software, battery_pct, steps, dist_m, kcal,"
        " source, quality) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (datetime.now(timezone.utc).isoformat(timespec="seconds"), addr, firmware,
         software, battery, steps, dist, kcal, SOURCE, "ok"),
    )
    run_id = cur.lastrowid

    for idx in (1, 2):
        r = await w.query(51, bytes((idx,)))
        if r and len(r) >= 10:
            conn.execute("INSERT OR REPLACE INTO daily VALUES (?,?,?,?,?)",
                         (run_id, idx, u24(r[1:4]), u24(r[4:7]), u24(r[7:10])))

    hr_blocks = 0
    for block in range(8):
        r = await w.query(53, bytes((block,)))
        if not r:
            continue
        hr_blocks += 1
        for slot, bpm in enumerate(r[1:73]):
            if bpm:  # 0 means "not measured", not 0 bpm
                conn.execute("INSERT OR REPLACE INTO hr VALUES (?,?,?,?)",
                             (run_id, block, slot, bpm))

    r = await w.query(50, timeout=6.0)
    if r and len(r) % 3 == 0:
        for seq in range(0, len(r), 3):
            conn.execute("INSERT OR REPLACE INTO sleep VALUES (?,?,?,?,?)",
                         (run_id, seq // 3, r[seq], r[seq + 1], r[seq + 2]))

    flags = []
    if compact != steps:
        flags.append("steps-mismatch")
    if hr_blocks == 0:
        flags.append("no-hr")
    elif hr_blocks < 8:
        flags.append("partial-hr")
    if flags:
        conn.execute("UPDATE runs SET quality=? WHERE id=?", ("+".join(flags), run_id))

    conn.commit()
    conn.close()

    return {
        "run_id": run_id,
        "battery": battery,
        "steps": steps,
        "dist_m": dist,
        "kcal": kcal,
        "compact": compact,
        "hr_blocks": hr_blocks,
        "mismatch": compact != steps,
    }


def report() -> None:
    import payload

    data = payload.build_payload()
    if not data.get("ok"):
        print(data.get("error", "no data"))
        return
    dev = data["device"]
    print(f"last sample {dev['last_seen']}  battery {dev['battery']}%  steps today {dev['steps_today']}")
    for d in data["days"]:
        print(f"  {d['date']}  {d['steps']} steps, {d['dist_m']} m, {d['kcal']} kcal")
    print(f"  {data['quality']['hr_points']} heart-rate slots, "
          f"{data['quality']['snapshots']} snapshots")


async def main() -> None:
    if "--report" in sys.argv:
        report()
        return
    try:
        info = await collect_once()
    except Exception as exc:  # noqa: BLE001
        print(f"collection failed: {exc}")
        return
    print(f"run {info['run_id']} saved  battery {info['battery']}%  "
          f"steps {info['steps']} ({info['dist_m']} m, {info['kcal']} kcal)  "
          f"hr blocks {info['hr_blocks']}/8")
    if info["mismatch"]:
        print(f"  NOTE: compact step count {info['compact']} != live {info['steps']}")


if __name__ == "__main__":
    asyncio.run(main())
