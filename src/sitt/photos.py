"""Real photos of each station, one by day and one by night, from Wikimedia Commons.

Run on the PC (it needs the internet), only when you ask for it:

    uv run sitt-photos              # every station that has no photos yet
    uv run sitt-photos DR KYN       # just these stations
    uv run sitt-photos --force DR   # look again, replacing what's there

The web app's "Find real photos" button on a station's page does the same for that one
station. Photos are saved to data/photos/<CODE>/: day.jpg and night.jpg (1920 px wide,
about 0.3-0.8 MB each), tile.jpg (a 640 px copy of the day photo for the station list) and
credits.json. Commons photos are free to use with the photographer and licence credited;
the station page shows that credit on the picture, with links to the photo and licence.

How a photo is picked: every file in the station's own Commons category ("Dadar railway
station", "Kalyan Junction railway station", ...), plus a search by name whose results must
name the station and look like a station photo. Only landscape JPEG photos at least
1200 px wide are kept; maps, logos, signs, tickets and locomotive photos (railfans upload
many) are left out. "Night" is a photo whose title, description or categories say night,
evening or dusk, or whose camera clock says 19:00-06:00; "day" is any other. The largest,
most recent station-like photo of each kind wins.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import httpx

from sitt import commons as picked
from sitt.config import load_settings
from sitt.db import open_with_retry

API = "https://commons.wikimedia.org/w/api.php"
# Wikimedia asks every tool to say who it is: https://meta.wikimedia.org/wiki/User-Agent_policy
USER_AGENT = (
    "ShouldITakeThisTrain/1.0 (personal Mumbai train app; "
    "https://github.com/vinay443/Should-I-Take-This-Train-) httpx"
)
WIDTH = 1920  # standard Commons thumbnail widths, so they're usually already made
TILE_WIDTH = 640
MIN_WIDTH = 1200
KINDS = ("day", "night")
PAUSE = 1.0  # seconds between stations, to go easy on Commons
LEAVE_OUT = re.compile(
    r"\b(map|maps|logo|plan|diagram|ticket|tickets|timetable|sign|signs|signage|board|boards|"
    r"locomotive|locomotives|loco|locos|wap-?\d|wag-?\d|wdm-?\d|wdg-?\d|wdp-?\d|wcam|wcg|"
    r"engine|shed|interior of coach|inside the train|seat|seats|toilet|poster|"
    r"advertisement|advertisements|selfie|bus station|police station)\b",
    re.I,
)
NIGHT_WORDS = re.compile(r"\b(night|nights|nighttime|night-time|evening|dusk|after dark)\b", re.I)
STATION_WORDS = re.compile(r"\b(station|platform|terminus|railway|local train|suburban)\b", re.I)
CLOCK = re.compile(r"\d{4}[-:]\d{2}[-:]\d{2}[ T](\d{1,2}):\d{2}")
YEAR = re.compile(r"\b(19|20)(\d{2})\b")


def is_night_hour(hour: int) -> bool:
    """19:00-06:00 counts as night, for picking photos and for showing them."""
    return hour >= 19 or hour < 6


@dataclass
class Candidate:
    title: str  # "File:..."
    page: str  # its Commons page
    width: int
    height: int
    author: str
    attribution: str  # the credit the author asked for, if any
    licence: str
    licence_url: str
    kind: str  # "day" or "night"
    score: float

    def credit(self) -> dict:
        return {
            "title": self.title,
            "author": self.attribution or self.author,
            "licence": self.licence,
            "licence_url": self.licence_url,
            "page": self.page,
        }


def _raw(meta: dict, key: str) -> str:
    return str((meta.get(key) or {}).get("value", ""))


def _text(meta: dict, key: str) -> str:
    """A metadata value as plain text (Commons gives HTML): tags become spaces."""
    plain = html.unescape(re.sub(r"<[^>]+>", " ", _raw(meta, key)))
    return re.sub(r"\s+", " ", plain).strip()


def _taken(meta: dict) -> str:
    """When the photo was taken: the machine-readable datetime="..." if Commons gives one
    (from its date template), otherwise the text."""
    raw = _raw(meta, "DateTimeOriginal")
    attribute = re.search(r'datetime="([^"]+)"', raw)
    return attribute.group(1) if attribute else _text(meta, "DateTimeOriginal")


def classify(title: str, meta: dict) -> str:
    words = " ".join((title, _text(meta, "ImageDescription"), _text(meta, "Categories")))
    if NIGHT_WORDS.search(words):
        return "night"
    clock = CLOCK.search(_taken(meta))
    if clock and is_night_hour(int(clock.group(1))):
        return "night"
    return "day"


def candidate(page: dict, name: str, from_search: bool = False) -> Candidate | None:
    """A Commons file as a photo for the station named `name`, or None if it isn't one.
    Files found by search (not in the station's category) must name the station in their
    title or categories and look like a station photo."""
    info = (page.get("imageinfo") or [{}])[0]
    title = page.get("title", "")
    width, height = int(info.get("width") or 0), int(info.get("height") or 0)
    if info.get("mime") != "image/jpeg" or width < MIN_WIDTH or height == 0:
        return None
    if width / height < 1.2:  # a poster needs a landscape picture
        return None
    meta = info.get("extmetadata") or {}
    categories = _text(meta, "Categories")
    words = " ".join((title, _text(meta, "ImageDescription"), categories))
    if LEAVE_OUT.search(words):
        return None
    if from_search and not (
        name.lower() in f"{title} {categories}".lower() and STATION_WORDS.search(words)
    ):
        return None
    licence = _text(meta, "LicenseShortName")
    if not licence:
        return None
    score = min(width * height, 12_000_000) / 1_000_000  # big is good, up to ~12 MP
    if STATION_WORDS.search(words):
        score += 6
    if name.lower() in title.lower():
        score += 4
    years = [int(a + b) for a, b in YEAR.findall(_taken(meta) or title)]
    if years and max(years) >= 2012:
        score += 3
    if not from_search:
        score += 3  # the station's own category is the surest sign it's the right place
    return Candidate(
        title=title,
        page=info.get("descriptionurl", ""),
        width=width,
        height=height,
        author=_text(meta, "Artist") or "unknown",
        attribution=_text(meta, "Attribution"),
        licence=licence,
        licence_url=_raw(meta, "LicenseUrl").strip(),
        kind=classify(title, meta),
        score=score,
    )


class CommonsError(Exception):
    """Commons answered, but with an error (bad request, overloaded, ...)."""


# No thumbnail size here: Commons renders at most 50 thumbnails per request, and asking for
# them would hide every file past the 50th. Renderings are asked for the chosen few only.
DISCOVER = {
    "prop": "imageinfo",
    "iiprop": "url|size|mime|extmetadata",
    "iiextmetadatafilter": "DateTimeOriginal|Artist|Attribution|LicenseShortName|LicenseUrl|"
    "ImageDescription|Categories",
}


def _get(client: httpx.Client, url: str, **kw) -> httpx.Response:
    """A GET that waits once if Wikimedia says "too many requests"."""
    response = client.get(url, **kw)
    if response.status_code == 429:
        try:
            wait = float(response.headers.get("retry-after") or 5)
        except ValueError:
            wait = 5
        time.sleep(min(wait, 30))
        response = client.get(url, **kw)
    response.raise_for_status()
    return response


def _query(client: httpx.Client, limit: int = 500, **params: str) -> list[dict]:
    """Every page a query gives, following "continue" up to `limit` pages."""
    pages: list[dict] = []
    extra: dict[str, str] = {}
    while True:
        query = {"action": "query", "format": "json", "formatversion": "2", **params, **extra}
        body = _get(client, API, params=query).json()
        if "error" in body:
            raise CommonsError(body["error"].get("info") or body["error"].get("code"))
        pages.extend(body.get("query", {}).get("pages", []))
        extra = body.get("continue") or {}
        if not extra or len(pages) >= limit:
            return pages


def category_names(name: str) -> list[str]:
    """The names Commons usually gives a Mumbai station's category."""
    return [f"{name} railway station", f"{name} Junction railway station", f"{name} station"]


def find_candidates(client: httpx.Client, name: str) -> list[Candidate]:
    picked: dict[str, Candidate] = {}
    for category in category_names(name):
        found = _query(
            client,
            generator="categorymembers",
            gcmtitle=f"Category:{category}",
            gcmtype="file",
            gcmlimit="200",
            **DISCOVER,
        )
        for page in found:
            if (c := candidate(page, name)) is not None:
                picked[c.title] = c
        if found:
            break
    for search in (f'"{name}" railway station Mumbai', f'"{name}" railway station night'):
        found = _query(
            client,
            limit=50,
            generator="search",
            gsrsearch=search,
            gsrnamespace="6",
            gsrlimit="50",
            **DISCOVER,
        )
        for page in found:
            if page.get("title") not in picked and (c := candidate(page, name, True)):
                picked[c.title] = c
    return sorted(picked.values(), key=lambda c: (-c.score, c.title))


def best(candidates: list[Candidate]) -> dict[str, Candidate]:
    """The top day photo and the top night photo (either may be missing)."""
    out: dict[str, Candidate] = {}
    for c in candidates:
        out.setdefault(c.kind, c)
    return out


def _rendering(client: httpx.Client, titles: list[str], width: int) -> dict[str, str]:
    """A `width`-px rendering of each file. Files Commons can't render are left out (never
    the full-size original, which can be 20 MB)."""
    pages = _query(
        client, titles="|".join(titles), prop="imageinfo", iiprop="url", iiurlwidth=str(width)
    )
    return {
        p["title"]: p["imageinfo"][0]["thumburl"]
        for p in pages
        if p.get("imageinfo") and p["imageinfo"][0].get("thumburl")
    }


def _download(client: httpx.Client, url: str, path: Path) -> bool:
    response = _get(client, url)
    if not response.headers.get("content-type", "").startswith("image/"):
        return False
    path.write_bytes(response.content)
    return True


def _picked_downloads(code: str) -> list[tuple[str, str, dict]]:
    """The hand-picked photos of a station (sitt.commons) as (file, url, credit) to save."""
    out = []
    for kind in KINDS:
        if (photo := picked.photo(code, kind)) is not None:
            credit = {**photo["credit"], "source": "pick"}
            out.append((f"{kind}.jpg", photo["url"], {**credit, "kind": kind}))
            if kind == "day":
                out.append(("tile.jpg", photo["tile"], {**credit, "kind": "tile"}))
    return out


def _searched_downloads(client: httpx.Client, name: str) -> list[tuple[str, str, dict]]:
    """The best day and night photos a search of Commons finds, as (file, url, credit)."""
    chosen = best(find_candidates(client, name))
    if not chosen:
        return []
    big = _rendering(client, [c.title for c in chosen.values()], WIDTH)
    out = [
        (f"{kind}.jpg", big[c.title], {**c.credit(), "kind": kind, "source": "search"})
        for kind, c in chosen.items()
        if c.title in big
    ]
    if "day" in chosen and chosen["day"].title in big:
        small = _rendering(client, [chosen["day"].title], TILE_WIDTH)
        if small:
            day = {**chosen["day"].credit(), "kind": "tile", "source": "search"}
            out.append(("tile.jpg", next(iter(small.values())), day))
    return out


def fetch_station(client: httpx.Client, code: str, name: str, folder: Path) -> dict[str, dict]:
    """Save a day and a night photo of one station on the PC: the hand-picked ones if the
    station has them, otherwise the best a search of Commons finds. All or nothing: the new
    photos and their credits replace the old ones together, so a photo is never shown
    without its own credit. Returns the credits saved ({} when nothing suitable)."""
    downloads = _picked_downloads(code) or _searched_downloads(client, name)
    if not downloads:
        return {}
    folder.mkdir(parents=True, exist_ok=True)
    tag = uuid.uuid4().hex[:8]  # two fetches of one station at once never share a file
    parts: dict[str, Path] = {}
    credits: dict[str, dict] = {}
    try:
        for final, url, credit in downloads:
            if final == "tile.jpg" and "day.jpg" not in parts:
                continue  # no tile without the day photo it copies
            part = folder / f"{final.split('.')[0]}.{tag}.part"
            if _download(client, url, part):
                parts[final] = part
                credits[final] = credit
        if not credits:
            return {}
        # Everything is here: swap it in. Old photos not in the new set go first, so a
        # stale night.jpg can never show under someone else's credit.
        for old in ("day.jpg", "night.jpg", "tile.jpg"):
            if old not in parts:
                (folder / old).unlink(missing_ok=True)
        notes = folder / f"credits.{tag}.part"
        notes.write_text(json.dumps(credits, indent=2, ensure_ascii=False), "utf-8")
        for final, part in parts.items():
            part.replace(folder / final)
        notes.replace(folder / "credits.json")
        return credits
    finally:
        for leftover in folder.glob(f"*.{tag}.part"):
            leftover.unlink(missing_ok=True)


def make_client() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=30, follow_redirects=True)


