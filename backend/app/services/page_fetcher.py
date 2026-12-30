"""
Fetch a public web page or PDF as text, without letting a caller reach
private networks (SSRF).

Every host, including each redirect target, is resolved first and must have
only public addresses. The connection then goes to that checked address, so
the name cannot be re-pointed in between.
"""
import asyncio
import io
import ipaddress
import re
import socket
from html.parser import HTMLParser
from typing import Tuple
from urllib.parse import urljoin, urlsplit

import httpx
import structlog

logger = structlog.get_logger()

MAX_BYTES = 6 * 1024 * 1024
MAX_REDIRECTS = 4
MAX_PDF_PAGES = 200
TIMEOUT = 15.0
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; TruthLayer/2.0; quote checker)",
    "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain;q=0.9",
    "Accept-Language": "en,*;q=0.5",
    "Accept-Encoding": "gzip, deflate",
}


class FetchError(RuntimeError):
    """Page could not be read. The message is safe to show."""


async def _public_address(host: str, port: int) -> str:
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise FetchError("That web address could not be found.") from None
    addresses = [info[4][0].split("%")[0] for info in infos]
    for address in addresses:
        ip = ipaddress.ip_address(address)
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if not ip.is_global or ip.is_multicast:
            raise FetchError("Only public web addresses can be checked.")
    if not addresses:
        raise FetchError("That web address could not be found.")
    return next((a for a in addresses if ":" not in a), addresses[0])


async def _get(client: httpx.AsyncClient, url: str) -> Tuple[httpx.Response, bytes]:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
        raise FetchError("Enter a normal http or https web address.")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        raise FetchError("Enter a normal http or https web address.") from None
    if port not in (80, 443):
        raise FetchError("Only standard web ports can be checked.")
    host = parts.hostname
    address = await _public_address(host, port)
    target = httpx.URL(url).copy_with(host=address)
    request = client.build_request(
        "GET", target, headers={**HEADERS, "Host": host}, extensions={"sni_hostname": host}
    )
    response = await client.send(request, stream=True)
    try:
        body = bytearray()
        if not response.is_redirect:
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise FetchError("That page is too large to check (over 6 MB).")
        return response, bytes(body)
    finally:
        await response.aclose()


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg", "head"}
    BLOCK = {"p", "div", "br", "li", "ul", "ol", "tr", "td", "th", "table", "section", "article",
             "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "header", "footer", "nav", "pre", "dd", "dt"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.title, self._skip, self._in_title = [], "", 0, False

    def handle_starttag(self, tag, attrs):
        if tag == "title" and not self.title:
            self._in_title = True
        # <body> also closes a <head> the page forgot to close.
        if tag == "body":
            self._skip = 0
        elif tag in self.SKIP:
            self._skip += 1
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.out.append(data)


def html_to_text(html: str) -> Tuple[str, str]:
    parser = _Text()
    parser.feed(html)
    parser.close()
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(parser.out))
    # Wikipedia-style footnote marks would otherwise split a quotation.
    text = re.sub(r"\[(?:\d+|note \d+|citation needed)\]", "", text)
    return parser.title.strip(), re.sub(r"\s*\n\s*", "\n", text).strip()


def pdf_to_text(data: bytes) -> str:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    pages = [p.extract_text() or "" for p in reader.pages[:MAX_PDF_PAGES]]
    # Rejoin words hyphenated across line ends.
    return re.sub(r"(\w)-\n(\w)", r"\1\2", "\n".join(pages))


async def fetch_text(url: str) -> Tuple[str, str, str]:
    """Return (final url, title, text) for a public page or PDF."""
    url = url.strip()
    try:
        async with asyncio.timeout(TIMEOUT * 1.6):
            async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, trust_env=False) as client:
                for _ in range(MAX_REDIRECTS + 1):
                    response, body = await _get(client, url)
                    if response.is_redirect:
                        url = urljoin(url, response.headers.get("location", ""))
                        continue
                    break
                else:
                    raise FetchError("That page redirects too many times.")
    except TimeoutError:
        raise FetchError("That page took too long to load.") from None
    except httpx.TimeoutException:
        raise FetchError("That page took too long to load.") from None
    except (httpx.HTTPError, httpx.InvalidURL):
        raise FetchError("That page could not be loaded.") from None

    if response.status_code in (401, 403, 429):
        raise FetchError("That site blocks automated reading. Paste the source text instead.")
    if response.status_code >= 400:
        raise FetchError(f"That page returned an error ({response.status_code}).")

    kind = response.headers.get("content-type", "").lower()
    if "pdf" in kind or body[:5] == b"%PDF-":
        try:
            text = await asyncio.to_thread(pdf_to_text, body)
        except Exception:
            raise FetchError("That PDF could not be read.") from None
        return url, "", text
    if kind and not any(k in kind for k in ("html", "text/", "xml", "json")):
        raise FetchError("That link is not a readable page or PDF.")
    charset = response.charset_encoding or "utf-8"
    try:
        decoded = body.decode(charset, errors="replace")
    except LookupError:
        decoded = body.decode("utf-8", errors="replace")
    if "html" in kind or "<html" in decoded[:2000].lower():
        title, text = html_to_text(decoded)
        return url, title, text
    return url, "", decoded
