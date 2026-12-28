#!/usr/bin/env python3
"""Serve only selected video-frames reports and their playback assets on this Mac."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import mimetypes
from pathlib import Path
from socketserver import TCPServer
import re
import secrets
import time
from urllib.parse import urlsplit

PAGES = {'review.html', 'compare.html'}
ASSETS = {'playback.mp4', 'speech.srt', 'youtube.srt', 'reviewed.srt', 'speech.txt', 'dialogue.txt',
          'timeline.csv', 'report.json', 'comparison.md', 'differences.json', 'comparison.json'}


def interval(header, size):
    """One inclusive HTTP byte range, including open-ended and suffix requests."""
    if not header:
        return 0, size-1
    match = re.fullmatch(r'bytes=(\d*)-(\d*)', header.strip())
    if not match or not any(match.groups()):
        raise ValueError
    start, end = match.groups()
    if not start:
        start, end = max(0, size-int(end)), size-1
    else:
        start, end = int(start), min(int(end), size-1) if end else size-1
    if not 0 <= start <= end < size:
        raise ValueError
    return start, end


class LocalServer(ThreadingHTTPServer):
    def server_bind(self):
        # No reverse DNS lookup is needed for this fixed loopback endpoint.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


class ReportHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.do_GET()

    def route(self):
        if self.headers.get('Host') != '127.0.0.1:%s' % self.server.server_port:
            return None
        path = urlsplit(self.path).path
        for prefix, page in self.server.pages.items():
            if not path.startswith(prefix):
                continue
            name = path[len(prefix):]
            # Related reports are available only if explicitly selected together.
            parent = page.parent
            for other in self.server.pages.values():
                if other.parent.parent == parent and name.startswith(other.parent.name+'/'):
                    parent = other.parent
                    name = name[len(parent.name)+1:]
                    break
            if not ((name in PAGES and parent/name in self.server.pages.values()) or name in ASSETS or
                    re.fullmatch(r'(?:bundle/)?frames/(?:f_)?[0-9]+\.jpg', name)):
                continue
            target = parent/name
            if target.resolve() == target and target.is_file():
                return target
        return None

    def do_GET(self):
        path = self.route()
        if not path:
            self.send_error(404)
            return
        self.server.last_use = time.monotonic()
        with path.open('rb') as f:
            size = f.seek(0, 2)
            header = self.headers.get('Range')
            try:
                a, b = interval(header, size)
            except ValueError:
                self.send_response(416)
                self.send_header('Content-Range', f'bytes */{size}')
                self.end_headers()
                return
            self.send_response(206 if header else 200)
            self.send_header('Content-Type', mimetypes.guess_type(path.name)[0] or 'application/octet-stream')
            self.send_header('Content-Length', str(b-a+1))
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Cache-Control', 'private, no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
            self.send_header('Content-Security-Policy', "default-src 'none'; media-src 'self' blob:; "
                             "img-src 'self' data:; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                             "base-uri 'none'; form-action 'none'")
            if header:
                self.send_header('Content-Range', f'bytes {a}-{b}/{size}')
            self.end_headers()
            if self.command == 'HEAD':
                return
            f.seek(a)
            left = b-a+1
            try:
                while left:
                    data = f.read(min(left, 256*1024))
                    if not data:
                        break
                    self.wfile.write(data)
                    left -= len(data)
                    self.server.last_use = time.monotonic()
            except (BrokenPipeError, ConnectionResetError):
                pass  # Native scrubbing cancels pending requests.


def server(pages, handler=ReportHandler):
    paths = [p.resolve(strict=True) for p in pages]
    if not paths or any(p.name not in PAGES or not p.is_file() for p in paths):
        raise ValueError('Expected review.html or compare.html')
    httpd = LocalServer(('127.0.0.1', 0), handler)
    token = secrets.token_urlsafe(24)
    httpd.pages = {f'/{token}/{i}/': p for i, p in enumerate(paths)}
    httpd.last_use = time.monotonic()
    httpd.timeout = 1
    return httpd


def serve(httpd, minutes=120):
    with httpd:
        for prefix, path in httpd.pages.items():
            print(path, f'http://127.0.0.1:{httpd.server_port}{prefix}{path.name}', flush=True)
        while time.monotonic()-httpd.last_use < 60*minutes:
            httpd.handle_request()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pages', nargs='+', type=Path)
    parser.add_argument('--idle-minutes', type=int, default=120)
    args = parser.parse_args()
    try:
        serve(server(args.pages), args.idle_minutes)
    except KeyboardInterrupt:
        pass
