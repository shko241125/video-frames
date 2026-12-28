#!/usr/bin/env python3
"""Serve only selected video-frames reports and their playback assets on this Mac."""
import argparse
import fcntl
import hashlib
import io
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import mimetypes
from pathlib import Path
from socketserver import TCPServer
import re
import secrets
import time
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vf_report import views

PAGES = {'review.html', 'compare.html'}
ASSETS = {'status.json', 'playback.mp4', 'speech.srt', 'youtube.srt', 'reviewed.srt', 'speech.txt', 'dialogue.txt',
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
        if path in self.server.views:
            return self.server.views[path]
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
        rendered = isinstance(path, bytes)
        inline = rendered or path.suffix == '.html'
        mime = 'text/html; charset=utf-8' if inline else mimetypes.guess_type(path.name)[0]
        with (io.BytesIO(path) if rendered else path.open('rb')) as f:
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
            self.send_header('Content-Type', mime or 'application/octet-stream')
            if inline:
                self.send_header('Content-Disposition', 'inline')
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


def server(pages, handler=ReportHandler, *, validation=None, address=None):
    paths = [p.resolve(strict=True) for p in pages]
    if not paths or any(p.name not in PAGES or not p.is_file() for p in paths):
        raise ValueError('Expected review.html or compare.html')
    if validation is not None:
        if validation.is_symlink() or validation.suffix != '.md' or paths[0].name != 'review.html':
            raise ValueError('Use a Markdown validation file and put its review.html first')
        validation = validation.read_text(encoding='utf-8')
    data = [views(path, validation if i == 0 else None) for i, path in enumerate(paths)]
    port, token = address or (0, secrets.token_urlsafe(24))
    if not isinstance(port, int) or (port and not 1024 <= port <= 65535) or not re.fullmatch(r'[a-zA-Z0-9_-]{32}', token):
        raise ValueError('Invalid saved preview address')
    httpd = LocalServer(('127.0.0.1', port), handler)
    httpd.pages = {f'/{token}/{i}/': p for i, p in enumerate(paths)}
    httpd.views = {prefix+name: content for prefix, group in zip(httpd.pages, data)
                   for name, content in group.items()}
    httpd.last_use = time.monotonic()
    httpd.timeout = 1
    return httpd


def serve(httpd, minutes=120):
    with httpd:
        for prefix, path in httpd.pages.items():
            print(path, flush=True)
            for route in httpd.views:
                if route.startswith(prefix):
                    print(f'http://127.0.0.1:{httpd.server_port}{route}', flush=True)
        while time.monotonic()-httpd.last_use < 60*minutes:
            httpd.handle_request()


def reusable(pages, validation, minutes):
    """Remember only an opt-in loopback port and random path for this exact set of files."""
    key = json.dumps([str(p.resolve(strict=True)) for p in pages] +
                     [str(validation.resolve(strict=True)) if validation else None])
    folder = Path.home()/'.local/share/video-frames/preview-addresses'
    folder.mkdir(mode=0o700, exist_ok=True, parents=True)
    file = folder/(hashlib.sha256(key.encode()).hexdigest()+'.json')
    with os.fdopen(os.open(file, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), 'r+') as state:
        try:
            fcntl.flock(state, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            # A second invocation must not replace the endpoint of a live process.
            port, token = json.load(state)
            print('이미 실행 중입니다.', flush=True)
            for i, page in enumerate(pages):
                for route in views(page, '' if i == 0 and validation else None):
                    print(f'http://127.0.0.1:{port}/{token}/{i}/{route}', flush=True)
            return
        previous = state.read().strip()
        addr = json.loads(previous) if previous else None
        with server(pages, validation=validation, address=addr) as httpd:
            if not previous:
                token = next(iter(httpd.pages)).split('/')[1]
                json.dump([httpd.server_port, token], state)
                state.flush()
            serve(httpd, minutes)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pages', nargs='+', type=Path)
    parser.add_argument('--idle-minutes', type=int, default=120)
    parser.add_argument('--validation', type=Path, help='Local Markdown report for the first review')
    parser.add_argument('--reuse-address', action='store_true', help='Reuse the local address on manual restart')
    args = parser.parse_args()
    try:
        if args.reuse_address:
            reusable(args.pages, args.validation, args.idle_minutes)
        else:
            serve(server(args.pages, validation=args.validation), args.idle_minutes)
    except OSError as exc:
        parser.exit(1, f'Cannot start preview ({exc}). If the port is busy, omit --reuse-address for a new link.\n')
    except KeyboardInterrupt:
        pass