def has_photos(folder: Path, code: str | None = None) -> bool:
    """Whether a station already has photos with their credits worth keeping: photos an
    older sitt-photos found by searching don't count once the station has a pick."""
    try:
        credits = json.loads((folder / "credits.json").read_text("utf-8"))
    except (OSError, ValueError):
        return False
    if not credits:
        return False
    searched = any(c.get("source", "search") == "search" for c in credits.values())
    return not (searched and code is not None and picked.photo(code, "day") is not None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sitt-photos", description=__doc__.split("\n\n")[0])
    parser.add_argument("codes", nargs="*", help="station codes (default: every station)")
    parser.add_argument("--force", action="store_true", help="look again even if photos exist")
    parser.add_argument("--db", type=Path, help="database (default: SITT_DB_PATH)")
    args = parser.parse_args(argv)
    db = args.db or load_settings().db_path
    photos = Path(db).parent / "photos"
    with open_with_retry(Path(db), read_only=True) as con:
        stations = con.execute("SELECT code, name FROM stations ORDER BY line, seq").fetchall()
    known = {code for code, _ in stations}
    wanted = {c.upper() for c in args.codes}
    if wanted - known:
        print(f"Unknown station code(s): {', '.join(sorted(wanted - known))}")
        return 2
    todo = [(c, n) for c, n in stations if not wanted or c in wanted]
    missing: dict[str, list[str]] = {"day": [], "night": []}
    with make_client() as client:
        for i, (code, name) in enumerate(todo):
            folder = photos / code
            if has_photos(folder, code) and not args.force:
                continue
            if i:
                time.sleep(PAUSE)
            try:
                credits = fetch_station(client, code, name, folder)
            except (httpx.HTTPError, CommonsError) as error:
                print(f"{code} {name}: Wikimedia Commons didn't answer ({error}).")
                continue
            except OSError as error:
                print(f"{code} {name}: couldn't save the photos ({error}).")
                continue
            kinds = sorted(c["kind"] for c in credits.values() if c["kind"] in KINDS)
            print(f"{code:<6} {name}: {', '.join(kinds) if kinds else 'no photos found'}")
            for kind in KINDS:
                if kind not in kinds:
                    missing[kind].append(code)
    for kind in KINDS:
        if missing[kind]:
            print(f"No {kind} photo found for: {' '.join(missing[kind])}")
    print(f"Photos are in {photos}. Credits are shown on each station's page.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
