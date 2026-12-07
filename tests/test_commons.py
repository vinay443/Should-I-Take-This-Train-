"""The hand-picked Wikimedia Commons photos (sitt.commons, data/station_photos.json)."""

import hashlib

from sitt import commons
from sitt.web.app import HERO_KEYS


def test_every_picked_photo_has_a_full_credit():
    stations = commons._stations()
    assert len(stations) >= 80 and all("day" in s for s in stations.values())
    for code, kinds in stations.items():
        for kind, entry in kinds.items():
            assert kind in ("day", "night"), code
            assert entry["file"] and entry["width"] >= 1000, (code, kind)
            assert entry["author"] and entry["licence"], (code, kind)
            assert entry["licence_url"].startswith("http"), (code, kind)


def test_urls_follow_the_commons_layout():
    # Commons files live under the first one and two hex digits of the name's MD5.
    name = "Byculla_station.jpg"
    digest = hashlib.md5(name.encode()).hexdigest()
    assert digest[:2] == "57"
    assert commons.image_url("Byculla station.jpg", 1920, 2592) == (
        "https://upload.wikimedia.org/wikipedia/commons/thumb/5/57/"
        "Byculla_station.jpg/1920px-Byculla_station.jpg"
    )
    # Never asks for a size bigger than the original: the original itself.
    assert commons.image_url("Byculla station.jpg", 1920, 1040).endswith(
        "/5/57/Byculla_station.jpg"
    )
    assert "%2C" in commons.page_url("Dadar, platform.jpg")


def test_photo_gives_sizes_for_phones_and_desktops():
    dadar = commons.photo("DR", "day")
    assert dadar["url"].endswith("1920px-Mumbai_03-2016_78_Dadar_station.jpg")
    assert dadar["srcset"].count("w,") == 1 and " 960w" in dadar["srcset"]
    assert "/500px-" in dadar["tile"]
    assert dadar["credit"]["page"].startswith("https://commons.wikimedia.org/wiki/File:")
    assert commons.photo("THK", "night") is None and commons.photo("NOPE", "day") is None


def test_every_page_header_has_a_photo():
    for key in HERO_KEYS:
        assert commons.hero(key) is not None, key


def test_srcset_offers_the_original_when_it_is_between_sizes():
    # 1040 px wide: the 960 copy, then the original at its true width.
    assert commons.srcset("Kurla.jpg", 1040).endswith("/Kurla.jpg 1040w")
    assert " 960w, " in commons.srcset("Kurla.jpg", 1040)
    # Wider than 1920: the two standard sizes. Narrower than 960: just the original.
    assert commons.srcset("Big.jpg", 4000).count(", ") == 1
    assert commons.srcset("Small.jpg", 800) == f"{commons.image_url('Small.jpg', 800, 800)} 800w"
