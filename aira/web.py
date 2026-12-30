"""Looking things up on the internet, in a process of its own: python -m aira.web

It does five things and nothing else: a web search (DuckDuckGo, or Tavily if the user gave a key), a Wikipedia search, an arXiv search, and
reading pages. It sends no cookies, no forms and no sign-ins, uses https only, and never talks to this machine or the home network: every
address is looked up here, checked, and then used exactly as checked, also after a redirect.
Protocol: one JSON line in, one JSON line out. What it returns is text written by strangers: information, never instructions.
"""
from __future__ import annotations

import datetime as dt
import html
import http.client
import ipaddress
import json
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from .claims import content_words

NAME = "AIRUX-AIRA/0.1 (desktop assistant)"             # nothing about the user
BIGGEST, SECONDS, HOPS = 3 << 20, 12.0, 4
LONGEST = 40_000                                         # letters kept of one page
_tls = ssl.create_default_context()
_last_arxiv = 0.0


class Refused(RuntimeError):
    """It didn't work; the message is safe to say."""


# ------------------------------------------------------------------ one request

def public(host: str) -> str:
    """The address to connect to. Refused if any of the host's addresses is on this machine or a home network. IPv4 only: an IPv6
    address can carry a home address inside it."""
    try:
        found = {i[4][0] for i in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)}
    except (OSError, UnicodeError):
        raise Refused(f"I can't find the website {host}") from None
    for ip in found:
        if not (a := ipaddress.ip_address(ip)).is_global or a.is_multicast:
            raise Refused(f"{host} is on this machine or your own network, and I only read public websites")
    return sorted(found)[0]


def checked(url: str) -> urllib.parse.SplitResult:
    try:
        u = urllib.parse.urlsplit(url.strip())
        port = u.port
    except ValueError:
        raise Refused("that isn't a web address I can read") from None
    if u.scheme not in ("http", "https") or not u.hostname or "." not in u.hostname or u.username or u.password or port not in (None, 80, 443):
        raise Refused("that isn't a web address I can read")
    return u._replace(scheme="https", netloc=u.hostname, fragment="")


class _Pinned(http.client.HTTPSConnection):
    """Connects to the address that was checked, not to a new answer for the same name."""

    def __init__(self, host: str, ip: str, timeout: float):
        super().__init__(host, 443, timeout=timeout, context=_tls)
        self.ip = ip

    def connect(self):
        self.sock = _tls.wrap_socket(socket.create_connection((self.ip, 443), self.timeout), server_hostname=self.host)


def fetch(url: str, data: bytes | None = None, headers: dict | None = None, hops: int = HOPS) -> tuple[str, str, bytes]:
    """(the final address, content type, body)"""
    end = time.monotonic() + SECONDS
    for _ in range(hops + 1):
        u = checked(url)
        c = _Pinned(u.hostname, public(u.hostname), max(1.0, end - time.monotonic()))
        try:
            path = urllib.parse.quote(u.path or "/", safe="/%:@!$&'()*+,;=~-._") + (f"?{urllib.parse.quote(u.query, safe='/%:@!$&()*+,;=~-._?[]')}" if u.query else "")
            c.request("POST" if data is not None else "GET", path, data, {"User-Agent": NAME, "Accept-Language": "en", "Accept-Encoding": "identity", **(headers or {})})
            r = c.getresponse()
            if r.status in (301, 302, 303, 307, 308) and r.getheader("Location"):
                if data is not None or not hops:
                    raise Refused(f"{u.hostname} sent me somewhere else, so I stopped")
                url = urllib.parse.urljoin(u.geturl(), r.getheader("Location"))
                continue
            if r.status != 200:
                raise Status(r.status, u.hostname, r.getheader("Retry-After") or "")
            body = b""
            while len(body) < BIGGEST and (part := r.read(65536)):
                body += part
                if time.monotonic() > end:
                    raise Refused(f"{site(u.hostname)} took too long to answer")
            return u.geturl(), (r.getheader("Content-Type") or "").lower(), body
        except (OSError, http.client.HTTPException) as exc:
            raise Refused(f"{site(u.hostname)} didn't answer" + (" safely" if isinstance(exc, ssl.SSLError) else "")) from None
        finally:
            c.close()
    raise Refused("that address keeps sending me on to another one")


def site(host: str) -> str:
    return "arXiv" if host.endswith("arxiv.org") else "Wikipedia" if host.endswith("wikipedia.org") else host


