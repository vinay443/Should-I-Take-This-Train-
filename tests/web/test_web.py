"""The web app's API (sitt.web.app), against the invented sample timetable. No network."""

import contextlib
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from conftest import SAMPLE_CSV
from fastapi.testclient import TestClient

from sitt.db import init_db
from sitt.ingest.timetable import load_timetable, read_timetable
from sitt.tz import IST
from sitt.web.app import create_app

NOW = datetime(2026, 9, 28, 7, 0, tzinfo=IST)  # a Monday morning


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # no .env
    path = tmp_path / "sitt.duckdb"
    with init_db(path) as con:
        load_timetable(con, read_timetable(SAMPLE_CSV))
    return path


@pytest.fixture
def client(db):
    collected = []

    def fake_collect(db_path, data_dir):
        collected.append((db_path, data_dir))
        return "Live check just now: ntes 3 readings."

    app = create_app(db_path=db, model_dir=None, now=lambda: NOW, collect=fake_collect)
    test_client = TestClient(app)
    test_client.collected = collected
    return test_client


def test_the_page_and_its_files_are_served(client):
    page = client.get("/")
    assert page.status_code == 200 and "Should I take this train?" in page.text
    for path in (
        "/static/app.js",
        "/static/styles.css",
        "/static/fonts/doto-latin-900-normal.woff2",
    ):
        assert client.get(path).status_code == 200, path
    assert "fonts.googleapis.com" not in page.text  # works offline


def test_status_and_stations(client):
    status = client.get("/api/status").json()
    assert status["database"] and status["trains"] == 13 and status["sample_timetable"]
    assert status["observations"] == 0 and status["last_collected"] is None
    assert status["manual_collection"] is True and status["mobond_enabled"] is False
    stations = client.get("/api/stations").json()
    assert stations[0] == {
        "code": "CSMT",
        "name": "Chhatrapati Shivaji Maharaj Terminus",
        "seq": 0,
    } or (stations[0]["code"] == "CSMT")
    assert {"KYN", "TNA", "DR"} <= {s["code"] for s in stations}


def test_recommend(client):
    response = client.get("/api/recommend", params={"from": "kalyan", "to": "CSMT"})
    assert response.status_code == 200
    answer = response.json()
    assert answer["origin"] == "Kalyan" and answer["origin_code"] == "KYN"
    assert answer["asked_at"] == "2026-09-28T07:00+05:30"
    assert answer["reason"].startswith("Wait for the 07:12 fast: arrives 08:19")
    assert answer["timetable_only"] and answer["level"] == "timetable"
    pick = answer["options"][answer["choice"]]
    assert pick["number"] == "90106" and pick["type"] == "fast"
    assert pick["departs"] == "2026-09-28T07:12+05:30"
    assert pick["crowding"]["score"] in range(1, 6) and pick["live"] is None
    assert "Rules: take the earliest predicted arrival" in answer["explanation"]


def test_recommend_at_a_time_and_for_a_train(client):
    later = client.get(
        "/api/recommend", params={"from": "KYN", "to": "CSMT", "at": "07:30", "date": "2026-09-29"}
    ).json()
    assert later["asked_at"] == "2026-09-29T07:30+05:30"
    assert later["options"][0]["departs"].startswith("2026-09-29T07:31")
    focused = client.get("/api/recommend", params={"from": "KYN", "to": "CSMT", "train": "07:31"})
    assert focused.json()["options"][focused.json()["focus"]]["number"] == "90108"
    missing = client.get("/api/recommend", params={"from": "KYN", "to": "CSMT", "train": "07:13"})
    assert (
        missing.status_code == 404 and "No train leaves Kalyan at 07:13" in missing.json()["error"]
    )


@pytest.mark.parametrize(
    "params, status, text",
    [
        ({"from": "KYN", "to": "Thaane"}, 400, "Did you mean Thane (TNA)?"),
        ({"from": "KYN", "to": "kalyan"}, 400, "two different stations"),
        ({"from": "KYN", "to": "CSMT", "at": "25:00"}, 400, "at must be a time"),
        ({"from": "KYN", "to": "CSMT", "date": "tomorrow"}, 400, "date must look like"),
    ],
)
def test_recommend_errors(client, params, status, text):
    response = client.get("/api/recommend", params=params)
    assert response.status_code == status
    assert text in response.json()["error"]


