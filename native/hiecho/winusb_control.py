"""Compare Hiecho gate conditions with the existing WinUSB probe.

Only this optional test takes over the adapter. Use a non-Bluetooth keyboard.
"""

import argparse
import asyncio
import logging
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
CASES = ("outbound", "advertise-only", "neither")


def child(mode, args):
    import play

    options = play.options(args)
    if options.source != "probe" or options.sync:
        raise ValueError("Only the probe without bond synchronization is supported")
    print("WinUSB control with default inbound echoes:", mode)
    configure = play.configure
    send_echo = play.send_echo

    def setup(device):
        configure(device)
        if mode == "neither":
            del device.sdp_service_records[0x10002]

    def send(conn, svc, cmd, payload):
        if mode == "outbound" and (svc, cmd) != (9, 1):
            send_echo(conn, svc, cmd, payload)

    # play.configure falls back to the standard echo when response returns None.
    play.response = lambda data: None
    play.configure = setup
    play.send_echo = send
    logging.basicConfig(level=logging.ERROR)
    play.mt6639.start()
    try:
        asyncio.run(play.run(options))
    except RuntimeError as error:
        if str(error) != "No L2HC 2.0 sink offered":
            raise
        print("No L2HC V2 sink offered")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=CASES)
    opts, extra = parser.parse_known_args()
    sys.path.insert(0, str(ROOT / "player"))
    if extra and extra[0] == "--child":
        child(opts.mode, extra[1:])
        return 0
    if extra:
        parser.error("Unexpected arguments")

    import launch

    class ProbeProcess:
        # Keep the original launcher's device selection, recovery and stop path.
        # Only change the child command in this process. Never edit player/.
        def __getattr__(self, name):
            return getattr(subprocess, name)

        @staticmethod
        def Popen(command):
            if command[2] != str(ROOT / "player/play.py"):
                raise RuntimeError("Unexpected WinUSB launcher command")
            return subprocess.Popen(
                [
                    *command[:2],
                    str(Path(__file__).resolve()),
                    opts.mode,
                    "--child",
                    *command[3:],
                ]
            )

    with patch.object(launch, "subprocess", ProbeProcess()):
        return launch.run(
            SimpleNamespace(restore=False, sync=False), ["--source", "probe"]
        )


if __name__ == "__main__":
    sys.exit(main())
