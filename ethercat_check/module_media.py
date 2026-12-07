"""Beckhoff product photos and the published connection diagram for one order.

Photos are named files on multimedia.beckhoff.com. The pinout is the figure and
terminal table on the matching information-system page. When that page has no
drawing, the product page's labeled picture is used instead. Nothing is drawn
when Beckhoff publishes neither.
"""

from __future__ import annotations

import http.cookiejar
import json
import re
import threading
import urllib.parse
import urllib.request
from html import escape, unescape
from html.parser import HTMLParser

_MEDIA = "https://multimedia.beckhoff.com/media/{name}__web_preview.png"
_SEARCH = "https://infosys.beckhoff.com/search/default.aspx?lg=en"
_SITEMAP = "https://www.beckhoff.com/en-us/sitemap.xml"
_ARROW = re.compile(r"^https://multimedia\.beckhoff\.com/media/arrows/[A-Za-z0-9_]+\.gif$")
_STYLE = {
    "left",
    "top",
    "width",
    "height",
    "z-index",
    "padding",
    "padding-left",
    "padding-right",
    "padding-top",
    "padding-bottom",
}
_ORDER = re.compile(r"^[A-Za-z]{1,4}\d{4}(?:-[0-9A-Za-z]{1,8})?$")
_HIT = re.compile(
    r'href="(https://infosys\.beckhoff\.com/content/[^"]+\.html)"'
    r"[\s\S]{0,900}?"
    r'search-list-item-headline">([\s\S]{0,400}?)</h[1-6]>',
    re.IGNORECASE,
)
_HEADER = {
    "name",
    "no.",
    "no",
    "description",
    "terminal point",
    "led",
    "colour",
    "color",
    "meaning",
    "pin",
    "signal",
    "function",
    "contact",
    "core",
    "connection",
    "socket",
    "abbreviation",
}
_UA = "Mozilla/5.0 (compatible; EtherCAT-check/1.0; local module reference)"

_cache: dict[str, dict[str, object]] = {}
_pages: dict[str, str] | None = None
_lock = threading.Lock()


def photo_urls(order: str) -> list[str]:
    """Candidate product photos, most likely name first.

    Beckhoff uses the order number, an EL/ES pair, a ``_pv`` product view,
    the unsuffixed type for variants, and ``-0000`` for a few couplers.
    """
    return [_MEDIA.format(name=name) for name in _photo_names(order)]


def _photo_names(order: str) -> list[str]:
    order = order.strip()
    match = re.fullmatch(r"([A-Za-z]{1,4})(\d{4})(?:-([0-9A-Za-z]+))?", order)
    if not match:
        return [order.lower()] if order else []
    family, number, suffix = match.group(1).upper(), match.group(2), match.group(3)
    base = f"{family.lower()}{number}"
    exact = f"{base}-{suffix.lower()}" if suffix else base
    names: list[str] = []

    def add(name: str) -> None:
        if name and name not in names:
            names.append(name)

    if family in {"EL", "ES"}:
        add(f"el{number}_es{number}")
    add(exact)
    add(f"{exact}_pv")
    if suffix:
        add(base)
        add(f"{base}_pv")
    else:
        add(f"{base}-0000")
    if family in {"EP", "EPP"} and suffix:
        add(f"ep{number}-{suffix.lower()}")
        add(f"epp{number}-{suffix.lower()}")
        add(f"ep{number}-{suffix.lower()}_pv")
        add(f"epp{number}-{suffix.lower()}_pv")
    if family in {"EL", "ES"}:
        other = int(number) + 100
        if other <= 9999:
            low, high = sorted((int(number), other))
            add(f"el{low}_el{high}")
    if order.upper() == "EL9012":
        # Beckhoff's EL9012 page publishes the EL9011 picture.
        add("el9011")
    return names


