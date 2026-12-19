"""Turn the Windows Bluetooth radio on if it is off. Prints all radio states."""

import asyncio

from winrt.windows.devices.radios import Radio, RadioState


async def main() -> None:
    radios = await Radio.get_radios_async()
    for r in radios:
        print(f"{r.kind.name:12s} {r.name!r:40s} state={r.state.name}")

    bt = [r for r in radios if r.kind.name == "BLUETOOTH"]
    if not bt:
        print("no Bluetooth radio reported")
        return

    for r in bt:
        if r.state != RadioState.ON:
            print(f"turning on {r.name!r} ...")
            status = await r.set_state_async(RadioState.ON)
            print("result:", status.name)
        else:
            print(f"{r.name!r} already on")


asyncio.run(main())
