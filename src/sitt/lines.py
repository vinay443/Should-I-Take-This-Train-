"""Mumbai's suburban lines: the fixed facts the web app shows on its "Local railways" pages,
and what the database knows about each one.

`key` is the value the timetable loader writes in `trains.line` and `station_lines.line`, so a
line counts as loaded as soon as its trains are in the database. Lines without a timetable
are still listed, so the page says plainly what is and isn't covered yet.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import duckdb


@dataclass(frozen=True)
class Line:
    key: str
    name: str
    route: str  # end to end, in the order the railway lists it
    railway: str  # the zone that runs it
    colour: str  # used for the dot and accent on the line pages


LINES: tuple[Line, ...] = (
    Line("central", "Central line", "CSMT to Kasara and Khopoli", "Central Railway", "#ff5fa8"),
    Line("western", "Western line", "Churchgate to Dahanu Road", "Western Railway", "#ff8a5b"),
    Line("harbour", "Harbour line", "CSMT to Panvel and Goregaon", "Central Railway", "#5fd4f4"),
    Line(
        "transharbour",
        "Trans-Harbour line",
        "Thane to Panvel and Vashi",
        "Central Railway",
        "#a98bff",
    ),
    Line("port", "Port line", "Nerul and Belapur to Uran", "Central Railway", "#ffc46b"),
    Line(
        "vasai_diva",
        "Vasai Road–Diva line",
        "Vasai Road to Diva and Panvel",
        "Central Railway",
        "#8be3a8",
    ),
)
BY_KEY = {line.key: line for line in LINES}


def line_summaries(con: duckdb.DuckDBPyConnection) -> list[dict]:
    """Every line, with how many trains and stations of it are loaded (0 when none)."""
    trains = dict(con.execute("SELECT line, count(*) FROM trains GROUP BY line").fetchall())
    stations = dict(
        con.execute("SELECT line, count(*) FROM station_lines GROUP BY line").fetchall()
    )
    return [
        {
            **asdict(line),
            "trains": trains.get(line.key, 0),
            "stations": stations.get(line.key, 0),
            "loaded": trains.get(line.key, 0) > 0,
        }
        for line in LINES
    ]


def line_detail(con: duckdb.DuckDBPyConnection, key: str) -> dict | None:
    """One line's summary plus its loaded stations in order from the city end, and its fast
    and slow train counts. None for a key that isn't a Mumbai line."""
    if key not in BY_KEY:
        return None
    summary = next(s for s in line_summaries(con) if s["key"] == key)
    stations = con.execute(
        "SELECT sl.code, s.name FROM station_lines sl JOIN stations s USING (code) "
        "WHERE sl.line = ? ORDER BY sl.seq, s.name",
        [key],
    ).fetchall()
    kinds = dict(
        con.execute(
            "SELECT train_type, count(*) FROM trains WHERE line = ? GROUP BY train_type", [key]
        ).fetchall()
    )
    return {
        **summary,
        "fast": kinds.get("fast", 0),
        "slow": kinds.get("slow", 0),
        "station_list": [{"code": code, "name": name} for code, name in stations],
    }
