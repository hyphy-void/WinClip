"""Start the MT6639 Bluetooth function using the OEM driver's volatile RAM image.

WMT sequence and section format based on BlueCaster mediatek.rs (MIT).
No flash programming. The driver package stays in Windows' DriverStore.
"""

import contextlib
import os
import struct
import time
from pathlib import Path

import usb1


def image_sections(container):
    if container[:4] != b"MTK-":
        raise ValueError("not a MediaTek container")
    for i in range(int.from_bytes(container[4:6], "little")):
        name, pos, size = struct.unpack_from("<48s16xII", container, 16 + 76 * i)
        if name.rstrip(b"\0").lower() == b"bt_ram_code_mt6639_2_1_hdr.bin":
            break
    else:
        raise ValueError("missing MT6639 RAM code")
    fw = container[pos : pos + size]
    (count,) = struct.unpack_from("<I", fw, 44)
    if len(fw) != size or not 1 <= count <= 64:
        raise ValueError("invalid RAM image size")
    sections = {}
    for i in range(count):
        start = 96 + i * 64
        words = struct.unpack_from("<16I", fw, start)
        offset, length, kind = words[1], words[4], words[7]
        if not length:
            continue
        if offset + length > size:
            raise ValueError("invalid section")
        sections.setdefault(
            kind, (fw[start + 12 : start + 64], fw[offset : offset + length])
        )
    return [sections[t] for t in (0, 2, 3, 128, 144, 65536) if t in sections]


def wmt(h, op, flag, body):
    data = (
        struct.pack("<HBBBH B", 0xFC6F, len(body) + 5, 1, op, len(body) + 1, flag)
        + body
    )
    h.controlWrite(0x20, 0, 0, 0, data, timeout=2000)
    end = time.monotonic() + 3
    while time.monotonic() < end:
        response = h.controlRead(0xC0, 1, 0x30, 0, 64, timeout=2000)
        if not response:
            time.sleep(0.001)
            continue
        if (
            len(response) < 7
            or response[0] not in (0xE4, 0xFF)
            or response[2:4] != bytes((2, op))
            or response[1] + 2 > len(response)
        ):
            raise RuntimeError(f"unexpected WMT response {response.hex()}")
        return response[6], response[7 : 2 + response[1]]
    raise TimeoutError("no WMT response")


def open_controller(ctx, wait_ready):
    # WinUSB can be assigned before the interface is published. Retry only
    # discovery and the read-only chip check, never a controller write.
    deadline = time.monotonic() + (1 if wait_ready else 0)
    while True:
        try:
            device = ctx.getByVendorIDAndProductID(0x0489, 0xE110)
            if device:
                handle = device.open()
                try:
                    handle.claimInterface(0)
                    chip = handle.controlRead(
                        0xC0, 0x63, 0x7001, 0x0200, 4, timeout=1000
                    )
                    if chip != bytes.fromhex("39660000"):
                        raise RuntimeError("Expected MT6639")
                    return handle
                except BaseException:
                    handle.close()
                    raise
            if time.monotonic() >= deadline:
                raise RuntimeError("No 0489:E110 adapter")
        except usb1.USBError:
            if time.monotonic() >= deadline:
                raise
        time.sleep(0.1)


def start(*, wait_ready=False):
    with (
        usb1.USBContext() as ctx,
        contextlib.closing(open_controller(ctx, wait_ready)) as h,
    ):
        h.controlWrite(0x20, 0, 0, 0, bytes.fromhex("011000"), timeout=1000)
        reply = h.interruptRead(0x81, 64, timeout=2000)
        if reply[3:6] == bytes.fromhex("011000"):
            return
        if reply[3:6] != bytes.fromhex("01100c"):
            raise RuntimeError(f"unexpected controller reply {reply.hex()}")
        store = Path(os.environ["SystemRoot"]) / "System32/DriverStore/FileRepository"
        files = list(store.glob("mtkbtfilter.inf_*/mtkbt.dat"))
        if len(files) != 1:
            raise RuntimeError("Expected one installed MediaTek driver package")
        sections = image_sections(files[0].read_bytes())
        if not sections:
            raise RuntimeError("empty firmware")
        for spec, data in sections:
            for _ in range(20):
                status, _ = wmt(h, 1, 0, b"\0" + spec)
                if status != 1:
                    break
                time.sleep(0.1)
            print("MT6639 section", len(data), "status", status)
            if status == 2:
                continue
            if status != 0:
                raise RuntimeError("controller refused section")
            for i in range(0, len(data), 250):
                flag = 1 if not i else 3 if i + 250 >= len(data) else 2
                result, _ = wmt(h, 1, flag, data[i : i + 250])
                if result:
                    raise RuntimeError(f"chunk status {result}")
        time.sleep(0.1)
        print("MT6639 setup", wmt(h, 0x55, 2, bytes.fromhex("020103030301")))
        print("Bluetooth on", wmt(h, 6, 0, b"\1"))
        time.sleep(0.25)


if __name__ == "__main__":
    start()
