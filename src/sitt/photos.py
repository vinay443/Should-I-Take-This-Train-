"""Real photos of each station, one by day and one by night, from Wikimedia Commons.

Run on the PC (it needs the internet), only when you ask for it:

    uv run sitt-photos              # every station that has no photos yet
    uv run sitt-photos DR KYN       # just these stations
    uv run sitt-photos --force DR   # look again, replacing what's there

The web app's "Find real photos" button on a station's page does the same for that one
station. Photos are saved to data/photos/<CODE>/day.jpg and night.jpg (1920 px wide, about
0.3-0.8 MB each) with credits.json: Commons photos are free to use with the photographer
and licence credited, and the station page shows that credit under the picture.

How a photo is picked: the station's own Commons category ("Dadar railway station",
"Kalyan Junction railway station", ...) and a search for the station by name, keeping
landscape JPEG photos at least 1200 px wide, and leaving out maps, logos, signs, tickets
and photos of locomotives (railfans upload many of those). "Night" is a photo whose title,
description or categories say night or evening, or whose camera clock says 19:00-05:00;
"day" is any other. The largest, most recent station-like photo of each kind wins.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import httpx

from sitt.config import load_settings
from sitt.db import open_with_retry

API = "https://commons.wikimedia.org/w/api.php"
# Wikimedia asks every tool to say who it is: https://meta.wikimedia.org/wiki/User-Agent_policy
USER_AGENT = (
    "ShouldITakeThisTrain/1.0 (personal Mumbai train app; "
    "https://github.com/vinay443/Should-I-Take-This-Train-) httpx"
)
WIDTH = 1920
MIN_WIDTH = 1200
KINDS = ("day", "night")
LEAVE_OUT = re.compile(
    r"\b(map|maps|logo|plan|diagram|ticket|timetable|sign|signage|board|boards|"
    r"locomotive|loco|wap-?\d|wag-?\d|wdm-?\d|wdg-?\d|wdp-?\d|wcam|wcg|engine|shed|"
    r"interior of coach|inside the train|seat|toilet|poster|advertisement|selfie)\b",
    re.I,
)
NIGHT_WORDS = re.compile(r"\b(night|nighttime|night-time|evening|dusk|after dark)\b", re.I)
STATION_WORDS = re.compile(r"\b(station|platform|terminus|railway|local train|suburban)\b", re.I)
CLOCK = re.compile(r"\d{4}[-:]\d{2}[-:]\d{2}[ T](\d{1,2}):\d{2}")
YEAR = re.compile(r"\b(19|20)(\d{2})\b")


@dataclass
class Candidate:
    title: str  # "File:..."
    url: str  # a WIDTH-px rendering
    page: str  # its Commons page, for the credit
    width: int
    height: int
    author: str
    licence: str
    kind: str  # "day" or "night"
    score: float

    def credit(self) -> dict:
        return {
            "title": self.title,
            "author": self.author,
            "licence": self.licence,
            "page": self.page,
        }


def _text(meta: dict, key: str) -> str:
    """A metadata value as plain text (Commons gives HTML)."""
    value = str((meta.get(key) or {}).get("value", ""))
    return html.unescape(re.sub(r"<[^>]+>", "", value)).strip()


def classify(title: str, meta: dict) -> str:
    words = " ".join((title, _text(meta, "ImageDescription"), _text(meta, "Categories")))
    if NIGHT_WORDS.search(words):
        return "night"
    clock = CLOCK.search(_text(meta, "DateTimeOriginal"))
    if clock and (int(clock.group(1)) >= 19 or int(clock.group(1)) < 5):
        return "night"
    return "day"


def candidate(page: dict, name: str) -> Candidate | None:
    """A Commons file as a photo for the station named `name`, or None if it isn't one."""
    info = (page.get("imageinfo") or [{}])[0]
    title = page.get("title", "")
    width, height = int(info.get("width") or 0), int(info.get("height") or 0)
    if info.get("mime") != "image/jpeg" or width < MIN_WIDTH or height == 0:
        return None
    if width / height < 1.2:  # a poster needs a landscape picture
        return None
    meta = info.get("extmetadata") or {}
    words = " ".join((title, _text(meta, "ImageDescription")))
    if LEAVE_OUT.search(words):
        return None
    licence = _text(meta, "LicenseShortName")
    if not licence:
        return None
    score = min(width * height, 12_000_000) / 1_000_000  # big is good, up to ~12 MP
    if STATION_WORDS.search(words):
        score += 6
    if name.lower() in title.lower():
        score += 4
    years = [int(a + b) for a, b in YEAR.findall(_text(meta, "DateTimeOriginal") or title)]
    if years and max(years) >= 2012:
        score += 3
    return Candidate(
        title=title,
        url=info.get("thumburl") or info.get("url", ""),
        page=info.get("descriptionurl", ""),
        width=width,
        height=height,
        author=_text(meta, "Artist") or "unknown",
        licence=licence,
        kind=classify(title, meta),
        score=score,
    )


