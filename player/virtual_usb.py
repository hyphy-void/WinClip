"""Attach only our in-process, loopback-only devices to usbip-win2."""

import asyncio
import os
import secrets
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path

from usbip_server import Server

CLIENT = Path(os.environ.get("ProgramW6432", r"C:\Program Files")) / "USBip/usbip.exe"


async def watch_connection(server):
    await server.closed.wait()
    raise ConnectionError("Virtual USB device unexpectedly disconnected")


async def cli(*args):
    proc = await asyncio.create_subprocess_exec(
        CLIENT,
        *args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=15)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        raise RuntimeError(
            f"USBip failed {proc.returncode}: {(stdout + stderr)[:500]!r}"
        )
    return stdout.strip()


@asynccontextmanager
async def attach(device):
    # A fresh bus ID and TCP port keep two concurrent devices independent.
    busid = f"{1 + secrets.randbelow(65535)}-{100000000 + secrets.randbelow(900000000)}"
    async with Server(device, busid=busid, advertise=False) as server:
        port = await cli(
            "--tcp-port",
            str(server.port),
            "attach",
            "--remote",
            "127.0.0.1",
            "--bus-id",
            busid,
            "--once",
            "--terse",
            "--receive-mode",
            "low-latency",
        )
        if not port.isdigit() or not 1 <= int(port) <= 255:
            raise RuntimeError(f"Unexpected USBip attach response {port!r}")
        print(f"{type(device).__name__} attached on USBip port {int(port)}")
        try:
            await asyncio.wait_for(server.attached.wait(), timeout=3)
            async with asyncio.TaskGroup() as group:
                monitor = group.create_task(watch_connection(server))
                try:
                    yield server
                finally:
                    monitor.cancel()
        finally:
            if not server.closed.is_set():
                await cli("detach", "--port", port.decode("ascii"))
