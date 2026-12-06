"""A station's page: its lines, timetable summary and next trains leaving it."""

from datetime import datetime

from conftest import SAMPLE_CSV, harbour_csv

from sitt.db import init_db
from sitt.ingest.timetable import load_timetable, read_timetable
from sitt.station_page import station_detail

MONDAY_7AM = datetime(2026, 9, 28, 7, 0)


def _db(tmp_path):
    con = init_db(tmp_path / "t.duckdb")
    load_timetable(con, read_timetable(SAMPLE_CSV))
    load_timetable(con, read_timetable(harbour_csv(tmp_path), line="harbour"))
    return con


def test_unknown_station_is_none_and_codes_ignore_case(tmp_path):
    with _db(tmp_path) as con:
        assert station_detail(con, "NOPE", MONDAY_7AM) is None
        assert station_detail(con, "dr", MONDAY_7AM)["code"] == "DR"


def test_departures_are_the_next_trains_leaving_in_order(tmp_path):
    with _db(tmp_path) as con:
        detail = station_detail(con, "DR", MONDAY_7AM, limit=4)
        assert detail["name"] == "Dadar"
        assert [line["key"] for line in detail["lines"]] == ["central"]
        times = [(d["day"], d["time"]) for d in detail["departures"]]
        assert len(times) == 4
        today = [t for day, t in times if day == "today"]
        assert all(t >= "07:00" for t in today) and today == sorted(today)
        # Destinations are where the train ends, never the station itself.
        assert all(d["toward"] != "Dadar" for d in detail["departures"])


def test_after_the_last_train_the_list_runs_on_into_tomorrow(tmp_path):
    with _db(tmp_path) as con:
        late = station_detail(con, "VDLR", datetime(2026, 9, 28, 23, 59), limit=20)
        # By the calendar, every train after 23:59 is tomorrow: tonight's after-midnight
        # trains first, then the morning's, in time order.
        assert {d["day"] for d in late["departures"]} == {"tomorrow"}
        first = late["departures"][0]["time"]
        assert first < "03:00"


def test_just_after_midnight_the_night_trains_still_come_first(tmp_path):
    """At 00:05 the 00:2x trains are next, not tomorrow morning's first trains."""
    with _db(tmp_path) as con:
        night = station_detail(con, "VDLR", datetime(2026, 9, 29, 0, 5), limit=3)
        times = [d["time"] for d in night["departures"]]
        assert times and all("00:05" <= t < "03:00" for t in times) and times == sorted(times)
        assert {d["day"] for d in night["departures"]} == {"today"}


def test_trains_after_midnight_count_as_the_end_of_the_day(tmp_path):
    """Vadala Road's last train is after midnight: it is the last train, not the first."""
    with _db(tmp_path) as con:
        detail = station_detail(con, "VDLR", MONDAY_7AM)
        first, last = detail["first_last"]
        assert first >= "03:00" and detail["trains_today"] > 0
        assert last < "03:00" or last > first
