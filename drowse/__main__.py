import argparse
import logging
import logging.handlers
import sys

from . import windows
from .config import HOME


def main() -> None:
    parser = argparse.ArgumentParser(prog="drowse", description=__import__("drowse").__doc__)
    parser.add_argument("--download", action="store_true", help="fetch the speech model and exit")
    parser.add_argument("--quiet", action="store_true", help="kept for old shortcuts; does nothing")
    parser.add_argument("--parent", type=int, help="stop when this process (the Drowse app) ends")
    options = parser.parse_args()

    if options.download:
        from .speech import download

        print(f"Speech model ready in {download()}")
        return

    HOME.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(HOME / "drowse.log", maxBytes=500_000, backupCount=1, encoding="utf-8")
    logging.basicConfig(handlers=[handler], level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not windows.only_instance():
        return  # the service is already running
    windows.use_real_pixels()

    from .app import App

    logging.info("started")
    app = App()
    if options.parent:
        windows.when_gone(options.parent, lambda: app.post(app.quit))
    app.run()


if __name__ == "__main__":  # the speech process imports this file too
    main()