def test_live_readings_reach_the_page(client, db):
    with init_db(db) as con:
        con.execute(
            "INSERT INTO observations (observed_at, train_id, station_code, delay_minutes, "
            "source, train_number, event) "
            "VALUES (?, 'central-90106', 'KYN', 9, 'ntes', '90106', 'at')",
            [NOW - timedelta(minutes=5)],
        )
    answer = client.get("/api/recommend", params={"from": "KYN", "to": "CSMT"}).json()
    fast = next(o for o in answer["options"] if o["number"] == "90106")
    assert fast["live"] == {
        "delay": 9,
        "at": "2026-09-28T06:55+05:30",
        "station": "KYN",
        "source": "ntes",
    }
    assert fast["departure_delay"] == 9 and not answer["timetable_only"]
    assert client.get("/api/status").json()["last_collected"] == "2026-09-28T06:55+05:30"


def test_collect_only_when_asked(client, db):
    client.get("/api/recommend", params={"from": "KYN", "to": "CSMT"})
    assert client.collected == []  # showing trains never collects
    response = client.post("/api/collect")
    assert response.json() == {"message": "Live check just now: ntes 3 readings."}
    assert client.collected == [(db, db.parent)]  # batches beside the database


def test_log_crowding_and_list_reports(client):
    response = client.post(
        "/api/reports",
        json={"station": "Kalyan", "departure": "7:12", "service": "fast", "crowd": 4},
    )
    assert response.status_code == 201
    logged = response.json()
    assert logged["train"] == "07:12 fast from KYN" and logged["crowd_label"] == "packed"
    reports = client.get("/api/reports").json()
    assert reports[0]["id"] == logged["id"] and reports[0]["crowd"] == 4
    # The report feeds the crowding estimate for that train.
    answer = client.get("/api/recommend", params={"from": "KYN", "to": "CSMT"}).json()
    fast = next(o for o in answer["options"] if o["number"] == "90106")
    assert "report" in fast["crowding"]["reason"]


def test_patterns_page_survives_a_failing_model_section(client, db, monkeypatch):
    from sitt import patterns

    with init_db(db) as con:
        con.execute(
            "INSERT INTO observations (observed_at, train_id, station_code, "
            "actual_or_expected_time, time_kind, delay_minutes, source, event) VALUES "
            "(?, 'central-90106', 'KYN', ?, 'expected', 8, 'ntes', 'departure')",
            [NOW + timedelta(minutes=17), NOW + timedelta(minutes=20)],
        )

    def broken(con):
        raise RuntimeError("something unexpected")

    monkeypatch.setattr(patterns, "model_progress", broken)
    response = client.get("/api/patterns")
    assert response.status_code == 200
    assert response.json()["runs"] == 1 and "model" not in response.json()


def test_a_report_just_logged_can_be_taken_back(client):
    body = {"station": "Kalyan", "departure": "7:12", "service": "fast", "crowd": 5}
    logged = client.post("/api/reports", json=body).json()
    (listed,) = client.get("/api/reports").json()
    assert listed["can_undo"] is True
    assert client.delete(f"/api/reports/{logged['id']}").status_code == 204
    assert client.get("/api/reports").json() == []
    # The estimate no longer uses it.
    answer = client.get("/api/recommend", params={"from": "KYN", "to": "CSMT"}).json()
    fast = next(o for o in answer["options"] if o["number"] == "90106")
    assert "report" not in fast["crowding"]["reason"]
    gone = client.delete(f"/api/reports/{logged['id']}")
    assert gone.status_code == 404 and "taken back already" in gone.json()["error"]


