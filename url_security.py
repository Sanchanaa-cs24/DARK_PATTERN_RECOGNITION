"""Public HTTP(S) URL validation and DNS-pinned browser egress proxy."""
import contextlib
import ipaddress
import re
import queue
import select
import socket
import socketserver
import threading
import time
from urllib.parse import quote, urlsplit, urlunsplit

_dns_slots = threading.BoundedSemaphore(8)


class UnsafeURL(ValueError):
    pass


class BrowserUnavailable(RuntimeError):
    pass


def public_ip(value):
    ip = ipaddress.ip_address(value.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped or ip.sixtofour or ip.teredo:
            return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def parse_url(value):
    if not isinstance(value, str) or not value or len(value) > 2048:
        raise UnsafeURL("Enter a valid HTTP or HTTPS URL.")
    value = value.strip()
    # Accept a hostname typed without a scheme, while keeping explicit schemes
    # subject to the same strict HTTP(S)-only checks below.
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", value):
        if value.startswith("//"):
            raise UnsafeURL("Enter a public website address.")
        value = "https://" + value
    if re.search(r"[\s\x00-\x1f\x7f\\]", value):
        raise UnsafeURL("URLs cannot contain whitespace or backslashes.")
    try:
        p = urlsplit(value)
        if p.scheme.lower() not in {"http", "https"} or not p.hostname or p.username is not None or p.password is not None:
            raise UnsafeURL("Only HTTP and HTTPS URLs without credentials are allowed.")
        host = p.hostname.rstrip(".").encode("idna").decode("ascii").lower()
        port = p.port if p.port is not None else (443 if p.scheme.lower() == "https" else 80)
        if port != (443 if p.scheme.lower() == "https" else 80):
            raise UnsafeURL("Only standard HTTP and HTTPS ports are allowed.")
        if "%" in host or host.endswith((".localhost", ".local", ".internal", ".lan", ".home")) or host == "localhost":
            raise UnsafeURL("Local and internal destinations are blocked.")
        try:
            ipaddress.ip_address(host)
        except ValueError:
            if re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+)){0,3}", host):
                raise UnsafeURL("Nonstandard numeric addresses are blocked.")
            if "." not in host or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in host.split(".")):
                raise UnsafeURL("Invalid public hostname.")
        else:
            if not public_ip(host):
                raise UnsafeURL("Private and special-use addresses are blocked.")
        authority = "[" + host + "]" if ":" in host else host
        path = quote(p.path or "/", safe="/%:@!$&'()*+,;=-._~")
        query = quote(p.query, safe="%/?@:!$&'()*+,;=-._~")
        return urlunsplit((p.scheme.lower(), authority, path, query, ""))
    except (UnicodeError, ValueError) as exc:
        if isinstance(exc, UnsafeURL):
            raise
        raise UnsafeURL("Invalid URL structure.") from exc


def resolve_public(host, port, resolver=None):
    try:
        if resolver is not None:
            addresses = resolver(host, port, type=socket.SOCK_STREAM)
        else:
            if not _dns_slots.acquire(blocking=False):
                raise UnsafeURL("DNS resolver is busy.")
            result = queue.Queue(maxsize=1)
            def lookup():
                try:
                    result.put(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
                except OSError as exc:
                    result.put(exc)
                finally:
                    _dns_slots.release()
            threading.Thread(target=lookup, daemon=True).start()
            try:
                addresses = result.get(timeout=4)
            except queue.Empty as exc:
                raise UnsafeURL("DNS resolution timed out.") from exc
            if isinstance(addresses, OSError):
                raise addresses
    except OSError as exc:
        raise UnsafeURL("The destination could not be resolved.") from exc
    if not addresses or any(not public_ip(item[4][0]) for item in addresses):
        raise UnsafeURL("The destination resolves to a blocked address.")
    return addresses


def validate_public(value):
    url = parse_url(value)
    p = urlsplit(url)
    resolve_public(p.hostname, p.port or (443 if p.scheme == "https" else 80))
    return url


def destination_preview(value):
    flags = []
    try:
        url = parse_url(value)
        p = urlsplit(url)
        if p.scheme == "http":
            flags.append("Unencrypted HTTP")
        if "xn--" in p.hostname:
            flags.append("Internationalized hostname")
        try:
            ipaddress.ip_address(p.hostname)
            flags.append("Numeric IP address")
        except ValueError:
            pass
        if p.hostname.count(".") > 3:
            flags.append("Many hostname labels")
        if len(url) > 180:
            flags.append("Unusually long URL")
        return {"url": url, "valid": True, "flags": flags,
                "note": "Structure checked only. Destination safety is unverified."}
    except UnsafeURL as exc:
        return {"url": value[:2048], "valid": False, "flags": [str(exc)],
                "note": "This destination cannot be scanned."}


class _ProxyHandler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(12)
        upstream = None
        try:
            line = self.rfile.readline(8193)
            if len(line) > 8192:
                return
            method, target, version = line.decode("ascii").strip().split(" ", 2)
            headers = []
            for _ in range(100):
                raw = self.rfile.readline(8193)
                if len(raw) > 8192:
                    return
                if raw in (b"\r\n", b"\n", b""):
                    break
                headers.append(raw)
            else:
                return
            if method == "CONNECT":
                p = urlsplit("https://" + target)
                if p.path or p.query or p.fragment:
                    raise UnsafeURL("Invalid tunnel.")
                url = parse_url("https://" + target)
                p = urlsplit(url)
                port = 443
            elif method in {"GET", "HEAD"}:
                url = parse_url(target)
                p = urlsplit(url)
                if p.scheme != "http":
                    raise UnsafeURL("Invalid proxy request.")
                port = 80
            else:
                raise UnsafeURL("Only read-only requests are allowed.")
            addresses = resolve_public(p.hostname, port)
            # Connect to the validated sockaddr directly. No second DNS lookup.
            for family, kind, proto, _, sockaddr in addresses:
                try:
                    upstream = socket.socket(family, kind, proto)
                    upstream.settimeout(8)
                    upstream.connect(sockaddr)
                    break
                except OSError:
                    if upstream:
                        upstream.close()
                    upstream = None
            if upstream is None:
                raise OSError("Connection failed")
            if method == "CONNECT":
                self.connection.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            else:
                path = urlunsplit(("", "", p.path or "/", p.query, ""))
                authority = "[" + p.hostname + "]" if ":" in p.hostname else p.hostname
                filtered = [h for h in headers if h.split(b":", 1)[0].lower() not in
                            {b"host", b"connection", b"proxy-connection", b"proxy-authorization", b"upgrade"}]
                upstream.sendall((method + " " + path + " HTTP/1.1\r\nHost: " + authority +
                                  "\r\nConnection: close\r\n").encode("ascii") + b"".join(filtered) + b"\r\n")
            self.connection.settimeout(10)
            upstream.settimeout(10)
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                ready, _, _ = select.select([self.connection, upstream], [], [], 10)
                if not ready:
                    break
                for src in ready:
                    data = src.recv(65536)
                    if not data:
                        return
                    (upstream if src is self.connection else self.connection).sendall(data)
        except (OSError, ValueError, UnicodeError):
            with contextlib.suppress(OSError):
                self.connection.sendall(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
        finally:
            if upstream:
                upstream.close()


class PublicProxy(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    block_on_close = False

    def __init__(self):
        self.slots = threading.BoundedSemaphore(32)
        super().__init__(("127.0.0.1", 0), _ProxyHandler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


@contextlib.contextmanager
def public_proxy():
    server = PublicProxy()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:" + str(server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()