def connection_score(order: str, title: str, url: str = "") -> int:
    """Prefer the page that is this module's connection diagram."""
    text = re.sub(r"\s+", " ", _plain(title)).strip().lower()
    compact = re.sub(r"\s+", "", text)
    key = order.strip().lower()
    base = re.sub(r"-.*", "", key)
    named = key in compact or base in compact
    manual_drawing = _connection_title(text) and _same_manual(order, url)
    if not named and not manual_drawing:
        return 0
    score = 1
    if key in compact:
        score += 4
    if compact.startswith(key) or compact.startswith(base):
        score += 3
    if _connection_title(text):
        score += 12
    if manual_drawing:
        score += 12
    if re.search(r"\b(connection|pin assignment|pinout)\b", text):
        score += 6
    if _rejected_title(text):
        score -= 8
    return score


def accept_sheet(order: str, title: str, parsed: dict[str, object]) -> bool:
    """Keep a page only when it is this order's terminal and circuit drawing."""
    text = re.sub(r"\s+", " ", title).strip().lower()
    if _rejected_title(text):
        return False
    points = parsed.get("points") or []
    figures = parsed.get("figures") or []
    if _connection_title(text):
        return bool(points or figures)
    if points:
        return True
    if not figures:
        return False
    # A chapter titled only with the order is the product picture, not the numbered drawing.
    if re.sub(r"[\s,]+", "", text) == order.strip().lower():
        return False
    return _order_list(order, text)


def _connection_title(text: str) -> bool:
    return any(
        phrase in text
        for phrase in (
            "leds and connection",
            "connection and leds",
            "contact assignment",
            "signal interface",
            "pin assignment",
        )
    )


def _manual_keys(order: str) -> list[str]:
    """Folder names Beckhoff uses for one order, including ED1839 -> ed183x."""
    key = order.strip().lower()
    base = re.sub(r"-.*", "", key)
    keys = [key, base]
    match = re.fullmatch(r"([a-z]+)(\d+)(\d)", base)
    if match:
        keys.append(f"{match.group(1)}{match.group(2)}x")
    return keys


def _same_manual(order: str, url: str) -> bool:
    segments = [part for part in urllib.parse.urlparse(url).path.lower().split("/") if part]
    return any(key in segments for key in _manual_keys(order))


def _rejected_title(text: str) -> bool:
    """Configuration trees and chapter lists are not the circuit drawing."""
    return any(
        phrase in text
        for phrase in (
            "configuration",
            "overview",
            "introduction",
            "technical data",
            "product description",
            "process image",
            "mounting",
            "diagnos",
            "object description",
            "foreword",
            "parameter",
            "software",
            "mapping",
        )
    )


def parse_connection_page(page_url: str, html: str) -> dict[str, object]:
    """Pull the connection figure and the terminal-point rows from one page."""
    figures: list[str] = []
    for src in re.findall(r'<img\b[^>]*\bsrc="([^"]+)"', html, flags=re.IGNORECASE):
        if "Images/" not in src:
            continue
        absolute = urllib.parse.urljoin(page_url, unescape(src))
        if _infosys(absolute) and absolute not in figures:
            figures.append(absolute)
    points: list[dict[str, str]] = []
    for table in re.findall(r"<table\b[\s\S]*?</table>", html, flags=re.IGNORECASE):
        headers = " ".join(
            _plain(cell) for cell in re.findall(r"<th\b[^>]*>([\s\S]*?)</th>", table, flags=re.IGNORECASE)
        ).lower()
        if not any(word in headers for word in ("terminal point", "pin", "socket", "contact")):
            continue
        for row_html in re.findall(r"<tr\b[\s\S]*?</tr>", table, flags=re.IGNORECASE):
            cells = [
                _plain(cell)
                for cell in re.findall(r"<t[dh]\b[^>]*>([\s\S]*?)</t[dh]>", row_html, flags=re.IGNORECASE)
            ]
            cells = [cell for cell in cells if cell]
            if not cells or _header_row(cells) or cells[0] in {"…", "...", ".."}:
                continue
            points.append(_point(cells))
            if len(points) >= 64:
                break
        if points:
            break
    title_match = re.search(r"<title>([\s\S]*?)</title>", html, flags=re.IGNORECASE)
    return {
        "title": _plain(title_match.group(1)) if title_match else "",
        "source": page_url,
        "figures": figures[:8],
        "points": points,
    }