def test_older_reports_and_the_bots_cannot_be_taken_back(client, db):
    from sitt.web.app import UNDO_MINUTES

    now = datetime.now(UTC)
    with init_db(db) as con:
        for when, source in [
            (now - timedelta(minutes=UNDO_MINUTES + 1), "web"),  # too old
            (now - timedelta(minutes=1), "telegram"),  # from the bot
        ]:
            con.execute(
                "INSERT INTO crowd_reports (reported_at, station_code, train_description, "
                "crowd_level, source) VALUES (?, 'KYN', '07:12 fast from KYN', 3, ?)",
                [when, source],
            )
    reports = client.get("/api/reports").json()
    assert [r["can_undo"] for r in reports] == [False, False]
    for report in reports:
        refused = client.delete(f"/api/reports/{report['id']}")
        assert refused.status_code == 409
        assert f"in the last {UNDO_MINUTES} minutes" in refused.json()["error"]
    assert len(client.get("/api/reports").json()) == 2


@pytest.mark.parametrize(
    "body",
    [
        {"station": "KYN", "departure": "7:12", "service": "express", "crowd": 4},
        {"station": "KYN", "departure": "7:12", "service": "fast", "crowd": 9},
        {"station": "KYN", "departure": "soon", "service": "fast", "crowd": 3},
        {"station": "Atlantis", "departure": "7:12", "service": "fast", "crowd": 3},
    ],
)
def test_bad_reports_are_refused(client, body):
    assert client.post("/api/reports", json=body).status_code in (400, 422)
    assert client.get("/api/reports").json() == []


def test_without_a_database(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client = TestClient(create_app(db_path=tmp_path / "missing.duckdb", model_dir=None))
    assert client.get("/api/status").json()["database"] is False
    response = client.get("/api/recommend", params={"from": "KYN", "to": "CSMT"})
    assert response.status_code == 503 and "sitt-init-db" in response.json()["error"]
    assert not (tmp_path / "missing.duckdb").exists()


# --- found by review ---


def test_reads_and_writes_at_the_same_time_all_succeed(client):
    import concurrent.futures

    def post(i):
        body = {"station": "KYN", "departure": "7:12", "service": "fast", "crowd": 1 + i % 5}
        return client.post("/api/reports", json=body).status_code

    def get(_):
        return client.get("/api/recommend", params={"from": "KYN", "to": "CSMT"}).status_code

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(post, range(10))) + list(pool.map(get, range(10)))
        mixed = [pool.submit(post if i % 2 else get, i) for i in range(16)]
        codes += [future.result() for future in mixed]
    assert set(codes) <= {200, 201}, codes
    assert len(client.get("/api/reports?limit=50").json()) == 18


def _hold_database(path, ready, release):
    import duckdb

    con = duckdb.connect(str(path))  # a writer in another process, like the bot or collector
    ready.set()
    release.wait(30)
    con.close()


def test_a_database_held_by_another_process_gives_a_clear_busy_answer(client, db):
    import multiprocessing

    context = multiprocessing.get_context("spawn")
    ready, release = context.Event(), context.Event()
    holder = context.Process(target=_hold_database, args=(db, ready, release))
    holder.start()
    try:
        assert ready.wait(30)
        response = client.get("/api/recommend", params={"from": "KYN", "to": "CSMT"})
        assert response.status_code == 503
        assert "busy" in response.json()["error"]
    finally:
        release.set()
        holder.join(30)
    assert client.get("/api/recommend", params={"from": "KYN", "to": "CSMT"}).status_code == 200


@pytest.mark.parametrize("day", ["9999-12-31", "0001-01-01", "2030-01-01"])
def test_far_away_dates_are_refused_cleanly(client, day):
    response = client.get("/api/recommend", params={"from": "KYN", "to": "CSMT", "date": day})
    assert response.status_code == 400 and "within a year" in response.json()["error"]


def test_validation_errors_are_readable(client):
    response = client.post(
        "/api/reports",
        json={"station": "K" * 80, "departure": "7:12", "service": "fast", "crowd": 3},
    )
    assert response.status_code == 422
    error = response.json()["error"]
    assert error.startswith("station: ") and "60" in error
    bad_n = client.get("/api/recommend", params={"from": "KYN", "to": "CSMT", "n": 99})
    assert bad_n.status_code == 422 and bad_n.json()["error"].startswith("n: ")


