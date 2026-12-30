"""Reads a Bank of Japan web page or PDF as plain text, and checks quotes against it.

The grader (Claude) and the checking workflow both use this file, so a quote copied
from this module's output can be found again by this module.

    python -m boj.documents https://www.boj.or.jp/en/...      # print the text

Only https://www.boj.or.jp is ever fetched. BoJ text may be reused with credit
("Source: Bank of Japan"); we keep short quotes and links, never whole documents.
"""
import io
import sys
import unicodedata
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import requests

HOST = "www.boj.or.jp"
MAX_BYTES = 20_000_000
MAX_REDIRECTS = 3
SKIP_TAGS = {"script", "style", "noscript"}


class DocumentError(ValueError):
    pass


def check_url(url: str) -> str:
    try:
        u = urlsplit(url or "")
        ok = u.scheme == "https" and u.netloc == HOST
    except ValueError:
        ok = False
    if not ok:
        raise DocumentError(f"only https://{HOST} links can be graded, got {url!r}")
    return url


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in SKIP_TAGS

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.parts.append(data.strip())


def html_to_text(html: str) -> str:
    p = _Text()
    p.feed(html)
    return "\n".join(p.parts)


def pdf_to_text(data: bytes) -> str:
    from pypdf import PdfReader
    try:
        return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
    except Exception as e:
        raise DocumentError(f"could not read the PDF: {e}") from e


def _download(url: str) -> tuple[bytes, str, str]:
    for _ in range(MAX_REDIRECTS + 1):
        check_url(url)                                # again after every redirect
        with requests.get(url, timeout=60, allow_redirects=False, stream=True,
                          headers={"User-Agent": "Mozilla/5.0 (compatible; research script)"}) as r:
            if r.is_redirect:
                url = urljoin(url, r.headers["Location"])
                continue
            if r.status_code != 200:
                raise DocumentError(f"BoJ site returned {r.status_code} for {url}")
            data = b""
            for chunk in r.iter_content(65536):
                data += chunk
                if len(data) > MAX_BYTES:
                    raise DocumentError(f"document too large: {url}")
            return data, r.headers.get("Content-Type", ""), r.encoding or ""
    raise DocumentError("too many redirects")


def fetch_text(url: str) -> str:
    try:
        data, kind, encoding = _download(url)
    except requests.RequestException as e:
        raise DocumentError(f"could not fetch {url}: {type(e).__name__}") from e
    if data[:5] == b"%PDF-":
        text = pdf_to_text(data)
    else:
        declared = encoding if "charset" in kind.lower() else "utf-8"
        text = html_to_text(data.decode(declared, errors="replace"))
    if len(text) < 200:
        raise DocumentError(f"found almost no text in {url}")
    return text


def normalise(text: str) -> str:
    """Letters and digits only, lower case. Line breaks, curly quotes and hyphenation
    differ between a PDF and a copied quote; the words must not."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower() if c.isalnum())


def contains_quote(text: str, quote: str) -> bool:
    q = normalise(quote)
    return bool(q) and q in normalise(text)


if __name__ == "__main__":
    try:
        print(fetch_text(sys.argv[1]))
    except DocumentError as e:
        sys.exit(str(e))
