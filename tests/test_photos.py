"""sitt-photos: picking a day and a night photo of a station from Wikimedia Commons.
All Commons answers here are made up; no network."""

import json

import httpx
import pytest

from sitt import commons, photos


@pytest.fixture
def no_picks(monkeypatch):
    """No hand-picked photos, so the search is what's tested."""
    monkeypatch.setattr(commons, "_stations", lambda: {})


def page(
    title,
    width=4000,
    height=2600,
    when="2019-05-04 11:20:00",
    mime="image/jpeg",
    description="",
    licence="CC BY-SA 4.0",
    author="<a href='x'>Asha R</a>",
    categories="Dadar railway station",
):
    return {
        "title": title,
        "imageinfo": [
            {
                "width": width,
                "height": height,
                "mime": mime,
                "url": f"https://upload.example/{title}",
                "descriptionurl": f"https://commons.example/wiki/{title}",
                "extmetadata": {
                    "DateTimeOriginal": {"value": when},
                    "Artist": {"value": author},
                    "LicenseShortName": {"value": licence},
                    "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0"},
                    "ImageDescription": {"value": description},
                    "Categories": {"value": categories},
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


class Commons:
    """A pretend Commons: categories and searches answer from `pages`, renderings and
    downloads are recorded; `fail` makes downloads of matching URLs fail."""

    def __init__(self, pages, fail=""):
        self.pages, self.fail = pages, fail
        self.asked, self.downloads = [], []

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "commons.wikimedia.org":
            params = dict(request.url.params)
            assert params["format"] == "json" and "User-Agent" in request.headers
            if "titles" in params:  # renderings of the chosen files
                width = params["iiurlwidth"]
                return httpx.Response(
                    200,
                    json={
                        "query": {
                            "pages": [
                                {
                                    "title": t,
                                    "imageinfo": [
                                        {"thumburl": f"https://upload.example/{t}/{width}px.jpg"}
                                    ],
                                }
                                for t in params["titles"].split("|")
                            ]
                        }
                    },
                )
            assert "iiurlwidth" not in params  # discovery never asks for thumbnails
            key = params.get("gcmtitle") or params.get("gsrsearch")
            self.asked.append(key)
            return httpx.Response(200, json={"query": {"pages": self.pages(key)}})
        self.downloads.append(str(request.url))
        if self.fail and self.fail in str(request.url):
            return httpx.Response(503)
        return httpx.Response(
            200, content=f"jpeg {request.url}".encode(), headers={"content-type": "image/jpeg"}
        )

    def client(self):
        return httpx.Client(
            transport=httpx.MockTransport(self.handle), headers={"User-Agent": photos.USER_AGENT}
        )


def dadar_only(key):
    return DADAR if key == "Category:Dadar railway station" else []


def taken(when):
    return {"DateTimeOriginal": {"value": when}}


def test_night_by_words_or_camera_clock_and_day_otherwise():
    assert photos.classify("File:X at night.jpg", {}) == "night"
    assert photos.classify("File:X.jpg", taken("2020-01-01 20:05:00")) == "night"
    assert photos.classify("File:X.jpg", taken("2020-01-01 05:30:00")) == "night"
    assert photos.classify("File:X.jpg", taken("2020-01-01 09:05:00")) == "day"
    assert photos.classify("File:X.jpg", taken("2020-01-01")) == "day"
    # Commons's date template: the time is in the datetime attribute, not the text.
    template = taken('<time class="dtstart" datetime="2014-10-25T19:40">25 October 2014</time>')
    assert photos.classify("File:X.jpg", template) == "night"


def test_maps_locos_portraits_small_and_png_are_left_out():
    kept = {c.title for c in (photos.candidate(p, "Dadar") for p in DADAR) if c}
    assert kept == {
        "File:Dadar station platform 1.jpg",
        "File:Dadar station at night.jpg",
        "File:Dadar platform 3.jpg",
    }


def test_search_results_must_name_the_station():
    elsewhere = page("File:Busy junction at night.jpg", categories="Thane railway station")
    assert photos.candidate(elsewhere, "Dadar", from_search=True) is None
    named = page(
        "File:IMG_1234.jpg", description="Platform at Dadar", categories="Dadar railway station"
    )
    assert photos.candidate(named, "Dadar", from_search=True) is not None


def test_credits_keep_words_apart_and_use_the_asked_for_attribution():
    p = page("File:Dadar station 1.jpg", author="Asha R<br>Derivative: Ravi K")
    c = photos.candidate(p, "Dadar")
    assert c.author == "Asha R Derivative: Ravi K"
    p["imageinfo"][0]["extmetadata"]["Attribution"] = {"value": "Photo by <b>Asha</b>"}
    credit = photos.candidate(p, "Dadar").credit()
    assert credit["author"] == "Photo by Asha"
    assert credit["licence_url"].startswith("https://creativecommons.org/")


def test_one_day_and_one_night_photo_and_a_tile_are_saved_with_credits(tmp_path, no_picks):
    commons = Commons(dadar_only)
    with commons.client() as client:
        credits = photos.fetch_station(client, "DR", "Dadar", tmp_path / "DR")
    assert commons.asked[0] == "Category:Dadar railway station"
    assert set(credits) == {"day.jpg", "night.jpg", "tile.jpg"}
    assert credits["day.jpg"]["title"] == "File:Dadar station platform 1.jpg"
    assert credits["night.jpg"]["title"] == "File:Dadar station at night.jpg"
    assert credits["tile.jpg"]["title"] == credits["day.jpg"]["title"]
    assert credits["day.jpg"]["author"] == "Asha R"
    assert {u.rsplit("/", 1)[1] for u in commons.downloads} == {"1920px.jpg", "640px.jpg"}
    folder = tmp_path / "DR"
    assert sorted(p.name for p in folder.iterdir()) == [
        "credits.json",
        "day.jpg",
        "night.jpg",
        "tile.jpg",
    ]
    assert json.loads((folder / "credits.json").read_text("utf-8")) == credits


def test_a_failed_download_changes_nothing(tmp_path, no_picks):
    """Old photos and their credits stay exactly as they were; no half-written files."""
    folder = tmp_path / "DR"
    folder.mkdir()
    (folder / "day.jpg").write_bytes(b"old day")
    (folder / "credits.json").write_text('{"day.jpg": {"author": "Old"}}', "utf-8")
    commons = Commons(dadar_only, fail="night")
    with commons.client() as client, pytest.raises(httpx.HTTPStatusError):
        photos.fetch_station(client, "DR", "Dadar", folder)
    assert sorted(p.name for p in folder.iterdir()) == ["credits.json", "day.jpg"]
    assert (folder / "day.jpg").read_bytes() == b"old day"
    assert json.loads((folder / "credits.json").read_text("utf-8")) == {
        "day.jpg": {"author": "Old"}
    }


def test_looking_again_drops_an_old_photo_with_no_new_one(tmp_path, no_picks):
    folder = tmp_path / "DR"
    folder.mkdir()
    (folder / "night.jpg").write_bytes(b"someone else's night photo")
    only_day = [page("File:Dadar station platform 1.jpg")]
    commons = Commons(lambda key: only_day if key.startswith("Category:Dadar railway") else [])
    with commons.client() as client:
        credits = photos.fetch_station(client, "DR", "Dadar", folder)
    assert "night.jpg" not in credits and not (folder / "night.jpg").exists()


def test_junction_category_names_are_tried_and_nothing_found_saves_nothing(tmp_path, no_picks):
    commons = Commons(lambda key: [])
    with commons.client() as client:
        assert photos.fetch_station(client, "KYN", "Kalyan", tmp_path / "KYN") == {}
    assert "Category:Kalyan Junction railway station" in commons.asked
    assert not (tmp_path / "KYN").exists()
    assert not photos.has_photos(tmp_path / "KYN")


def test_commons_errors_continuation_and_rate_limits(monkeypatch):
    monkeypatch.setattr(photos.time, "sleep", lambda s: None)
    calls = []

    def handle(request):
        calls.append(dict(request.url.params))
        if len(calls) == 1:
            return httpx.Response(429, headers={"retry-after": "1"})
        if "cmcontinue" not in request.url.params:
            return httpx.Response(
                200,
                json={
                    "query": {"pages": [{"title": "a"}]},
                    "continue": {"cmcontinue": "x", "continue": "-||"},
                },
            )
        return httpx.Response(200, json={"query": {"pages": [{"title": "b"}]}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        assert [p["title"] for p in photos._query(client, generator="categorymembers")] == [
            "a",
            "b",
        ]

    def error(request):
        return httpx.Response(200, json={"error": {"code": "maxlag", "info": "busy"}})

    with (
        httpx.Client(transport=httpx.MockTransport(error)) as client,
        pytest.raises(photos.CommonsError),
    ):
        photos._query(client, generator="search")


def test_hand_picked_photos_are_saved_without_searching(tmp_path):
    """Dadar has hand-picked photos: those are downloaded, Commons isn't searched."""
    commons_api = Commons(lambda key: pytest.fail(f"searched for {key}"))
    with commons_api.client() as client:
        credits = photos.fetch_station(client, "DR", "Dadar", tmp_path / "DR")
    assert set(credits) == {"day.jpg", "night.jpg", "tile.jpg"}
    assert credits["day.jpg"]["title"] == commons.photo("DR", "day")["credit"]["title"]
    assert commons_api.downloads == [
        commons.photo("DR", "day")["url"],
        commons.photo("DR", "day")["tile"],
        commons.photo("DR", "night")["url"],
    ]


def test_saved_search_results_give_way_to_a_pick(tmp_path):
    folder = tmp_path / "DR"
    folder.mkdir()
    (folder / "credits.json").write_text('{"day.jpg": {"author": "x"}}', "utf-8")  # old search
    assert photos.has_photos(folder) and not photos.has_photos(folder, "DR")
    (folder / "credits.json").write_text('{"day.jpg": {"source": "pick"}}', "utf-8")
    assert photos.has_photos(folder, "DR")
    (folder / "credits.json").write_text('{"day.jpg": {"source": "search"}}', "utf-8")
    assert photos.has_photos(folder, "XX")  # no pick for that station: keep what's there
