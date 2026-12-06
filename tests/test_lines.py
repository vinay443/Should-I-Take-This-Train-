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


def _codes(segment):
    return [s["code"] for s in segment["stations"]]


def test_track_forks_where_the_trains_do(tmp_path):
    """Real Harbour trains: one trunk from CSMT to Vadala Road, then Panvel and Goregaon."""
    with init_db(tmp_path / "t.duckdb") as con:
        load_timetable(con, read_timetable(harbour_csv(tmp_path), line="harbour"))
        track = line_detail(con, "harbour")["track"]
        assert _codes(track)[0] == "CSMT" and _codes(track)[-1] == "VDLR"
        ends = {_codes(b)[-1] for b in track["branches"]}
        assert ends == {"PNVL", "GMN"}
        # Every loaded station of the line is drawn exactly once.
        drawn = []

        def walk(segment):
            drawn.extend(_codes(segment))
            for branch in segment["branches"]:
                walk(branch)

        walk(track)
        loaded = [
            code
            for (code,) in con.execute(
                "SELECT code FROM station_lines WHERE line = 'harbour'"
            ).fetchall()
        ]
        assert sorted(drawn) == sorted(loaded)
        assert line_detail(con, "western")["track"] is None


def test_fast_trains_skipping_stations_dont_draw_shortcuts(tmp_path):
    """A fast train A-C-E links stations two apart; the slow A-B-C-D-E keeps the order."""
    with init_db(tmp_path / "t.duckdb") as con:
        for seq, code in enumerate("ABCDE", start=1):
            con.execute("INSERT INTO stations VALUES (?, ?, 'western', ?)", [code, code, seq])
            con.execute("INSERT INTO station_lines VALUES (?, 'western', ?)", [code, seq])
        trains = (("s1", "slow", "ABCDE"), ("f1", "fast", "ACE"), ("u1", "fast", "EA"))
        for train, kind, stops in trains:
            con.execute(
                "INSERT INTO trains (train_id, label, train_type, line, direction) "
                "VALUES (?, ?, ?, 'western', 'down')",
                [train, train, kind],
            )
            for i, code in enumerate(stops):
                con.execute(
                    "INSERT INTO scheduled_stops (train_id, station_code, stop_seq) "
                    "VALUES (?, ?, ?)",
                    [train, code, i],
                )
        track = line_detail(con, "western")["track"]
        assert _codes(track) == list("ABCDE") and track["branches"] == []


def test_trains_that_dont_join_up_fall_back_to_the_station_list(tmp_path):
    """Only CSMT-end and far-end trains loaded: no single line to draw, so no track (the
    page then lists the stations) rather than a track missing half of them."""
    with init_db(tmp_path / "t.duckdb") as con:
        for seq, code in enumerate("ABCDE", start=1):
            con.execute("INSERT INTO stations VALUES (?, ?, 'western', ?)", [code, code, seq])
            con.execute("INSERT INTO station_lines VALUES (?, 'western', ?)", [code, seq])
        for train, stops in (("t1", "AB"), ("t2", "CDE")):
            con.execute(
                "INSERT INTO trains (train_id, label, train_type, line, direction) "
                "VALUES (?, ?, 'slow', 'western', 'down')",
                [train, train],
            )
            for i, code in enumerate(stops):
                con.execute(
                    "INSERT INTO scheduled_stops (train_id, station_code, stop_seq) "
                    "VALUES (?, ?, ?)",
                    [train, code, i],
                )
        detail = line_detail(con, "western")
        assert detail["track"] is None and len(detail["station_list"]) == 5
