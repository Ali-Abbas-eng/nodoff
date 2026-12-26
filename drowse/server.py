"""A web server only this computer can reach: for the browser extension and the settings page."""

import base64
import hashlib
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import PORT

log = logging.getLogger(__name__)
HERE = Path(__file__).parent
MANIFEST = HERE.parent / "extension" / "manifest.json"


APP_ORIGIN = "drowse://app"  # the Drowse app itself, for what plays inside it


def extension_origin() -> str:
    """Chrome derives an extension's id from its public key."""
    key = base64.b64decode(json.loads(MANIFEST.read_text(encoding="utf-8"))["key"])
    digest = hashlib.sha256(key).hexdigest()[:32]
    return "chrome-extension://" + "".join(chr(ord("a") + int(c, 16)) for c in digest)


UI = HERE / "ui"
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml"}


def serve(app, port: int = PORT) -> ThreadingHTTPServer:
    extension = extension_origin()
    own = f"http://127.0.0.1:{port}"
    from_extension, from_page, reads = app.routes()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def answer(self, code: int, body: bytes = b"", kind: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'")
            self.end_headers()
            self.wfile.write(body)

        def local(self) -> bool:
            # A website can point its own name at 127.0.0.1; the Host header gives it away.
            return self.headers.get("Host") == f"127.0.0.1:{port}"

        def do_GET(self):
            if not self.local():
                return self.answer(403)
            path = self.path.split("?")[0]
            if path in reads:
                result = reads[path]()
                if isinstance(result, tuple):
                    return self.answer(200, *result)
                return self.answer(200, json.dumps(result).encode())
            name = "index.html" if path == "/" else path.removeprefix("/ui/")
            file = (UI / name).resolve()
            if file.parent == UI.resolve() and file.suffix in TYPES and file.is_file():
                return self.answer(200, file.read_bytes(), TYPES[file.suffix])
            self.answer(404)

        def do_POST(self):
            origin = self.headers.get("Origin")
            handler = (from_extension if origin in (extension, APP_ORIGIN) else from_page if origin == own else {}).get(self.path)
            if not self.local() or handler is None:
                return self.answer(403)
            try:
                size = int(self.headers.get("Content-Length", 0))
                if size > 20000:
                    return self.answer(413)
                result = handler(json.loads(self.rfile.read(size) or b"{}"))
            except (ValueError, KeyError, TypeError, AttributeError, StopIteration) as error:
                return self.answer(400, json.dumps({"error": str(error)}).encode())
            self.answer(200, json.dumps(result).encode())

    class Server(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            log.debug("connection dropped", exc_info=True)  # a closed tab, nothing to fix

    server = Server(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True, name="server").start()
    return server
