import argparse
import logging
import logging.handlers
import sys

from . import windows
from .config import HOME


def ask_to_open() -> None:
    import time
    import urllib.request

    from .config import PORT

    windows.let_others_come_forward()
    own = f"http://127.0.0.1:{PORT}"
    for _ in range(20):  # the other one may still be starting
        try:
            urllib.request.urlopen(urllib.request.Request(f"{own}/api/open", b"{}", {"Origin": own}), timeout=3).close()
            return
        except OSError:
            time.sleep(0.5)


def main() -> None:
    parser = argparse.ArgumentParser(prog="nodoff", description=__import__("nodoff").__doc__)
    parser.add_argument("--download", action="store_true", help="fetch the speech model and exit")
    parser.add_argument("--quiet", action="store_true", help="start in the tray without opening the window")
    options = parser.parse_args()

    if options.download:
        from .speech import download

        print(f"Speech model ready in {download()}")
        return

    HOME.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(HOME / "nodoff.log", maxBytes=500_000, backupCount=1, encoding="utf-8")
    logging.basicConfig(handlers=[handler], level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not windows.only_instance():
        # Opening Nodoff from the Start menu while it runs does what clicking the moon does.
        if not options.quiet:
            ask_to_open()
        return
    windows.use_real_pixels()

    from .app import App

    logging.info("started")
    app = App()
    if not options.quiet:
        app.open_window("" if (HOME / "welcomed").exists() else "?welcome")
    app.run()


if __name__ == "__main__":  # the speech process imports this file too
    main()
