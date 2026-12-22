"""Hands the interface to the window and its clicks to the program. Reachable from this computer only."""
import json
import mimetypes
import os
import re
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
PAGES = {"/": ("index.html", "text/html; charset=utf-8"), "/style.css": ("style.css", "text/css; charset=utf-8"),
         "/app.js": ("app.js", "text/javascript; charset=utf-8"), "/icon.png": ("icon.png", "image/png")}
MINE = {"app": "cinehomefx"}


def make(program, port, quit=lambda: None):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def reply(self, body, kind="application/json", status=200):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def trusted(self):
            """Only our own page may talk to us: no other website, not even one that pretends to be localhost."""
            port = self.server.server_port
            return self.headers.get("Host") in (f"localhost:{port}", f"127.0.0.1:{port}") and self.headers.get("Sec-Fetch-Site", "none") in ("same-origin", "none")

        def media(self, name):
            film = program.playable(name)
            if not film:
                return self.reply({"error": "There is no playable copy yet"}, status=404)
            size = os.path.getsize(film)
            m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", ""))
            start, stop = 0, size - 1
            if m and (m[1] or m[2]):
                start, stop = (int(m[1]), min(int(m[2] or size - 1), size - 1)) if m[1] else (max(0, size - int(m[2])), size - 1)
            if start > stop:
                return self.reply({"error": "range"}, status=416)
            self.send_response(206 if m else 200)
            self.send_header("Content-Type", mimetypes.guess_type(film)[0] or "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(stop - start + 1))
            if m:
                self.send_header("Content-Range", f"bytes {start}-{stop}/{size}")
            self.end_headers()
            left = stop - start + 1
            with open(film, "rb") as f:
                f.seek(start)
                while left > 0 and (chunk := f.read(min(left, 1 << 18))):
                    try:
                        self.wfile.write(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        self.close_connection = True
                        return
                    left -= len(chunk)

        def do_GET(self):
            path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
            if not self.trusted():
                return self.reply({"error": "refused"}, status=403)
            if path in PAGES:
                with open(os.path.join(WEB, PAGES[path][0]), "rb") as f:
                    return self.reply(f.read(), PAGES[path][1])
            try:
                if path == "/api/hello":
                    return self.reply(MINE)
                if path == "/api/state":
                    return self.reply(program.state())
                if m := re.match(r"^/api/films/([a-z0-9-]{1,40})$", path):
                    return self.reply(program.document(m[1]))
                if m := re.match(r"^/media/([a-z0-9-]{1,40})$", path):
                    return self.media(m[1])
            except (ValueError, OSError) as e:
                return self.reply({"error": str(e)}, status=404)
            self.reply({"error": "not found"}, status=404)

        def do_POST(self):
            # JSON content type forces a CORS preflight, so other websites cannot post here
            length = int(self.headers.get("Content-Length") or 0)
            if not self.trusted() or self.headers.get("Content-Type") != "application/json" or length > 2_000_000:
                self.close_connection = True
                return self.reply({"error": "refused"}, status=403)
            body = self.rfile.read(length)
            m = re.match(r"^/api/([a-z-]{1,30})$", self.path)
            if m and m[1] == "quit":
                self.reply({})
                return quit()
            action = getattr(program, "do_" + m[1].replace("-", "_"), None) if m else None
            if action is None:
                return self.reply({"error": "not found"}, status=404)
            try:
                self.reply(action(**(json.loads(body) if body else {})))
            except (ValueError, ConnectionError, RuntimeError, OSError) as e:
                self.reply({"error": str(e)}, status=400)
            except Exception as e:                           # the window shows it; the program goes on
                self.reply({"error": f"{type(e).__name__}: {e}"}, status=400)

    class Server(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request, client_address):     # a closed window is not an error
            pass

    return Server(("127.0.0.1", port), Handler)
