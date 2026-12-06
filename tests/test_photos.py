"""sitt-photos: picking a day and a night photo of a station from Wikimedia Commons.
All Commons answers here are made up; no network."""

import json

import httpx

from sitt import photos


def page(
    title,
    width=4000,
    height=2600,
    when="2019-05-04 11:20:00",
    mime="image/jpeg",
    description="",
    licence="CC BY-SA 4.0",
    author="<a href='x'>Asha R</a>",
):
    return {
        "title": title,
        "imageinfo": [
            {
                "width": width,
                "height": height,
                "mime": mime,
                "thumburl": f"https://upload.example/{title}/1920px.jpg",
                "url": f"https://upload.example/{title}",
                "descriptionurl": f"https://commons.example/wiki/{title}",
                "extmetadata": {
                    "DateTimeOriginal": {"value": when},
                    "Artist": {"value": author},
                    "LicenseShortName": {"value": licence},
                    "ImageDescription": {"value": description},
                    "Categories": {"value": "Dadar railway station"},
                },
            }
        ],
    }


DADAR = [
    page("File:Dadar station platform 1.jpg"),
    page("File:Dadar station at night.jpg", when="2018-02-01"),
    page("File:Dadar platform 3.jpg", when="2021-08-09 21:40:12", width=3000, height=2000),
    page("File:Dadar station map.jpg"),  # a map
    page("File:WAP-7 at Dadar.jpg"),  # a locomotive
    page("File:Dadar station portrait.jpg", width=2000, height=3000),  # not landscape
    page("File:Dadar small.jpg", width=800, height=500),  # too small
    page("File:Dadar station.png", mime="image/png"),
]


def transport(pages_for, downloads):
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "commons.wikimedia.org":
            params = dict(request.url.params)
            assert params["format"] == "json" and "User-Agent" in request.headers
            key = params.get("gcmtitle") or params.get("gsrsearch")
            return httpx.Response(200, json={"query": {"pages": pages_for(key)}})
        downloads.append(str(request.url))
        return httpx.Response(200, content=b"\xff\xd8jpeg", headers={"content-type": "image/jpeg"})

    return httpx.MockTransport(handle)


def taken(when):
    return {"DateTimeOriginal": {"value": when}}


def test_night_by_words_or_camera_clock_and_day_otherwise():
    assert photos.classify("File:X at night.jpg", {}) == "night"
    assert photos.classify("File:X.jpg", taken("2020-01-01 20:05:00")) == "night"
    assert photos.classify("File:X.jpg", taken("2020-01-01 04:30:00")) == "night"
    assert photos.classify("File:X.jpg", taken("2020-01-01 09:05:00")) == "day"
    assert photos.classify("File:X.jpg", taken("2020-01-01")) == "day"


def test_maps_locos_portraits_small_and_png_are_left_out():
    kept = {c.title for c in (photos.candidate(p, "Dadar") for p in DADAR) if c}
    assert kept == {
        "File:Dadar station platform 1.jpg",
        "File:Dadar station at night.jpg",
        "File:Dadar platform 3.jpg",
    }


def test_one_day_and_one_night_photo_are_saved_with_credits(tmp_path):
    downloads = []
    seen = []

    def pages_for(key):
        seen.append(key)
        return DADAR if key == "Category:Dadar railway station" else []

    with httpx.Client(
        transport=transport(pages_for, downloads), headers={"User-Agent": photos.USER_AGENT}
    ) as client:
        credits = photos.fetch_station(client, "DR", "Dadar", tmp_path / "DR")
    assert seen[0] == "Category:Dadar railway station"
    assert set(credits) == {"day.jpg", "night.jpg"}
    assert credits["day.jpg"]["title"] == "File:Dadar station platform 1.jpg"
    assert credits["night.jpg"]["title"] == "File:Dadar station at night.jpg"  # bigger, says night
    assert (
        credits["day.jpg"]["author"] == "Asha R" and credits["day.jpg"]["licence"] == "CC BY-SA 4.0"
    )
    assert all(url.endswith("/1920px.jpg") for url in downloads)
    assert (tmp_path / "DR" / "day.jpg").read_bytes() == b"\xff\xd8jpeg"
    assert json.loads((tmp_path / "DR" / "credits.json").read_text("utf-8")) == credits


def test_junction_category_names_are_tried_and_nothing_found_saves_nothing(tmp_path):
    seen = []

    def pages_for(key):
        seen.append(key)
        return []

    with httpx.Client(transport=transport(pages_for, [])) as client:
        assert photos.fetch_station(client, "KYN", "Kalyan", tmp_path / "KYN") == {}
    assert "Category:Kalyan Junction railway station" in seen
    assert not (tmp_path / "KYN").exists()