def module_sheet(order: str) -> dict[str, object]:
    """Photo names plus the published pinout. Empty when Beckhoff has no page."""
    order = order.strip()
    photos = photo_urls(order)
    with _lock:
        cached = _cache.get(order)
    if cached is not None:
        return cached
    sheet: dict[str, object] = {
        "order": order,
        "photos": photos,
        "figures": [],
        "points": [],
        "source": "",
        "title": "",
        "note": "",
        "overlay": None,
    }
    if not _ORDER.fullmatch(order):
        sheet["note"] = "Beckhoff does not publish an electrical schematic for this module."
        return _store(order, sheet)
    try:
        found = _find_pinout(order)
        if found is None:
            found = _find_product_schematic(order)
    except (OSError, urllib.error.URLError, TimeoutError, ValueError):
        sheet["note"] = "The Beckhoff electrical schematic could not be loaded."
        return sheet
    if found is None:
        sheet["note"] = "Beckhoff does not publish an electrical schematic for this module."
    else:
        sheet["figures"] = found["figures"]
        sheet["points"] = found["points"]
        sheet["source"] = found["source"]
        sheet["title"] = found["title"]
        sheet["overlay"] = found.get("overlay")
    return _store(order, sheet)


def _find_pinout(order: str) -> dict[str, object] | None:
    seen: set[str] = set()
    for query in (
        f"{order} LEDs and connection",
        f"{order} contact assignment",
        f"{order} signal interface",
        order,
    ):
        taken = 0
        for url, title in _search(order, query):
            if url in seen:
                continue
            if taken >= 2:
                break
            seen.add(url)
            taken += 1
            html = _fetch(url)
            parsed = parse_connection_page(url, html)
            page_title = str(parsed["title"] or title)
            if order.lower() not in page_title.lower() and order.lower() not in html.lower():
                continue
            if accept_sheet(order, page_title, parsed):
                return parsed
    return None


def product_picture(html: str, order: str) -> dict[str, object] | None:
    """The labeled product-page picture, when the gallery publishes one."""
    key = order.strip().lower()
    best: dict[str, object] | None = None
    for match in re.finditer(r'\[\s*\{\s*"alt"\s*:', html):
        try:
            data, _end = json.JSONDecoder().raw_decode(html[match.start() :])
        except json.JSONDecodeError:
            continue
        if not isinstance(data, list):
            continue
        for item in data:
            picture = _labeled_picture(item, key)
            if picture is None:
                continue
            if best is None or _prefer_picture(picture, best):
                best = picture
    if best is None:
        return None
    return {
        "url": best["url"],
        "width": best["width"],
        "height": best["height"],
        "html": best["html"],
    }


def _labeled_picture(item: object, order: str) -> dict[str, object] | None:
    if not isinstance(item, dict):
        return None
    desk = item.get("desktop")
    if not isinstance(desk, dict):
        return None
    url = _picture_url(str(desk.get("url") or ""), order)
    labels = item.get("labels")
    if not url or not isinstance(labels, str) or "picture-legend" not in labels:
        return None
    marks = sanitize_marks(labels)
    width = desk.get("width")
    height = desk.get("height")
    if not marks or not isinstance(width, int) or not isinstance(height, int):
        return None
    if width < 1 or height < 1:
        return None
    return {"url": url, "width": width, "height": height, "html": marks, "labeled": "_fv" in url}


def _prefer_picture(picture: dict[str, object], best: dict[str, object]) -> bool:
    """A functional view outranks another labeled photo of the same module."""
    if bool(picture["labeled"]) != bool(best["labeled"]):
        return bool(picture["labeled"])
    return len(str(picture["html"])) > len(str(best["html"]))