def test_patterns_page_and_api(client, db):
    page = client.get("/patterns")
    assert page.status_code == 200 and "How late have trains been?" in page.text
    assert client.get("/static/patterns.js").status_code == 200
    empty = client.get("/api/patterns").json()
    assert empty["runs"] == 0 and empty["by_hour"] == [] and empty["min_runs"] == 5
    assert "model" not in empty  # nothing to say before there are readings

    from sitt.db import init_db

    with init_db(db) as con:
        # 90106 due at Kalyan 07:12, last read close to its time 8 minutes late.
        con.execute(
            "INSERT INTO observations (observed_at, train_id, station_code, "
            "actual_or_expected_time, time_kind, delay_minutes, source, event) VALUES "
            "(?, 'central-90106', 'KYN', ?, 'expected', 8, 'ntes', 'departure')",
            [NOW + timedelta(minutes=17), NOW + timedelta(minutes=20)],
        )
    data = client.get("/api/patterns").json()
    assert data["runs"] == 1 and data["stations"] == ["KYN"]
    (cell,) = data["by_hour"]
    assert (cell["direction"], cell["key"], cell["median"], cell["few"]) == ("up", 7, 8.0, True)
    assert [b["key"] for b in data["bands"]][:2] == ["early", "am_peak"]
    # One day of readings: too few to show weekdays and weekends apart.
    kinds = {k["key"]: k["days"] for k in data["day_kinds"]}
    assert data["split_ready"] is False and data["by_kind"] == {} and sum(kinds.values()) == 1
    # And how far that is from a delay model trained on real readings.
    assert data["model"]["ready"] is False and data["model"]["in_use"] is None
    assert data["model"]["gates"][0] == {
        "name": "days with observations",
        "have": 1,
        "need": 28,
        "met": False,
    }


def test_stations_list_the_main_line_then_the_harbour_line(client, db, tmp_path):
    from conftest import harbour_csv

    with init_db(db) as con:
        load_timetable(con, read_timetable(harbour_csv(tmp_path), line="harbour"))
    listed = client.get("/api/stations").json()
    lines = [s["line"] for s in listed]
    # Main line stations first (CSMT, Masjid, Sandhurst Road and Kurla among them), then
    # the Harbour line's own: the two lines' places never interleave.
    first_harbour = lines.index("harbour")
    assert set(lines[:first_harbour]) == {"central"} and set(lines[first_harbour:]) == {"harbour"}
    main = [s["seq"] for s in listed[:first_harbour]]
    harbour = [s["seq"] for s in listed[first_harbour:]]
    assert main == sorted(main) and harbour == sorted(harbour)
    status = client.get("/api/status").json()
    assert status["lines"] == [
        {"line": "central", "trains": 13},
        {"line": "harbour", "trains": status["trains"] - 13},
    ]
    codes = [s["code"] for s in listed]
    assert codes[0] == "CSMT" and codes[first_harbour] == "DKRD"  # Dockyard Road, 4th
    assert "CLA" in codes[:first_harbour] and codes.count("CSMT") == 1


def test_a_report_logged_from_a_harbour_train_keeps_its_line(client, db, tmp_path):
    from conftest import harbour_csv

    with init_db(db) as con:
        load_timetable(con, read_timetable(harbour_csv(tmp_path), line="harbour"))
    answer = client.get(
        "/api/recommend", params={"from": "CSMT", "to": "CLA", "at": "05:00"}
    ).json()
    assert {o["line"] for o in answer["options"]} == {"central", "harbour"}

    body = {"station": "CSMT", "departure": "05:30", "service": "slow", "crowd": 4}
    logged = client.post("/api/reports", json=body | {"line": "harbour"})
    assert logged.status_code == 201
    with init_db(db) as con:
        line, matched = con.execute(
            "SELECT line, matched_train_id FROM crowd_reports WHERE id = ?", [logged.json()["id"]]
        ).fetchone()
    assert line == "harbour" and (matched is None or matched.startswith("harbour-"))

    wrong = client.post("/api/reports", json=body | {"station": "KYN", "line": "harbour"})
    assert wrong.status_code == 400 and "No harbour line train calls at" in wrong.json()["error"]


