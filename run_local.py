#!/usr/bin/env python3
"""Run Silent Cinema Speaks on your own computer.

    python3 run_local.py              demo mode (no key)
    SARVAM_API_KEY=... python3 run_local.py

A .env file next to this script is read too. Nothing to install.
"""
import argparse
import os
import pathlib
import re
import sys
import threading
import urllib.parse
import webbrowser
from http.server import ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".mp4": "video/mp4", ".webm": "video/webm",
         ".svg": "image/svg+xml", ".png": "image/png"}


def load_env(path):
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            name, value = line.split("=", 1)
            value = value.strip().strip('"').strip("'")
            if value and not os.environ.get(name.strip()):
                os.environ[name.strip()] = value


load_env(ROOT / ".env")
sys.path.insert(0, str(ROOT / "api"))
import voice  # noqa: E402


class Local(voice.handler):
    def do_GET(self):
        path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
        if path.startswith("/api/"):
            if path != "/api/voice":
                return self.send(404, {"error": "Not found."})
            return super().do_GET()
        self.static("index.html" if path == "/" else path.lstrip("/"))

    def do_POST(self):
        if urllib.parse.urlsplit(self.path).path != "/api/voice":
            return self.send(404, {"error": "Not found."})
        return super().do_POST()

    def static(self, name):
        target = (PUBLIC / name).resolve()
        if PUBLIC not in target.parents or not target.is_file():
            return self.send(404, {"error": "Not found."})
        size = target.stat().st_size
        start, end, code = 0, size - 1, 200
        # Browsers need byte ranges to seek inside a video.
        wanted = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", ""))
        if wanted and wanted.group(0) != "bytes=-":
            first, last = wanted.groups()
            if first:
                start, end = int(first), min(int(last) if last else size - 1, size - 1)
            else:
                start = max(0, size - int(last))
            if start > end:
                return self.send(416, {"error": "Bad range."})
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", TYPES.get(target.suffix, "application/octet-stream"))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if code == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.end_headers()
        with target.open("rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(65536, left))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return
                left -= len(chunk)


def main():
    ap = argparse.ArgumentParser(description="Run Silent Cinema Speaks locally.")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--open", action="store_true", help="open the page in your browser")
    args = ap.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Local)
    url = "http://localhost:%d" % args.port
    print("Silent Cinema Speaks: %s  (%s)" % (url, "live voices" if voice.api_key() else "demo mode, no key"))
    print("Press Ctrl+C to stop.")
    if args.open:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
