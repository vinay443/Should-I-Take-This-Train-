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
        "track": line_track(con, key),
    }


def line_track(con: duckdb.DuckDBPyConnection, key: str) -> dict | None:
    """The line's shape as its trains run it: a trunk from the city end and, where trains
    split off (Harbour at Vadala Road, Central at Kalyan), a branch for each way they go.

    `{"stations": [{code, name}, ...], "branches": [<same shape>, ...]}`: a segment's
    stations in order, then the segments that leave from its last station. None when no
    trains of the line are loaded, or when they don't join up into one line.

    Worked out from the trains' stops: two stations are neighbours if some train calls at
    one straight after the other. A fast train that skips stations links stations further
    apart, so those links are dropped where the stations are already joined another way,
    longest first (so a real loop, if a line ever had one, still stays connected).
    """
    rows = con.execute(
        "SELECT list(ss.station_code ORDER BY ss.stop_seq) FROM scheduled_stops ss "
        "JOIN trains t USING (train_id) WHERE t.line = ? GROUP BY ss.train_id",
        [key],
    ).fetchall()
    if not rows:
        return None
    seq = dict(con.execute("SELECT code, seq FROM station_lines WHERE line = ?", [key]).fetchall())
    names = dict(con.execute("SELECT code, name FROM stations").fetchall())
    big = max(seq.values(), default=0) + 1

    def place(code: str) -> int:
        return seq.get(code, big)

    adjacent: dict[str, set[str]] = {}
    for (stops,) in rows:
        for a, b in zip(stops, stops[1:], strict=False):
            if a != b:
                adjacent.setdefault(a, set()).add(b)
                adjacent.setdefault(b, set()).add(a)

    def joined_without(a: str, b: str) -> bool:
        """Whether a and b are connected once their direct link is ignored."""
        seen, todo = {a}, [a]
        while todo:
            here = todo.pop()
            for there in adjacent[here]:
                if (here, there) in ((a, b), (b, a)) or there in seen:
                    continue
                if there == b:
                    return True
                seen.add(there)
                todo.append(there)
        return False

    edges = {tuple(sorted((a, b))) for a, near in adjacent.items() for b in near}
    for a, b in sorted(edges, key=lambda e: (-abs(place(e[0]) - place(e[1])), e)):
        if joined_without(a, b):
            adjacent[a].discard(b)
            adjacent[b].discard(a)

    if not adjacent:
        return None
    root = min(adjacent, key=lambda code: (place(code), code))
    visited = {root}

    def station(code: str) -> dict:
        return {"code": code, "name": names.get(code, code)}

    def segment(start: str) -> dict:
        codes = [start]
        while True:
            onward = sorted(
                (c for c in adjacent[codes[-1]] if c not in visited), key=lambda c: (place(c), c)
            )
            visited.update(onward)
            if len(onward) != 1:
                return {
                    "stations": [station(c) for c in codes],
                    "branches": [segment(c) for c in onward],
                }
            codes.append(onward[0])

    track = segment(root)
    # Trains that don't join up (only part of a line loaded) can't be drawn as one line:
    # None, so the page falls back to the plain station list rather than drop stations.
    return track if visited == set(adjacent) else None