def test_a_journey_with_one_change_is_given_as_data(client, db, tmp_path):
    from conftest import harbour_csv

    with init_db(db) as con:
        load_timetable(con, read_timetable(harbour_csv(tmp_path), line="harbour"))
    answer = client.get(
        "/api/recommend", params={"from": "KYN", "to": "PNVL", "at": "04:00", "date": "2026-09-28"}
    ).json()
    assert answer["options"] == [] and answer["choice"] is None
    assert answer["reason"].startswith("No train runs from Kalyan to Panvel without a change")
    # Sample 90101 (Kalyan 04:15, Kurla 05:09), then Harbour 98009 from Kurla at 05:17.
    assert answer["change"] == {
        "from": "KYN",
        "at": "CLA",
        "to": "PNVL",
        "first_departs": "2026-09-28T04:15+05:30",
        "second_departs": "2026-09-28T05:17+05:30",
    }
    # An ordinary answer has none.
    assert (
        client.get("/api/recommend", params={"from": "KYN", "to": "CSMT"}).json()["change"] is None
    )


def test_lines_api_lists_every_line_and_what_is_loaded(client):
    lines = client.get("/api/lines").json()
    keys = [line["key"] for line in lines]
    assert keys[:2] == ["central", "western"] and "transharbour" in keys
    central = next(line for line in lines if line["key"] == "central")
    assert central["loaded"] and central["trains"] > 0 and central["colour"].startswith("#")
    assert not next(line for line in lines if line["key"] == "western")["loaded"]

    detail = client.get("/api/lines/central").json()
    assert detail["station_list"] and detail["trains"] == central["trains"]
    missing = client.get("/api/lines/hyperloop")
    assert missing.status_code == 404 and "hyperloop" in missing.json()["error"]


def test_line_and_metro_pages_are_served(client):
    for path in ("/lines", "/lines/central", "/lines/western", "/metro"):
        page = client.get(path)
        assert page.status_code == 200 and '<nav class="rail"' in page.text, path
    assert "/static/lines.js" in client.get("/lines/harbour").text


@pytest.fixture
def no_picks(monkeypatch):
    """No hand-picked Commons photos: the drawings and saved photos are what's tested."""
    from sitt import commons

    monkeypatch.setattr(commons, "_stations", lambda: {})


def test_a_station_has_data_pictures_and_a_page(client, no_picks):
    station = client.get("/api/stations/dr").json()
    assert station["code"] == "DR" and station["departures"] and not station["photos"]
    # Drawn pictures, the city first, fixed for this version.
    assert [url.split("?")[0] for url in station["slides"]] == [
        "/art/station/DR/1.svg",
        "/art/station/DR/2.svg",
        "/art/station/DR/0.svg",
    ]
    picture = client.get(station["slides"][2])
    assert picture.status_code == 200 and picture.headers["content-type"] == "image/svg+xml"
    assert "Dadar" in picture.text
    assert client.get("/art/station/DR/3.svg").status_code == 404
    assert client.get("/art/station/NOPE/0.svg").status_code == 404
    assert client.get("/api/stations/NOPE").status_code == 404
    page = client.get("/stations/DR")
    assert page.status_code == 200 and "/static/stations.js?v=" in page.text
    assert "__VERSION__" not in page.text
    for key in ("trip", "stations", "patterns", "lines", "metro"):
        assert client.get(f"/art/hero/{key}.svg").status_code == 200
    assert client.get("/art/hero/nope.svg").status_code == 404


def test_your_own_photos_replace_the_drawings(db):
    folder = db.parent / "photos" / "DR"
    folder.mkdir(parents=True)
    (folder / "b.jpg").write_bytes(b"\xff\xd8 jpeg")
    (folder / "a.webp").write_bytes(b"RIFF webp")
    (folder / "notes.txt").write_text("not a photo")
    (db.parent / "photos" / "secret.jpg").write_bytes(b"outside the station folder")
    client = TestClient(create_app(db_path=db, model_dir=None, now=lambda: NOW))
    station = client.get("/api/stations/DR").json()
    slides = [url.split("?")[0] for url in station["slides"]]
    assert station["photos"] and slides == ["/photos/DR/a.webp", "/photos/DR/b.jpg"]
    assert client.get("/photos/DR/b.jpg").content == b"\xff\xd8 jpeg"
    for bad in ("/photos/DR/notes.txt", "/photos/DR/..%2Fsecret.jpg", "/photos/DR/missing.jpg"):
        assert client.get(bad).status_code == 404, bad