def _picture_url(url: str, order: str) -> str:
    parsed = urllib.parse.urlparse(url)
    name = parsed.path.rsplit("/", 1)[-1].lower()
    key = order.strip().lower()
    if parsed.scheme != "https" or parsed.netloc != "multimedia.beckhoff.com":
        return ""
    if not (name.startswith(f"{key}_") or name.startswith(f"{key}.")):
        return ""
    path = parsed.path[: -len(".webp")] if parsed.path.endswith(".jpg.webp") else parsed.path
    return urllib.parse.urlunparse(("https", "multimedia.beckhoff.com", path, "", "", ""))


def sanitize_marks(html: str) -> str:
    """Keep Beckhoff's label text and arrow images. Drop every other tag."""
    parser = _MarkParser()
    parser.feed(html)
    parser.close()
    return "".join(parser.out)


class _MarkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, close=False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start(tag, attrs, close=True)

    def _start(self, tag: str, attrs: list[tuple[str, str | None]], close: bool) -> None:
        if self._skip:
            if not close:
                self._skip += 1
            return
        values = {name: value or "" for name, value in attrs}
        if tag == "br":
            self.out.append("<br>")
            return
        if tag == "img":
            image = _arrow(values)
            if image:
                self.out.append(image)
            return
        if tag != "div":
            if not close:
                self._skip = 1
            return
        classes = [
            name
            for name in values.get("class", "").split()
            if re.fullmatch(r"picture-legend(?:-[a-z0-9]+)*", name)
        ]
        if not classes:
            if not close:
                self._skip = 1
            return
        self.out.append(f'<div class="{" ".join(classes)}" style="{_css(values.get("style", ""))}">')
        if close:
            self.out.append("</div>")

    def handle_endtag(self, tag: str) -> None:
        if self._skip:
            self._skip -= 1
            return
        if tag == "div":
            self.out.append("</div>")

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        text = data.replace("\r", "").replace("\n", " ").strip()
        if text:
            self.out.append(escape(text))


def _css(style: str) -> str:
    kept: list[str] = []
    for part in style.split(";"):
        if ":" not in part:
            continue
        name, value = (piece.strip().lower() for piece in part.split(":", 1))
        if name not in _STYLE:
            continue
        if not re.fullmatch(r"-?\d+(?:\.\d+)?px|\d+", value):
            continue
        kept.append(f"{name}:{value}")
    return ";".join(kept)


def _arrow(attrs: dict[str, str]) -> str:
    src = attrs.get("src", "")
    if not _ARROW.fullmatch(src):
        return ""
    parts = [f'src="{src}"', 'alt=""']
    for name in ("width", "height"):
        if attrs.get(name, "").isdigit():
            parts.append(f'{name}="{attrs[name]}"')
    return "<img " + " ".join(parts) + ">"


def _find_product_schematic(order: str) -> dict[str, object] | None:
    page = _product_pages().get(order.strip().lower(), "")
    if not page:
        return None
    picture = product_picture(_read(_opener(), page), order)
    if picture is None:
        return None
    return {
        "title": f"{order.strip()} pictures",
        "source": page,
        "figures": [picture["url"]],
        "points": [],
        "overlay": {"width": picture["width"], "height": picture["height"], "html": picture["html"]},
    }


def _product_pages() -> dict[str, str]:
    """Order number to its Beckhoff product page, loaded once from the sitemap."""
    global _pages
    with _lock:
        cached = _pages
    if cached is not None:
        return cached
    pages = _parse_sitemap(_read(_opener(), _SITEMAP, 8_000_000))
    with _lock:
        _pages = pages
    return pages