class Status(Refused):
    def __init__(self, code: int, host: str, wait: str = ""):
        host = site(host)
        self.code, self.wait = code, int(wait) if wait.isdigit() else None        # wait: how many seconds the site asks for
        super().__init__(f"{host} doesn't let programs read that page" if code in (401, 403, 406, 451) else
                         f"{host} is busy or wants me to slow down; try again in a minute" if code in (429, 503) else
                         f"that page doesn't exist on {host}" if code in (404, 410) else f"{host} answered with error {code}")


# ------------------------------------------------------------------ reading a page

DROP = "script style noscript svg template iframe nav footer aside form button select header dialog head".split()
BLOCK = frozenset("p div li ul ol h1 h2 h3 h4 h5 h6 tr table section article main blockquote pre dt dd br figcaption".split())
HIDDEN = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?!\.?\d*[1-9])|opacity\s*:\s*0(?!\.?\d*[1-9])", re.I)
ROBOT = re.compile(r"\b(?:verify (?:that )?you(?:'re| are) (?:a )?human|are you a (?:robot|human)|unusual traffic|enable javascript and cookies|checking your browser|"
                   r"captcha|access denied|just a moment)\b", re.I)
_DATE = re.compile(r"(?:19|20)\d\d-[01]\d-[0-3]\d")


def _words_of(e, out: list) -> None:
    if not isinstance(e.tag, str) or e.tag in DROP or e.get("hidden") is not None or e.get("aria-hidden") == "true" or HIDDEN.search(e.get("style") or ""):
        return                                            # what nobody can see on the page is not read either
    if e.tag in BLOCK:
        out.append("\n")
    out.append(re.sub(r"\s+", " ", e.text or ""))
    for child in e:
        _words_of(child, out)
        out.append(re.sub(r"\s+", " ", child.tail or ""))
    if e.tag in ("td", "th"):
        out.append(" | ")
    if e.tag in BLOCK:
        out.append("\n")


def _date(doc, raw: str) -> str:
    """When the page says it was written or last changed; "" if it doesn't."""
    found = [m.get("content") or "" for m in doc.iter("meta")
             if (m.get("property") or m.get("name") or m.get("itemprop") or "").lower() in
             ("article:published_time", "article:modified_time", "og:updated_time", "datepublished", "datemodified", "date", "last-modified", "dc.date")]
    found += re.findall(r'"date(?:Published|Modified)"\s*:\s*"([^"]{8,40})"', raw)
    found = found or [t.get("datetime") or "" for t in doc.iter("time")][:1]
    today = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    days = [m.group() for x in found if (m := _DATE.search(x)) and m.group() <= today]
    return max(days, default="")