IMAGEINFO = {
    "prop": "imageinfo",
    "iiprop": "url|size|mime|extmetadata",
    "iiurlwidth": str(WIDTH),
    "iiextmetadatafilter": "DateTimeOriginal|Artist|LicenseShortName|ImageDescription|Categories",
}


def _query(client: httpx.Client, **params: str) -> list[dict]:
    response = client.get(
        API, params={"action": "query", "format": "json", "formatversion": "2", **params}
    )
    response.raise_for_status()
    return response.json().get("query", {}).get("pages", [])


def category_names(name: str) -> list[str]:
    """The names Commons usually gives a Mumbai station's category."""
    return [f"{name} railway station", f"{name} Junction railway station", f"{name} station"]


def find_candidates(client: httpx.Client, name: str) -> list[Candidate]:
    pages: dict[str, dict] = {}
    for category in category_names(name):
        found = _query(
            client,
            generator="categorymembers",
            gcmtitle=f"Category:{category}",
            gcmtype="file",
            gcmlimit="200",
            **IMAGEINFO,
        )
        pages.update({p["title"]: p for p in found})
        if found:
            break
    for search in (f'"{name}" railway station Mumbai', f'"{name}" station night'):
        found = _query(
            client,
            generator="search",
            gsrsearch=search,
            gsrnamespace="6",
            gsrlimit="50",
            **IMAGEINFO,
        )
        pages.update({p["title"]: p for p in found if p["title"] not in pages})
    picked = (candidate(page, name) for page in pages.values())
    return sorted((c for c in picked if c), key=lambda c: -c.score)


def best(candidates: list[Candidate]) -> dict[str, Candidate]:
    """The top day photo and the top night photo (either may be missing)."""
    out: dict[str, Candidate] = {}
    for c in candidates:
        out.setdefault(c.kind, c)
    return out


def fetch_station(client: httpx.Client, code: str, name: str, folder: Path) -> dict[str, dict]:
    """Find and save a day and a night photo for one station. Returns the credits saved."""
    chosen = best(find_candidates(client, name))
    if not chosen:
        return {}
    folder.mkdir(parents=True, exist_ok=True)
    credits = {}
    for kind, photo in chosen.items():
        response = client.get(photo.url)
        response.raise_for_status()
        if not response.headers.get("content-type", "").startswith("image/"):
            continue
        part = folder / f"{kind}.jpg.part"
        part.write_bytes(response.content)
        part.replace(folder / f"{kind}.jpg")
        credits[f"{kind}.jpg"] = {**photo.credit(), "kind": kind}
    (folder / "credits.json").write_text(json.dumps(credits, indent=2, ensure_ascii=False), "utf-8")
    return credits


def make_client() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=30, follow_redirects=True)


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
    wanted = {c.upper() for c in args.codes}
    if wanted - {code for code, _ in stations}:
        print(f"Unknown station code(s): {', '.join(sorted(wanted - {c for c, _ in stations}))}")
        return 2
    todo = [(c, n) for c, n in stations if not wanted or c in wanted]
    missing: dict[str, list[str]] = {"day": [], "night": []}
    with make_client() as client:
        for code, name in todo:
            folder = photos / code
            if (folder / "credits.json").exists() and not args.force:
                continue
            try:
                credits = fetch_station(client, code, name, folder)
            except httpx.HTTPError as error:
                print(f"{code} {name}: couldn't reach Wikimedia Commons ({error}).")
                continue
            kinds = sorted(c["kind"] for c in credits.values())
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
