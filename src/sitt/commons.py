"""The hand-picked Wikimedia Commons photos of each station (data/station_photos.json).

Each station has a day photo, and a night photo where Commons has a real one. Photos are
shown straight from Wikimedia's servers (which allow that, with the credit shown), in the
size the screen needs; `sitt-photos` can also save copies on the PC for offline use.
"""

from __future__ import annotations

import functools
import hashlib
import json
from pathlib import Path
from urllib.parse import quote

DATA = Path(__file__).parent / "data" / "station_photos.json"
UPLOAD = "https://upload.wikimedia.org/wikipedia/commons"
SIZES = (960, 1920)  # standard Commons widths, so they're already made and cached
TILE = 500


@functools.lru_cache(maxsize=1)
def _data() -> dict:
    return json.loads(DATA.read_text("utf-8"))


def _stations() -> dict:
    return _data()["stations"]


def _heroes() -> dict:
    return _data().get("heroes", {})


def _path(file: str) -> tuple[str, str]:
    name = file.replace(" ", "_")
    digest = hashlib.md5(name.encode("utf-8")).hexdigest()  # noqa: S324 - Commons' own layout
    return f"{digest[0]}/{digest[:2]}", quote(name)


def image_url(file: str, width: int, original_width: int) -> str:
    """A `width`-px rendering of a Commons file, or the original if it's no wider."""
    folder, name = _path(file)
    if original_width <= width:
        return f"{UPLOAD}/{folder}/{name}"
    return f"{UPLOAD}/thumb/{folder}/{name}/{width}px-{name}"


def srcset(file: str, width: int) -> str:
    """Every standard size up to the original, and the original itself when it's between
    them, each with its true width, so the browser can pick the sharpest that fits."""
    sizes = [size for size in SIZES if size < width] + [min(width, SIZES[-1])]
    return ", ".join(f"{image_url(file, size, width)} {size}w" for size in dict.fromkeys(sizes))


def page_url(file: str) -> str:
    return "https://commons.wikimedia.org/wiki/File:" + quote(file.replace(" ", "_"))


def photo(code: str, kind: str) -> dict | None:
    """The day or night photo of a station: big and tile URLs, srcset, and its credit."""
    entry = _stations().get(code, {}).get(kind)
    return None if entry is None else _described(entry)


def hero(key: str) -> dict | None:
    """The photo behind a page's title ("trip", "stations", "patterns", "lines", "metro")."""
    entry = _heroes().get(key)
    return None if entry is None else _described(entry)


def _described(entry: dict) -> dict:
    file, width = entry["file"], entry["width"]
    return {
        "url": image_url(file, SIZES[-1], width),
        "srcset": srcset(file, width),
        "tile": image_url(file, TILE, width),
        "credit": {
            "title": f"File:{file}",
            "author": entry["author"],
            "licence": entry["licence"],
            "licence_url": entry["licence_url"],
            "page": page_url(file),
        },
    }


def codes() -> set[str]:
    return set(_stations())
