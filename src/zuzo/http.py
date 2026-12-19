"""Small HTTP layer built on the Python standard library.

Used by providers, search engines, local model manager and bots so that Zuzo
runs on any server with Python 3.10+ and zero third-party packages.
"""
from __future__ import annotations

import ipaddress
import json
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Iterator, Optional

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36 Zuzo/1.0"
)
MAX_BODY = 4 * 1024 * 1024


class HTTPError(Exception):
    def __init__(self, status: int, body: str, url: str = "", headers: Optional[dict] = None):
        self.status = status
        self.body = body or ""
        self.url = url
        self.headers = headers or {}
        snippet = self.body.strip().replace("\n", " ")[:300]
        super().__init__(f"HTTP {status} for {url}: {snippet}")

    def json(self) -> Any:
        try:
            return json.loads(self.body)
        except Exception:
            return None


class NetworkError(Exception):
    pass


@dataclass
class Response:
    status: int
    headers: dict = field(default_factory=dict)
    body: bytes = b""
    url: str = ""

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text)


def _clean_headers(headers: Optional[dict]) -> dict:
    out = {"User-Agent": USER_AGENT, "Accept": "*/*", "Accept-Encoding": "identity"}
    for k, v in (headers or {}).items():
        if v is None:
            continue
        out[str(k)] = str(v)
    return out


def _read_limited(resp, max_bytes: int) -> bytes:
    data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        data = data[:max_bytes]
    return data


def request(
    method: str,
    url: str,
    *,
    headers: Optional[dict] = None,
    json_body: Any = None,
    form: Optional[dict] = None,
    timeout: float = 25,
    max_bytes: int = MAX_BODY,
    raw: bool = False,
) -> Response:
    """Do an HTTP request and return a Response. Raises HTTPError/NetworkError."""
    hdrs = _clean_headers(headers)
    data = None
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    elif form is not None:
        data = urllib.parse.urlencode(form).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = _read_limited(resp, max_bytes)
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            resp_headers["x-final-url"] = resp.geturl()
            return Response(int(resp.status), resp_headers, body, resp.geturl())
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(max_bytes)
        except Exception:
            body = b""
        resp_headers = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        raise HTTPError(exc.code, body.decode("utf-8", errors="replace"), url, resp_headers) from None
    except urllib.error.URLError as exc:
        raise NetworkError(f"Cannot reach {url}: {exc.reason}") from None
    except socket.timeout:
        raise NetworkError(f"Timeout while contacting {url}") from None
    except ssl.SSLError as exc:
        raise NetworkError(f"TLS error for {url}: {exc}") from None
    except OSError as exc:
        raise NetworkError(f"Network error for {url}: {exc}") from None


def request_json(method: str, url: str, **kwargs) -> Any:
    resp = request(method, url, **kwargs)
    try:
        return resp.json()
    except Exception as exc:
        raise HTTPError(resp.status, resp.text, url, resp.headers) from exc


def get_json(url: str, **kwargs) -> Any:
    return request_json("GET", url, **kwargs)


def post_json(url: str, body: Any, **kwargs) -> Any:
    kwargs.setdefault("json_body", body)
    return request_json("POST", url, **kwargs)


def open_stream(
    method: str,
    url: str,
    *,
    headers: Optional[dict] = None,
    json_body: Any = None,
    timeout: float = 120,
):
    """Open a streaming HTTP response (for SSE). Caller must close it."""
    hdrs = _clean_headers(headers)
    data = None
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method.upper())
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(MAX_BODY).decode("utf-8", errors="replace")
        except Exception:
            body = ""
        resp_headers = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        raise HTTPError(exc.code, body, url, resp_headers) from None
    except urllib.error.URLError as exc:
        raise NetworkError(f"Cannot reach {url}: {exc.reason}") from None
    except socket.timeout:
        raise NetworkError(f"Timeout while contacting {url}") from None


def stream_lines(resp) -> Iterator[str]:
    """Yield decoded text lines from a response object."""
    try:
        for raw_line in resp:
            if isinstance(raw_line, bytes):
                yield raw_line.decode("utf-8", errors="replace")
            else:
                yield raw_line
    finally:
        try:
            resp.close()
        except Exception:
            pass


def is_public_url(url: str) -> tuple[bool, str]:
    """SSRF guard: http/https only and every resolved IP must be public."""
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return False, "آدرس نامعتبر است"
    if parsed.scheme not in ("http", "https"):
        return False, "فقط آدرس‌های http و https مجاز هستند"
    host = parsed.hostname
    if not host:
        return False, "آدرس میزبان ندارد"
    if host.lower() in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        return False, "آدرس‌های محلی مجاز نیستند"
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror:
        return False, f"میزبان پیدا نشد: {host}"
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            return False, "آدرس به شبکه خصوصی یا محلی اشاره می‌کند"
    return True, ""


def html_escape(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