def _parse_sitemap(xml: str) -> dict[str, str]:
    pages: dict[str, str] = {}
    for loc in re.findall(r"<loc>([^<]+)</loc>", xml):
        parsed = urllib.parse.urlparse(unescape(loc.strip()))
        if parsed.scheme != "https" or parsed.netloc != "www.beckhoff.com":
            continue
        if "/products/" not in parsed.path or not parsed.path.endswith(".html"):
            continue
        stem = parsed.path.rsplit("/", 1)[-1][: -len(".html")].lower()
        if re.fullmatch(r"[a-z]{1,4}\d{4}(?:-[0-9a-z]{1,8})?", stem):
            pages.setdefault(stem, urllib.parse.urlunparse(parsed._replace(query="", fragment="")))
    return pages


def _store(order: str, sheet: dict[str, object]) -> dict[str, object]:
    with _lock:
        _cache[order] = sheet
    return sheet


def _order_list(order: str, title: str) -> bool:
    """True when the title is this order, or this order beside sibling orders."""
    compact = re.sub(r"\s+", "", title.lower())
    parts = [part for part in compact.split(",") if part]
    key = order.strip().lower()
    return bool(parts) and key in parts and all(
        re.fullmatch(r"[a-z]{1,4}\d{4}(?:-[0-9a-z]{2,8})?", part) for part in parts
    )


def _search(order: str, query: str) -> list[tuple[str, str]]:
    opener = _opener()
    form_html = _read(opener, _SEARCH)
    fields = _hidden_fields(form_html)
    fields["solr_contentText"] = query
    fields["button1.x"] = "1"
    fields["button1.y"] = "1"
    payload = urllib.parse.urlencode(fields).encode("utf-8")
    request = urllib.request.Request(
        _SEARCH,
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": _UA, "Referer": _SEARCH},
    )
    with opener.open(request, timeout=25) as response:
        html = response.read(2_000_000).decode("utf-8", "replace")
    ranked: list[tuple[int, str, str]] = []
    seen: set[str] = set()
    for match in _HIT.finditer(html):
        url = unescape(match.group(1))
        title = _plain(match.group(2))
        if not _infosys(url) or url in seen:
            continue
        seen.add(url)
        score = connection_score(order, title, url)
        if score >= 6:
            ranked.append((score, url, title))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [(url, title) for _score, url, title in ranked[:4]]


def _fetch(url: str) -> str:
    if not _infosys(url):
        raise ValueError(url)
    return _read(_opener(), url)


def _read(opener: urllib.request.OpenerDirector, url: str, limit: int = 2_000_000) -> str:
    if not _beckhoff(url):
        raise ValueError(url)
    request = urllib.request.Request(url, headers={"User-Agent": _UA})
    with opener.open(request, timeout=25) as response:
        if not _beckhoff(response.geturl()):
            raise ValueError(response.geturl())
        return response.read(limit).decode("utf-8", "replace")


def _opener() -> urllib.request.OpenerDirector:
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def _hidden_fields(html: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for tag in re.findall(r"<input\b[^>]*>", html, flags=re.IGNORECASE):
        if not re.search(r'type="hidden"', tag, flags=re.IGNORECASE):
            continue
        name = re.search(r'name="([^"]+)"', tag)
        value = re.search(r'value="([^"]*)"', tag)
        if name:
            fields[unescape(name.group(1))] = unescape(value.group(1)) if value else ""
    return fields


def _infosys(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme == "https" and parsed.netloc == "infosys.beckhoff.com"


def _beckhoff(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.scheme == "https" and parsed.netloc in {
        "infosys.beckhoff.com",
        "www.beckhoff.com",
    }


def _point(cells: list[str]) -> dict[str, str]:
    if len(cells) >= 3:
        return {"name": cells[0], "number": cells[1], "description": cells[2]}
    if len(cells) == 2:
        return {"name": cells[0], "number": cells[1], "description": ""}
    return {"name": cells[0], "number": "", "description": ""}


def _header_row(cells: list[str]) -> bool:
    return all(cell.lower().rstrip(":") in _HEADER for cell in cells)


def _plain(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", " ", fragment)
    return re.sub(r"\s+", " ", unescape(text)).strip()
