"""What a station's page shows: its lines, how busy its timetable is, and the next trains
leaving it, from the loaded timetable (scheduled times; live running is on the Trip page)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import duckdb

from sitt.holidays import is_sunday_schedule
from sitt.lines import BY_KEY


def _weekday(day: date) -> int:
    """Index into a Monday-to-Sunday running-days mask; holidays run the Sunday timetable."""
    return 6 if is_sunday_schedule(day) else day.weekday()


def station_detail(
    con: duckdb.DuckDBPyConnection, code: str, now: datetime, limit: int = 8
) -> dict | None:
    """A station's facts and its next `limit` departures from `now` (Mumbai time, naive or
    aware). Departures run on into tomorrow morning when today's last train has gone.
    None for an unknown station code."""
    row = con.execute(
        "SELECT code, name FROM stations WHERE upper(code) = upper(?)", [code]
    ).fetchone()
    if row is None:
        return None
    code, name = row
    lines = [
        {
            "key": key,
            "name": BY_KEY[key].name if key in BY_KEY else key.replace("_", " ").title(),
            "colour": BY_KEY[key].colour if key in BY_KEY else "#b3aad6",
        }
        for (key,) in con.execute(
            "SELECT line FROM station_lines WHERE code = ? ORDER BY line", [code]
        ).fetchall()
    ]
    # Every train that leaves from here (not the ones that end here), with where it's going.
    rows = con.execute(
        """
        WITH here AS (
            SELECT train_id, stop_seq,
                   coalesce(scheduled_departure, scheduled_arrival) AS leaves,
                   days_of_operation
            FROM scheduled_stops WHERE station_code = ?
        ), last_stop AS (
            SELECT train_id, arg_max(station_code, stop_seq) AS code, max(stop_seq) AS seq
            FROM scheduled_stops GROUP BY train_id
        )
        SELECT h.leaves, h.days_of_operation, t.label, t.train_type, t.line, s.name
        FROM here h
        JOIN trains t USING (train_id)
        JOIN last_stop l USING (train_id)
        JOIN stations s ON s.code = l.code
        WHERE l.seq > h.stop_seq AND h.leaves IS NOT NULL
        ORDER BY h.leaves, t.label
        """,
        [code],
    ).fetchall()

    # A train at 00:10 is the last of the night, not the first of the morning.
    rows.sort(key=lambda r: (r[0].hour < 3, r[0], r[2]))
    today = now.date()
    running_today = [r for r in rows if r[1][_weekday(today)] == "Y"]
    departures = []
    for day, label in ((today, "today"), (today + timedelta(days=1), "tomorrow")):
        weekday = _weekday(day)
        for leaves, days, train, kind, line, toward in rows:
            after_midnight = leaves.hour < 3
            if days[weekday] != "Y":
                continue
            if label == "today" and leaves < now.time() and not (after_midnight and now.hour >= 3):
                continue
            if label == "tomorrow" and after_midnight:
                continue  # tomorrow's late-night trains are a day away
            departures.append(
                {
                    "time": leaves.strftime("%H:%M"),
                    "day": label,
                    "train": train,
                    "type": kind,
                    "line": line,
                    "toward": toward,
                }
            )
            if len(departures) == limit:
                break
        if len(departures) == limit:
            break
    first_last = (
        (running_today[0][0].strftime("%H:%M"), running_today[-1][0].strftime("%H:%M"))
        if running_today
        else None
    )
    return {
        "code": code,
        "name": name,
        "lines": lines,
        "trains_today": len(running_today),
        "first_last": first_last,
        "departures": departures,
    }
