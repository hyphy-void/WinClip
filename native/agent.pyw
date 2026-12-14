"""Login-session worker. Windows Audio sessions belong to the interactive user."""

import contextlib
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class Sink:
    def __init__(self):
        self.partial = ""

    def write(self, data):
        self.partial += data
        while "\n" in self.partial:
            line, self.partial = self.partial.split("\n", 1)
            if line.strip():
                logging.getLogger("worker").info(line.rstrip())
        return len(data)

    def flush(self):
        if self.partial:
            self.write("\n")


def run():
    from native.session import HOME, main

    HOME.mkdir(parents=True, exist_ok=True)
    log = RotatingFileHandler(
        HOME / "native.log", maxBytes=1048576, backupCount=2, encoding="utf8"
    )
    logging.basicConfig(
        level=logging.INFO,
        handlers=[log],
        format="%(asctime)s %(levelname)s %(message)s",
    )
    with contextlib.redirect_stdout(Sink()), contextlib.redirect_stderr(Sink()):
        try:
            return main(["watch", *sys.argv[1:]])
        except Exception:
            logging.getLogger("worker").exception("Native playback failed")
            return 1


if __name__ == "__main__":
    raise SystemExit(run())