def test_photo_addresses_cant_reach_outside_the_station_folders(db, no_picks):
    """No climbing out with "..", no other folder by name, no links: only a known station's
    own folder under data/photos."""
    photos = db.parent / "photos"
    (photos / "DR").mkdir(parents=True)
    (db.parent / "leak.png").write_bytes(b"outside")
    (photos / "leak.png").write_bytes(b"in photos but not a station folder")
    elsewhere = db.parent / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "x.jpg").write_bytes(b"another folder")
    # On Windows without the right to make links there's nothing to test.
    with contextlib.suppress(OSError):
        (photos / "DR" / "link.jpg").symlink_to(elsewhere / "x.jpg")
    (photos / "NOTASTN").mkdir()
    (photos / "NOTASTN" / "y.jpg").write_bytes(b"no such station")
    client = TestClient(create_app(db_path=db, model_dir=None, now=lambda: NOW))
    for bad in (
        "/photos/%2e%2e/leak.png",
        "/photos/%2E%2E/leak.png",
        "/photos/..%5C..%5Celsewhere/x.jpg",
        f"/photos/{str(elsewhere).replace('/', '%2F')}/x.jpg",
        "/photos/C:%5CUsers/x.jpg",
        "/photos/DR/link.jpg",
        "/photos/NOTASTN/y.jpg",
    ):
        response = client.get(bad)
        assert response.status_code == 404, bad
    assert not client.get("/api/stations/DR").json()["photos"]


def test_station_data_says_when_it_is_from(client):
    station = client.get("/api/stations/DR").json()
    assert station["as_of"] == NOW.strftime("%Y-%m-%d %H:%M")
    assert len(station["drawn"]) == 3


def test_real_photos_by_time_of_day_with_credits(db, no_picks):
    folder = db.parent / "photos" / "DR"
    folder.mkdir(parents=True)
    (folder / "day.jpg").write_bytes(b"day")
    (folder / "night.jpg").write_bytes(b"night")
    credit = {"author": "Asha R", "licence": "CC BY-SA 4.0", "page": "https://c/x", "kind": "day"}
    (folder / "credits.json").write_text(json.dumps({"day.jpg": credit}), "utf-8")
    morning = TestClient(create_app(db_path=db, model_dir=None, now=lambda: NOW))  # 07:00
    station = morning.get("/api/stations/DR").json()
    assert [u.split("?")[0] for u in station["slides"]] == [
        "/photos/DR/day.jpg",
        "/photos/DR/night.jpg",
    ]
    assert station["slides"][0].split("?m=")[1].isdigit()  # a new photo gets a new address
    assert station["credits"] == [credit, None]
    listed = {s["code"]: s for s in morning.get("/api/stations").json()}
    assert listed["DR"]["photo"].startswith("/photos/DR/day.jpg") and listed["KYN"]["photo"] is None
    assert listed["DR"]["photo_credit"] == "Photo: Asha R, CC BY-SA 4.0, Wikimedia Commons"
    (folder / "tile.jpg").write_bytes(b"small")
    listed = {s["code"]: s for s in morning.get("/api/stations").json()}
    assert listed["DR"]["photo"].startswith("/photos/DR/tile.jpg")  # the light copy
    slides = [u.split("?")[0] for u in morning.get("/api/stations/DR").json()["slides"]]
    assert "/photos/DR/tile.jpg" not in slides
    evening = TestClient(create_app(db_path=db, model_dir=None, now=lambda: NOW.replace(hour=21)))
    assert evening.get("/api/stations/DR").json()["slides"][0].startswith("/photos/DR/night.jpg")


