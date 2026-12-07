"""Beckhoff product photos and the published connection diagram for one order.

Photos are named files on multimedia.beckhoff.com. The pinout is the figure and
terminal table on the matching information-system page. Nothing is drawn when
that page does not exist.
"""

from __future__ import annotations

import http.cookiejar
import re
import threading
import urllib.parse
import urllib.request
from html import unescape

_MEDIA = "https://multimedia.beckhoff.com/media/{name}__web_preview.png"
_SEARCH = "https://infosys.beckhoff.com/search/default.aspx?lg=en"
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
}
_UA = "Mozilla/5.0 (compatible; EtherCAT-check/1.0; local module reference)"

_cache: dict[str, dict[str, object]] = {}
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


def connection_score(order: str, title: str) -> int:
    """Prefer the page that is this module's connection diagram."""
    text = re.sub(r"\s+", " ", _plain(title)).strip().lower()
    compact = re.sub(r"\s+", "", text)
    key = order.strip().lower()
    base = re.sub(r"-.*", "", key)
    if key not in compact and base not in compact:
        return 0
    score = 1
    if key in compact:
        score += 4
    if compact.startswith(key) or compact.startswith(base):
        score += 3
    if "leds and connection" in text or "signal interface" in text:
        score += 12
    if "connection" in text or "pin assignment" in text or "pinout" in text:
        score += 6
    if "introduction" in text:
        score -= 2
    if "technical data" in text or text.endswith(" index"):
        score -= 4
    return score


def accept_sheet(order: str, title: str, parsed: dict[str, object]) -> bool:
    """Keep a page only when it is this order's published connection diagram."""
    text = re.sub(r"\s+", " ", title).strip().lower()
    points = parsed.get("points") or []
    figures = parsed.get("figures") or []
    if points and not any(word in text for word in ("introduction", "technical data", "product description")):
        return True
    if not figures:
        return False
    if any(word in text for word in ("connection", "signal interface", "pin assignment", "pinout")):
        return True
    return _order_list(order, text)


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
            if not cells or _header_row(cells):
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
    }
    if not _ORDER.fullmatch(order):
        sheet["note"] = "Beckhoff does not publish a connection diagram for this module."
        return _store(order, sheet)
    try:
        found = _find_pinout(order)
    except (OSError, urllib.error.URLError, TimeoutError, ValueError):
        sheet["note"] = "The Beckhoff connection page could not be loaded."
        return sheet
    if found is None:
        sheet["note"] = "Beckhoff does not publish a connection diagram for this module."
    else:
        sheet["figures"] = found["figures"]
        sheet["points"] = found["points"]
        sheet["source"] = found["source"]
        sheet["title"] = found["title"]
    return _store(order, sheet)


def _find_pinout(order: str) -> dict[str, object] | None:
    seen: set[str] = set()
    for query in (order, f"{order} LEDs and connection"):
        taken = 0
        for url, title in _search(order, query):
            if url in seen:
                continue
            if taken >= 2:
                break
            seen.add(url)
            taken += 1
            parsed = parse_connection_page(url, _fetch(url))
            if accept_sheet(order, str(parsed["title"] or title), parsed):
                return parsed
    return None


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
        re.fullmatch(r"[a-z]{1,4}\d{4}(?:-[0-9a-z]+)?", part) for part in parts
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
        score = connection_score(order, title)
        if score >= 6:
            ranked.append((score, url, title))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [(url, title) for _score, url, title in ranked[:4]]


def _fetch(url: str) -> str:
    if not _infosys(url):
        raise ValueError(url)
    return _read(_opener(), url)


def _read(opener: urllib.request.OpenerDirector, url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": _UA})
    with opener.open(request, timeout=25) as response:
        return response.read(2_000_000).decode("utf-8", "replace")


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