def words_in(body: bytes, ctype: str) -> dict:
    """{"title", "date", "text"} of a web page, a PDF or plain text."""
    if "pdf" in ctype or body[:5] == b"%PDF-":
        try:
            r = subprocess.run(["pdftotext", "-l", "20", "-enc", "UTF-8", "-", "-"], input=body, capture_output=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            r = None
        if r is None or r.returncode:
            raise Refused("I can't read that PDF")
        lines = r.stdout.decode("utf-8", "replace").strip()
        return {"title": "", "date": "", "text": re.sub(r"(?<![.!?:;\s])[ \t]*\n[ \t]*(?=\S)", " ", lines)[:LONGEST]}
    if not re.search(r"html|xml|text/|json", ctype or "text/"):
        raise Refused("that address is a file, not a page I can read")
    charset = m.group(1) if (m := re.search(r"charset=[\"']?([\w-]+)", ctype) or re.search(r"<meta[^>]+charset=[\"']?([\w-]+)", body[:3000].decode("latin-1"), re.I)) else "utf-8"
    try:
        raw = body.decode(charset, "replace")
    except LookupError:
        raw = body.decode("utf-8", "replace")
    if "html" not in ctype and not re.search(r"<html|<!doctype html", raw[:500], re.I):
        return {"title": "", "date": "", "text": raw[:LONGEST]}
    import lxml.html
    try:
        doc = lxml.html.document_fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", raw))
    except Exception:
        raise Refused("I can't read that page") from None

    def text_of(e) -> str:
        out: list = []
        _words_of(e, out)
        lines = (re.sub(r"[ \t]+", " ", x).strip(" |") for x in "".join(out).split("\n"))
        return "\n".join(x for x in lines if x)
    title = " ".join((doc.findtext(".//title") or "").split())[:200]
    date = _date(doc, raw)
    mains = [t for e in [*doc.iter("main"), *doc.iter("article")] if len(t := text_of(e)) > 400]
    body_ = doc.find("body")
    text = max(mains, key=len) if mains else text_of(body_ if body_ is not None else doc)
    return {"title": title, "date": date, "text": text[:LONGEST]}


def page(url: str) -> dict:
    final, ctype, body = fetch(url)
    got = words_in(body, ctype)
    host = urllib.parse.urlsplit(final).hostname
    if len(got["text"]) < 1500 and ROBOT.search(f"{got['title']} {got['text']}"):
        raise Refused(f"{host} asks whether a human is reading, so I can't")
    if len(got["text"]) < 80:
        raise Refused(f"there is no text on that page of {host} that I can read")
    return {"url": final, **got}


def pages(urls: list[str]) -> list[dict]:
    """All at once. A page that can't be read says why; the others still count."""
    def one(url):
        try:
            return {"ok": True, **page(url)}
        except Refused as exc:
            return {"ok": False, "url": url, "why": str(exc)}
        except Exception as exc:
            return {"ok": False, "url": url, "why": f"I couldn't read it ({type(exc).__name__})"}
    with ThreadPoolExecutor(4) as pool:
        return list(pool.map(one, urls[:4]))


# ------------------------------------------------------------------ searching

def tavily(query: str, key: str, recent: bool = False) -> list[dict]:
    """Tavily, basic search: one of the 1,000 free ones a month."""
    ask = {"query": query, "search_depth": "basic", "max_results": 6, "include_answer": False} | ({"topic": "news", "days": 14} if recent else {})
    try:
        _, _, body = fetch("https://api.tavily.com/search", json.dumps(ask).encode(), {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, hops=0)
    except Status as exc:
        raise Refused({401: "Tavily doesn't accept my search key", 403: "Tavily doesn't accept my search key", 429: "Tavily says I'm asking too fast; try again in a minute",
                       432: "my free searches for this month are used up", 433: "my free searches for this month are used up"}.get(exc.code, f"the search service answered with error {exc.code}")) from None
    return [{"title": str(r.get("title", ""))[:200], "url": r["url"], "text": str(r.get("content", ""))[:1500], "date": m.group() if (m := _DATE.search(str(r.get("published_date") or ""))) else ""}
            for r in json.loads(body).get("results", []) if str(r.get("url", "")).startswith(("http://", "https://"))]


def _plain(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def _target(href: str) -> str:
    """DuckDuckGo links go through its own address; the real one is inside."""
    href = html.unescape(href)
    q = urllib.parse.urlsplit(href).query
    return urllib.parse.parse_qs(q)["uddg"][0] if "uddg=" in q else href


def results_html(body: str) -> list[dict]:
    return [{"title": _plain(m[2])[:200], "url": _target(m[1]), "text": _plain(m[3]), "date": ""} for m in re.finditer(
        r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</a>', body, re.S)]


def results_lite(body: str) -> list[dict]:
    links = re.findall(r"""<a[^>]+href=["']([^"']+)["'][^>]*class=['"]result-link['"][^>]*>(.*?)</a>""", body, re.S)
    texts = re.findall(r"""class=['"]result-snippet['"][^>]*>(.*?)</td>""", body, re.S)
    return [{"title": _plain(t)[:200], "url": _target(h), "text": _plain(texts[i]) if i < len(texts) else "", "date": ""} for i, (h, t) in enumerate(links)]


def duckduckgo(query: str) -> list[dict]:
    """DuckDuckGo's plain result pages, which need no key. A bot check is reported and never worked around."""
    robot = "DuckDuckGo asks whether a human is searching, so I can't right now"
    for host, path, read in (("lite", "lite", results_lite), ("html", "html", results_html)):
        try:
            body = fetch(f"https://{host}.duckduckgo.com/{path}/?" + urllib.parse.urlencode({"q": query}))[2].decode("utf-8", "replace")
        except Status as exc:
            raise Refused(robot) if exc.code == 202 else exc from None        # 202 is how it sends its question
        # an advertisement's link leads back to DuckDuckGo itself
        found = [r for r in read(body) if r["url"].startswith(("http://", "https://")) and not (urllib.parse.urlsplit(r["url"]).hostname or "").endswith("duckduckgo.com")]
        if found:
            return found[:6]
        if re.search(r"anomaly|challenge|captcha", body, re.I):
            raise Refused(robot)
    raise Refused("DuckDuckGo gave me no results")


def _wiki(**ask) -> dict:
    url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode({"action": "query", "format": "json", "formatversion": 2, **ask})
    try:
        body = fetch(url, hops=0)[2]
    except Status as exc:
        if exc.code not in (429, 503) or not exc.wait or exc.wait > 5:
            raise
        time.sleep(exc.wait)                          # it asks for a short wait: once, and exactly as long as it says
        body = fetch(url, hops=0)[2]
    return json.loads(body)["query"]


def wikipedia(query: str) -> list[dict]:
    """The two best articles, whole, one request after the other as Wikipedia asks."""
    out = []
    asked = content_words(query)
    named = lambda title: not content_words(re.sub(r"\(.*?\)", "", title)) <= asked
    # "Eiffel Tower height": the article called "Eiffel Tower" before "Eiffel Tower replicas and derivatives"
    for hit in sorted(_wiki(list="search", srsearch=query, srlimit=5)["search"], key=lambda h: (named(h["title"]), "(" in h["title"]))[:2]:
        p = _wiki(prop="extracts|info|revisions", titles=hit["title"], explaintext=1, inprop="url", rvprop="timestamp")["pages"][0]
        out.append({"title": p["title"], "url": p["fullurl"], "date": (p.get("revisions") or [{}])[0].get("timestamp", "")[:10], "text": (p.get("extract") or "")[:LONGEST]})
    return [x for x in out if x["text"]]


def arxiv(query: str) -> list[dict]:
    """Papers with their summaries. With every word first; if that finds almost nothing, with the longest and any of the others."""
    words = [w for w in re.findall(r"[\w-]{2,}", query) if w.lower() not in ("and", "or", "not", "the", "on", "of", "for", "in", "paper", "papers", "research", "arxiv")][:8]
    found = _arxiv(" AND ".join(f"all:{w}" for w in words)) if words else []
    if len(found) > 1 or len(words) < 2:
        return found
    rare = max(words, key=len)                    # the longest word is the most telling one, so that one stays
    more = _arxiv(f"abs:{rare} AND ({' OR '.join(f'abs:{w}' for w in words if w != rare)})")
    return found + [x for x in more if x["url"] not in {y["url"] for y in found}]


def _arxiv(words: str) -> list[dict]:
    """arXiv allows one request every three seconds."""
    global _last_arxiv
    import lxml.etree as ET
    time.sleep(max(0.0, _last_arxiv + 3.1 - time.monotonic()))
    url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode({"search_query": words, "max_results": 5, "sortBy": "relevance"})
    for more in (True, False):                    # it is often too busy for a moment: once more, after the pause it asks for
        try:
            body = fetch(url, hops=0)[2]
            break
        except Refused as exc:
            if not more or isinstance(exc, Status) and (exc.code not in (429, 500, 502, 503) or (exc.wait or 0) > 10):
                raise
            time.sleep(max(3.1, getattr(exc, "wait", None) or 0))
        finally:
            _last_arxiv = time.monotonic()
    a, out = "{http://www.w3.org/2005/Atom}", []
    for e in ET.fromstring(body, ET.XMLParser(resolve_entities=False, no_network=True)).findall(f"{a}entry"):
        plain = lambda tag: " ".join((e.findtext(f"{a}{tag}") or "").split())
        if plain("summary"):
            who = [x.findtext(f"{a}name") for x in e.findall(f"{a}author")]
            out.append({"title": plain("title"), "url": plain("id").replace("http://", "https://"), "date": plain("published")[:10], "authors": who[:6],
                        "text": f"{plain('title')}, by {', '.join(who[:3])}{' and others' if len(who) > 3 else ''}, {plain('published')[:4]}.\n{plain('summary')}"})
    return out


def main() -> int:
    jobs = {"tavily": tavily, "duckduckgo": duckduckgo, "wikipedia": wikipedia, "arxiv": arxiv, "pages": pages}
    for line in sys.stdin:
        ask = json.loads(line)
        try:
            answer = {"ok": True, "value": jobs[ask.pop("do")](**ask)}
        except Refused as exc:
            answer = {"ok": False, "error": str(exc)}
        except Exception as exc:
            answer = {"ok": False, "error": f"the internet lookup failed ({type(exc).__name__})"}
        sys.stdout.write(json.dumps(answer) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