def test_find_photos_button(db):
    asked = []

    def fake(code, name, folder):
        asked.append((code, name, folder.name))
        return {"day.jpg": {"kind": "day"}, "night.jpg": {"kind": "night"}}

    client = TestClient(create_app(db_path=db, model_dir=None, now=lambda: NOW, find_photos=fake))
    assert client.post("/api/stations/dr/photos").json() == {"found": ["day", "night"]}
    assert asked == [("DR", "Dadar", "DR")]
    assert client.post("/api/stations/NOPE/photos").status_code == 404
    assert client.post("/api/stations/..%2F/photos").status_code == 404

    def down(code, name, folder):
        raise httpx.ConnectError("no internet")

    offline = TestClient(create_app(db_path=db, model_dir=None, now=lambda: NOW, find_photos=down))
    response = offline.post("/api/stations/DR/photos")
    assert response.status_code == 502 and "Wikimedia" in response.json()["error"]

    def full(code, name, folder):
        raise PermissionError(13, "Permission denied")

    disk = TestClient(create_app(db_path=db, model_dir=None, now=lambda: NOW, find_photos=full))
    response = disk.post("/api/stations/DR/photos")
    assert response.status_code == 500 and "save" in response.json()["error"]


def test_hand_picked_commons_photos_by_time_of_day(db):
    from sitt import commons

    morning = TestClient(create_app(db_path=db, model_dir=None, now=lambda: NOW))  # 07:00
    dadar = morning.get("/api/stations/DR").json()
    day, night = commons.photo("DR", "day"), commons.photo("DR", "night")
    assert dadar["photos"] and dadar["slides"] == [day["url"], night["url"]]
    assert dadar["srcsets"][0] == day["srcset"] and " 960w" in day["srcset"]
    assert dadar["credits"][0]["author"] and dadar["tints"] == [False, False]
    assert day["url"].startswith("https://upload.wikimedia.org/wikipedia/commons/")
    evening = TestClient(create_app(db_path=db, model_dir=None, now=lambda: NOW.replace(hour=21)))
    assert evening.get("/api/stations/DR").json()["slides"][0] == night["url"]
    # No real night photo of Thakurli on Commons: after dark its day photo, tinted.
    thakurli = evening.get("/api/stations/THK").json()
    assert commons.photo("THK", "night") is None
    assert thakurli["slides"] == [commons.photo("THK", "day")["url"]] * 2
    assert thakurli["tints"] == [True, False]
    assert morning.get("/api/stations/THK").json()["tints"] == [False]
    # The station list's tiles use the small copies, with a credit.
    listed = {s["code"]: s for s in morning.get("/api/stations").json()}
    assert (
        listed["DR"]["photo"] == day["tile"] and "Wikimedia Commons" in listed["DR"]["photo_credit"]
    )


def test_page_headers_are_real_photos_with_credits(client):
    for path in ("/", "/stations", "/patterns", "/lines", "/metro"):
        page = client.get(path).text
        assert 'class="hero-art" src="https://upload.wikimedia.org/' in page, path
        assert 'class="hero-credit"' in page and "Wikimedia Commons</a>" in page, path
        # Offline, the drawing kept with the page stands in.
        assert 'data-drawn="/art/hero/' in page, path


def test_old_searched_photos_give_way_to_the_picks_but_your_own_win(db):
    from sitt import commons

    folder = db.parent / "photos" / "DR"
    folder.mkdir(parents=True)
    (folder / "day.jpg").write_bytes(b"searched")
    (folder / "credits.json").write_text('{"day.jpg": {"author": "x", "kind": "day"}}', "utf-8")
    client = TestClient(create_app(db_path=db, model_dir=None, now=lambda: NOW))
    dadar = client.get("/api/stations/DR").json()
    assert dadar["slides"][0] == commons.photo("DR", "day")["url"]
    tiles = {s["code"]: s for s in client.get("/api/stations").json()}
    assert tiles["DR"]["photo"] == commons.photo("DR", "day")["tile"]
    assert tiles["DR"]["photo_credit_info"]["page"].startswith("https://commons.wikimedia.org/")
    # Saved copies of the picks, or your own photos (no credits), are shown.
    (folder / "credits.json").write_text('{"day.jpg": {"source": "pick"}}', "utf-8")
    assert client.get("/api/stations/DR").json()["slides"][0].startswith("/photos/DR/day.jpg")
    (folder / "credits.json").unlink()
    assert client.get("/api/stations/DR").json()["slides"][0].startswith("/photos/DR/day.jpg")


def test_photos_are_asked_for_without_the_page_address(client):
    page = client.get("/").text
    assert 'referrerpolicy="no-referrer"' in page
