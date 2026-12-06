"""The "Local railways" facts and what the database knows about each line."""

from conftest import SAMPLE_CSV, harbour_csv

from sitt.db import init_db
from sitt.ingest.timetable import load_timetable, read_timetable
from sitt.lines import BY_KEY, LINES, line_detail, line_summaries


def test_every_mumbai_suburban_line_is_listed_once():
    keys = [line.key for line in LINES]
    assert len(keys) == len(set(keys))
    assert {"central", "western", "harbour", "transharbour", "port", "vasai_diva"} == set(keys)
    # Keys are what the timetable loader writes in trains.line, and go into URLs.
    assert all(key.replace("_", "").isalnum() and key.islower() for key in keys)


def test_summaries_count_what_is_loaded_and_mark_the_rest(tmp_path):
    with init_db(tmp_path / "t.duckdb") as con:
        empty = line_summaries(con)
        assert [s["key"] for s in empty] == [line.key for line in LINES]
        assert not any(s["loaded"] or s["trains"] or s["stations"] for s in empty)

        load_timetable(con, read_timetable(SAMPLE_CSV))
        load_timetable(con, read_timetable(harbour_csv(tmp_path), line="harbour"))
        by_key = {s["key"]: s for s in line_summaries(con)}
        trains = dict(con.execute("SELECT line, count(*) FROM trains GROUP BY line").fetchall())
        assert by_key["central"]["trains"] == trains["central"] > 0
        assert by_key["harbour"]["trains"] == trains["harbour"] > 0
        assert by_key["central"]["loaded"] and by_key["harbour"]["loaded"]
        assert not by_key["western"]["loaded"] and by_key["western"]["stations"] == 0


def test_detail_lists_stations_in_line_order(tmp_path):
    with init_db(tmp_path / "t.duckdb") as con:
        load_timetable(con, read_timetable(harbour_csv(tmp_path), line="harbour"))
        detail = line_detail(con, "harbour")
        seqs = con.execute(
            "SELECT code FROM station_lines WHERE line = 'harbour' ORDER BY seq"
        ).fetchall()
        assert [s["code"] for s in detail["station_list"]] == [code for (code,) in seqs]
        assert detail["fast"] + detail["slow"] == detail["trains"]
        assert detail["name"] == BY_KEY["harbour"].name

        assert line_detail(con, "western")["station_list"] == []
        assert line_detail(con, "nowhere") is None
