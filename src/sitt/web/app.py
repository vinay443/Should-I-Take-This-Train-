"""The web app: a small JSON API over the recommender, and the page that uses it.

    uv run sitt-web                 http://127.0.0.1:8000, opens your browser

Endpoints (all JSON):

    GET  /api/status                what data is loaded, when it was last collected
    GET  /api/stations              every station in the timetable, in line order
    GET  /api/recommend?from=KYN&to=CSMT[&at=08:00][&date=2026-10-14][&train=08:12][&n=5]
    POST /api/collect               one live collection round, only when asked (never scheduled)
    GET  /api/patterns              delay by hour and direction, from real readings (/patterns)
    GET  /api/reports               the latest crowd reports (from the page or the bot)
    POST /api/reports               log how crowded a train was
    DELETE /api/reports/{id}        take back a report logged from the page in the last
                                    UNDO_MINUTES minutes (a mis-tap)

Also /manifest.webmanifest and /sw.js, so a phone can keep the page on its home screen and
open it when the PC can't be reached (see docs/web.md).

It reads the same database as the bot and `sitt-next` (SITT_DB_PATH). DuckDB lets one
process write at a time, so every request takes a short turn: requests in this app queue
behind one lock, and while another process (the bot, the collector) has the file the app
waits a few seconds and then answers 503 "busy, try again".
"""

import contextlib
import functools
import hashlib
import json
import logging
import re
import threading
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from html import escape as html_escape
from pathlib import Path

import duckdb
import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from sitt import commons as picked
from sitt import lines as mumbai_lines
from sitt import matching, next_cli, patterns
from sitt import photos as commons
from sitt import station_page as station_info
from sitt.bot.formatting import trip_tags
from sitt.bot.parsing import parse_time
from sitt.bot.schedule import ScheduleError, find_station
from sitt.bot.stations import directory_from
from sitt.config import load_health_settings, load_recommend_settings, load_settings
from sitt.db import DatabaseBusyError, open_with_retry
from sitt.ingest.live import mobond
from sitt.ingest.timetable import STATION_LIST_ORDER
from sitt.models.crowding import CROWD_LABELS
from sitt.recommend import LEVEL_TIMETABLE, Option, Recommendation, explain, recommend
from sitt.tz import IST
from sitt.web import art
from sitt.web.shell import rail

STATIC = Path(__file__).parent / "static"
log = logging.getLogger(__name__)

WEB_SOURCE = "web"  # crowd_reports.source for reports logged from the page
# A report logged from the page can be taken back for this long: long enough to notice a
# mis-tap, short enough that older reports (and the bot's) are never removed from here.
UNDO_MINUTES = 15
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class ReportIn(BaseModel):
    station: str = Field(min_length=1, max_length=60)
    departure: str = Field(min_length=3, max_length=8, description="HH:MM")
    service: str = Field(pattern="^(fast|slow)$")
    crowd: int = Field(ge=1, le=5)
    note: str | None = Field(default=None, max_length=500)
    # The line of the train it was logged from; without it, the station's home line.
    line: str | None = Field(default=None, pattern="^[a-z]{1,20}$")


def _clock(text: str | None, name: str) -> time | None:
    if not text:
        return None
    parsed = parse_time(text)
    if parsed is None:
        raise HTTPException(400, f"{name} must be a time like 08:12, not {text!r}.")
    return parsed


# How far from today a question may be about. The timetable repeats weekly, so more than this
# says nothing new, and far-off dates overflow date arithmetic.
MAX_DAYS_AWAY = 400


def _day(text: str | None, today: date) -> date | None:
    if not text:
        return None
    try:
        day = date.fromisoformat(text)
    except ValueError:
        raise HTTPException(400, f"date must look like 2026-10-14, not {text!r}.") from None
    if abs((day - today).days) > MAX_DAYS_AWAY:
        raise HTTPException(400, f"Pick a date within a year of today, not {text}.")
    return day


def _iso(moment: datetime) -> str:
    """Mumbai wall-clock time as ISO text (the recommender works in naive local time)."""
    return moment.replace(tzinfo=IST).isoformat(timespec="minutes")


def option_json(option: Option, asked: datetime) -> dict:
    trip = option.trip
    crowd = option.crowding
    return {
        "train_id": trip.train_id,
        "number": trip.number,
        "line": trip.line,
        "type": trip.train_type,
        "destination": trip.label,
        "direction": trip.direction,
        "departs": _iso(trip.departure),
        "arrives": _iso(trip.arrival),
        "predicted_departure": _iso(option.predicted_departure),
        "predicted_arrival": _iso(option.predicted_arrival),
        "departure_delay": round(option.departure_delay),
        "arrival_delay": round(option.arrival_delay),
        "margin": option.arrival_margin,
        "minutes": round(trip.duration.total_seconds() / 60),
        "other_day": trip.departure.date() != asked.date(),
        "cancelled": option.cancelled,
        "starts_here": option.starts_here,
        "cars": trip.car_count or 12,
        "ac": bool(trip.runs_ac),
        "ladies_special": bool(trip.is_ladies_special),
        "tags": trip_tags(trip),
        "crowding": None
        if crowd is None
        else {"score": crowd.score, "label": crowd.label, "reason": crowd.reason},
        "live": None
        if option.live is None
        else {
            "delay": round(option.live.delay_minutes),
            "at": _iso(option.live.observed_at),
            "station": option.live.station_code,
            "source": option.live.source,
        },
    }


def recommendation_json(rec: Recommendation, focus: int | None = None) -> dict:
    return {
        "origin": rec.origin,
        "destination": rec.destination,
        "asked_at": _iso(rec.asked_at),
        "reason": rec.reason,
        "rule": rec.rule,
        "choice": rec.choice,
        "focus": focus,
        "level": rec.level,
        "level_text": rec.level_text,
        "timetable_only": rec.level == LEVEL_TIMETABLE
        and not any(option.live for option in rec.options),
        "synthetic": rec.synthetic,
        "notes": rec.notes,
        "explanation": explain(rec),
        "options": [option_json(option, rec.asked_at) for option in rec.options],
        "change": None
        if rec.change is None
        else {
            # Station codes and the two trains' departures, so the page can ask each part.
            "from": rec.change.origin,
            "at": rec.change.change_at,
            "to": rec.change.destination,
            "first_departs": _iso(rec.change.first.departure),
            "second_departs": _iso(rec.change.second.departure),
        },
    }


def create_app(
    db_path: Path | str | None = None,
    model_dir: Path | str | None = None,
    data_dir: Path | str | None = None,
    now=None,
    collect=None,
    find_photos=None,
) -> FastAPI:
    """The app. `now`, `collect` and `find_photos` can be replaced in tests."""
    settings = load_settings()
    db = Path(db_path or settings.db_path)
    models = model_dir if model_dir is not None else settings.model_dir
    batches = Path(data_dir) if data_dir else db.parent
    clock = now or (lambda: datetime.now(IST))

    app = FastAPI(title="Should I take this train?", docs_url="/api/docs", redoc_url=None)

    # One connection at a time in this process: DuckDB refuses a read-write connection while
    # a read-only one to the same file is open in the same process, and the other way round.
    lock = threading.Lock()

    @contextlib.contextmanager
    def database(write: bool = False) -> Iterator[duckdb.DuckDBPyConnection]:
        if not db.exists():
            raise HTTPException(
                503, f"No database at {db}. Run `uv run sitt-init-db` and load a timetable."
            )
        with lock:
            try:
                con = open_with_retry(db, read_only=not write, attempts=4, wait_seconds=0.5)
            except DatabaseBusyError:
                raise HTTPException(
                    503,
                    "The database is busy (the bot or the collector is using it). "
                    "Try again in a moment.",
                ) from None
            try:
                yield con
            finally:
                con.close()

    def read():
        return database(write=False)

    @app.get("/api/status")
    def status() -> dict:
        if not db.exists():
            return {"database": False, "trains": 0, "stations": 0}
        with read() as con:
            trains, stations = con.execute(
                "SELECT (SELECT count(*) FROM trains), (SELECT count(*) FROM stations)"
            ).fetchone()
            real, synthetic = con.execute(
                "SELECT count(*) FILTER (source <> 'synthetic'), "
                "count(*) FILTER (source = 'synthetic') FROM observations"
            ).fetchone()
            # The invented sample timetable (tests/fixtures) numbers its trains 901xx.
            invented = con.execute(
                "SELECT count(*) FROM trains WHERE number LIKE '901%'"
            ).fetchone()[0]
            last = _last_collected(con) if real else None
            # Trains per line, the main line first.
            lines = con.execute(
                "SELECT line, count(*) FROM trains GROUP BY line ORDER BY line <> 'central', line"
            ).fetchall()
        return {
            "database": True,
            "trains": trains,
            "lines": [{"line": line, "trains": n} for line, n in lines],
            "stations": stations,
            "sample_timetable": bool(trains) and invented == trains,
            "observations": real,
            "synthetic_observations": synthetic,
            "last_collected": _iso(last) if last else None,
            "manual_collection": load_health_settings().cadence_minutes <= 0,
            "mobond_enabled": mobond.SOURCE in _enabled_sources(),
            "model": Path(models, "metadata.json").exists() if models else False,
        }

    @app.get("/api/stations")
    def stations() -> list[dict]:
        with read() as con:
            rows = con.execute(
                f"SELECT code, name, seq, line FROM stations {STATION_LIST_ORDER}"
            ).fetchall()
        tiles = {code: tile for code in {row[0] for row in rows} if (tile := tile_for(code))}
        return [
            {
                "code": code,
                "name": name,
                "seq": seq,
                "line": line,
                "photo": tiles.get(code, {}).get("url"),
                "photo_credit": tiles.get(code, {}).get("credit"),
                "photo_credit_info": tiles.get(code, {}).get("credit_info"),
            }
            for code, name, seq, line in rows
        ]

    @app.get("/api/lines")
    def lines_list() -> list[dict]:
        with read() as con:
            return mumbai_lines.line_summaries(con)

    @app.get("/api/lines/{key}")
    def line_page_data(key: str) -> dict:
        with read() as con:
            detail = mumbai_lines.line_detail(con, key)
        if detail is None:
            raise HTTPException(404, f"No Mumbai line called {key!r}.")
        return detail

    photos = batches / "photos"

    def photos_for(code: str) -> list[str]:
        """Photos you put in data/photos/<CODE>/ (jpg, png, webp, avif), sorted by name.

        `code` must be a station code from the database (letters and digits only), and the
        folder must really be inside data/photos: an address can never point anywhere else
        on the PC (no "..", no "C:\\...", no links)."""
        if not STATION_CODE.fullmatch(code):
            return []
        root = photos.resolve()
        folder = (photos / code).resolve()
        if folder.parent != root or not folder.is_dir():
            return []
        return sorted(
            f.name
            for f in folder.iterdir()
            if f.is_file() and not f.is_symlink() and f.suffix.lower() in PHOTO_TYPES
        )

    def station_code(code: str) -> str | None:
        """The station's code as the database has it, or None if there's no such station."""
        with read() as con:
            row = con.execute(
                "SELECT code FROM stations WHERE upper(code) = upper(?)", [code]
            ).fetchone()
        return row[0] if row else None

    @app.get("/api/stations/{code}")
    def station_data(code: str) -> dict:
        with read() as con:
            detail = station_info.station_detail(con, code, clock().replace(tzinfo=None))
        if detail is None:
            raise HTTPException(404, f"No station with the code {code!r}.")
        code = detail["code"]
        night = commons.is_night_hour(clock().hour)
        own = ordered_photos(code, night=night) if saved_photos_win(code) else []
        credits = photo_credits(code)
        # The city first: the platform scene's board would repeat the name in the title.
        drawn = [f"/art/station/{code}/{n}.svg?v={version}" for n in (1, 2, 0)]
        detail["drawn"] = drawn  # shown in place of a photo that won't load
        if own:  # photos saved on the PC (sitt-photos, or your own) come first
            detail.update(
                photos=True,
                slides=[f"/photos/{code}/{name}{stamp(code, name)}" for name in own],
                credits=[credits.get(name) for name in own],
                srcsets=[None] * len(own),
                tints=[False] * len(own),
            )
        elif (day := picked.photo(code, "day")) is not None:
            detail.update(photos=True, **commons_slides(day, picked.photo(code, "night"), night))
        else:
            detail.update(photos=False, slides=drawn, credits=[], srcsets=[], tints=[])
        return detail

    def commons_slides(day: dict, after_dark: dict | None, night: bool) -> dict:
        """The hand-picked Commons photos, the one that suits the time first. A station
        Commons has no night photo of shows its day photo with a night tint after dark."""
        if after_dark is None and night:
            pictures = [(day, True), (day, False)]
        elif after_dark is None:
            pictures = [(day, False)]
        else:
            pictures = (
                [(after_dark, False), (day, False)]
                if night
                else [(day, False), (after_dark, False)]
            )
        return {
            "slides": [p["url"] for p, _ in pictures],
            "srcsets": [p["srcset"] for p, _ in pictures],
            "credits": [p["credit"] for p, _ in pictures],
            "tints": [tint for _, tint in pictures],
        }

    def ordered_photos(code: str, night: bool) -> list[str]:
        """A station's photos, the one that suits the time of day first (night.jpg after
        dark, day.jpg otherwise), then the rest by name."""
        own = [name for name in photos_for(code) if name != "tile.jpg"]  # the list's copy
        first = "night.jpg" if night else "day.jpg"
        return sorted(own, key=lambda name: (name != first, name))

    def saved_photos_win(code: str) -> bool:
        """Whether the photos saved on the PC are shown rather than the hand-picked ones:
        yes for your own photos (no credits.json) and saved copies of the picks; no for
        photos an older sitt-photos found by searching, when the station now has a pick."""
        if not photos_for(code):
            return False
        credits = photo_credits(code)
        if not credits:
            return True
        searched = any(c.get("source", "search") == "search" for c in credits.values())
        return not (searched and picked.photo(code, "day") is not None)

    def tile_for(code: str) -> dict | None:
        """The small photo for the station list (tile.jpg, else its day photo) and its
        credit, or None for a station without photos."""
        own = photos_for(code) if saved_photos_win(code) else []
        name = next((n for n in ("tile.jpg", "day.jpg") if n in own), own[0] if own else None)
        if name is None:
            day = picked.photo(code, "day")
            if day is None:
                return None
            credit = day["credit"]
            return {
                "url": day["tile"],
                "credit": f"Photo: {credit['author']}, {credit['licence']}, Wikimedia Commons",
                "credit_info": credit,
            }
        credit = photo_credits(code).get(name) or {}
        line = ", ".join(x for x in (credit.get("author"), credit.get("licence")) if x)
        return {
            "url": f"/photos/{code}/{name}{stamp(code, name)}",
            "credit": f"Photo: {line}, Wikimedia Commons" if line else None,
            "credit_info": credit or None,
        }

    def photo_credits(code: str) -> dict:
        """Who took each photo and its licence, as sitt-photos saved them (credits.json)."""
        path = photos / code / "credits.json"
        if not photos_for(code) or not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def stamp(code: str, name: str) -> str:
        """?m=<modified time>, so a replaced photo is never served from an old copy."""
        try:
            return f"?m={int((photos / code / name).stat().st_mtime)}"
        except OSError:
            return ""

    photo_locks: dict[str, threading.Lock] = {}

    @app.post("/api/stations/{code}/photos")
    def station_find_photos(code: str) -> dict:
        """Look on Wikimedia Commons for a day and a night photo of this station (only when
        someone presses the button on its page)."""
        known = station_code(code) if STATION_CODE.fullmatch(code) else None
        if known is None:
            raise HTTPException(404, f"No station with the code {code!r}.")
        with read() as con:
            name = con.execute("SELECT name FROM stations WHERE code = ?", [known]).fetchone()[0]
        with photo_locks.setdefault(known, threading.Lock()):  # one search per station
            try:
                credits = (find_photos or _find_photos)(known, name, photos / known)
            except (httpx.HTTPError, commons.CommonsError) as error:
                logging.getLogger(__name__).warning("photo search failed: %s", error)
                message = "Couldn't reach Wikimedia Commons. Try again later."
                raise HTTPException(502, message) from error
            except OSError as error:
                logging.getLogger(__name__).warning("couldn't save photos: %s", error)
                message = f"Couldn't save the photos on the PC ({error.strerror or error})."
                raise HTTPException(500, message) from error
        kinds = sorted(c.get("kind", "") for c in credits.values())
        return {"found": kinds}

    @app.get("/photos/{code}/{name}", include_in_schema=False)
    def station_photo(code: str, name: str) -> FileResponse:
        known = station_code(code) if STATION_CODE.fullmatch(code) else None
        # Only files actually in a known station's own folder.
        if known is None or name not in photos_for(known):
            raise HTTPException(404, "No such photo.")
        return FileResponse(photos / known / name, headers={"Cache-Control": "max-age=86400"})

    @app.get("/art/station/{code}/{scene}.svg", include_in_schema=False)
    def station_art(code: str, scene: int) -> Response:
        if scene not in range(len(art.SCENES)):
            raise HTTPException(404, "No such picture.")
        with read() as con:
            row = con.execute(
                "SELECT code, name FROM stations WHERE upper(code) = upper(?)", [code]
            ).fetchone()
        if row is None:
            raise HTTPException(404, f"No station with the code {code!r}.")
        return Response(
            _station_svg(row[0], row[1], scene), media_type="image/svg+xml", headers=ART_CACHE
        )

    @app.get("/art/hero/{key}.svg", include_in_schema=False)
    def hero_art(key: str) -> Response:
        if key not in HERO_KEYS:
            raise HTTPException(404, "No such picture.")
        return Response(art.hero_scene(key), media_type="image/svg+xml", headers=ART_CACHE)

    @app.get("/api/recommend")
    def recommend_route(
        origin: str = Query(alias="from", min_length=1),
        destination: str = Query(alias="to", min_length=1),
        at: str | None = None,
        day: str | None = Query(default=None, alias="date"),
        train: str | None = None,
        n: int = Query(default=5, ge=1, le=12),
    ) -> dict:
        now_ = clock()
        asked = next_cli.asked_at(
            now_, _clock(at, "at"), _day(day, now_.date()), _clock(train, "train")
        )
        recommend_settings = replace(load_recommend_settings(), candidates=n)
        with read() as con:
            if not con.execute("SELECT count(*) FROM scheduled_stops").fetchone()[0]:
                raise HTTPException(503, "The timetable isn't loaded yet.")
            directory = directory_from(con)
            try:
                start = find_station(directory, origin)
                end = find_station(directory, destination)
            except ScheduleError as exc:
                raise HTTPException(400, str(exc)) from None
            if start == end:
                raise HTTPException(400, "Pick two different stations.")
            rec = recommend(con, start.code, end.code, asked, recommend_settings, model_dir=models)
        focus = None
        if train:
            focus = next_cli.find_train(rec, _clock(train, "train"))
            if focus is None:
                raise HTTPException(
                    404,
                    f"No train leaves {rec.origin} at {train} for {rec.destination}. "
                    f"Trains around then: {', '.join(o.name for o in rec.options) or 'none'}.",
                )
        return recommendation_json(rec, focus) | {
            "origin_code": start.code,
            "destination_code": end.code,
        }

    @app.post("/api/collect")
    def collect_now() -> dict:
        """One collection round, because the rider pressed the button. Never scheduled."""
        if not db.exists():
            raise HTTPException(503, f"No database at {db}.")
        run = collect or _collect
        with lock:  # the collector opens the database itself
            return {"message": run(db, batches)}

    @app.get("/api/patterns")
    def delay_patterns() -> dict:
        """How late trains have really been, by hour and direction (real readings only)."""
        with read() as con:
            data = patterns.delay_patterns(con)
            if data["runs"]:  # how far these readings are from a real delay model
                try:
                    data["model"] = patterns.model_progress(con)
                except Exception:  # an optional section: never let it break the page
                    log.exception("model progress for /api/patterns failed")
            return data

    @app.get("/api/reports")
    def reports(limit: int = Query(default=10, ge=1, le=50)) -> list[dict]:
        with read() as con:
            rows = con.execute(
                "SELECT id, epoch_us(reported_at), station_code, train_description, "
                "crowd_level, matched_train_id, source FROM crowd_reports "
                "ORDER BY reported_at DESC, id DESC LIMIT ?",
                [limit],
            ).fetchall()
        now = datetime.now(UTC)
        return [
            {
                "id": report_id,
                "reported_at": (_EPOCH + timedelta(microseconds=micros))
                .astimezone(IST)
                .isoformat(timespec="minutes"),
                "station": station,
                "train": train,
                "crowd": level,
                "crowd_label": CROWD_LABELS[level],
                "matched": matched is not None,
                "can_undo": _undoable(source, _EPOCH + timedelta(microseconds=micros), now),
            }
            for report_id, micros, station, train, level, matched, source in rows
        ]

    @app.delete("/api/reports/{report_id}", status_code=204)
    def undo_report(report_id: int) -> Response:
        """Take back a report just logged from the page; nothing else can be removed here."""
        with database(write=True) as con:
            row = con.execute(
                "SELECT source, epoch_us(reported_at) FROM crowd_reports WHERE id = ?",
                [report_id],
            ).fetchone()
            if row is None:
                raise HTTPException(404, "No such report: it may have been taken back already.")
            source, micros = row
            if not _undoable(source, _EPOCH + timedelta(microseconds=micros), datetime.now(UTC)):
                raise HTTPException(
                    409,
                    f"Only a report logged from this page in the last {UNDO_MINUTES} minutes "
                    "can be taken back.",
                )
            con.execute("DELETE FROM crowd_reports WHERE id = ?", [report_id])
        return Response(status_code=204)

    @app.post("/api/reports", status_code=201)
    def log_report(report: ReportIn) -> dict:
        departure = _clock(report.departure, "departure")
        with read() as con:
            try:
                station = find_station(directory_from(con), report.station)
            except ScheduleError as exc:
                raise HTTPException(400, str(exc)) from None
            if (
                report.line is not None
                and not con.execute(
                    "SELECT count(*) FROM scheduled_stops s JOIN trains t USING (train_id) "
                    "WHERE s.station_code = ? AND t.line = ?",
                    [station.code, report.line],
                ).fetchone()[0]
            ):
                raise HTTPException(400, f"No {report.line} line train calls at {station.name}.")
        description = f"{departure:%H:%M} {report.service} from {station.code}"
        with database(write=True) as con:
            (report_id,) = con.execute(
                "INSERT INTO crowd_reports "
                "(reported_at, station_code, train_description, crowd_level, source, note, line) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id",
                [
                    datetime.now(UTC),
                    station.code,
                    description,
                    report.crowd,
                    WEB_SOURCE,
                    report.note,
                    report.line,
                ],
            ).fetchone()
        matched = None
        try:
            with database(write=True) as con:
                result = matching.match_stored(con, report_id, matching.AUTO, settings.match)
            if result is not None and result.train is not None:
                matched = result.train.describe()
        except Exception:  # the report is saved either way; sitt-match-logs can redo this
            matched = None
        return {
            "id": report_id,
            "train": description,
            "crowd_label": CROWD_LABELS[report.crowd],
            "matched": matched,
        }

    @app.exception_handler(HTTPException)
    async def http_error(request, exc: HTTPException):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc: RequestValidationError):
        problems = []
        for error in exc.errors():
            field = ".".join(
                str(part) for part in error.get("loc", ()) if part not in ("body", "query")
            )
            problems.append(f"{field or 'request'}: {error.get('msg', 'invalid')}")
        return JSONResponse({"error": "; ".join(problems) + "."}, status_code=422)

    # Worked out once, when the app starts: restart it after changing the page.
    version = static_version()
    pages = {path: page_html(name, version, path) for path, name in PAGE_FILES.items()}
    station_html = page_html("stations.html", version, "/stations/")

    def page(path: str) -> HTMLResponse:
        return HTMLResponse(pages[path], headers={"Cache-Control": "no-cache"})

    @app.get("/", include_in_schema=False)
    def index() -> HTMLResponse:
        return page("/")

    @app.get("/patterns", include_in_schema=False)
    def patterns_page() -> HTMLResponse:
        return page("/patterns")

    @app.get("/lines", include_in_schema=False)
    def lines_page() -> HTMLResponse:
        return page("/lines")

    @app.get("/lines/{key}", include_in_schema=False)
    def line_page(key: str) -> HTMLResponse:
        if f"/lines/{key}" not in pages:
            raise HTTPException(404, f"No Mumbai line called {key!r}.")
        return page(f"/lines/{key}")

    @app.get("/stations", include_in_schema=False)
    def stations_page() -> HTMLResponse:
        return page("/stations")

    @app.get("/stations/{code}", include_in_schema=False)
    def station_page(code: str) -> HTMLResponse:
        # One page for every station: its script reads the code from the address.
        return HTMLResponse(station_html, headers={"Cache-Control": "no-cache"})

    @app.get("/metro", include_in_schema=False)
    def metro_page() -> HTMLResponse:
        return page("/metro")

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest() -> FileResponse:
        return FileResponse(
            STATIC / "manifest.webmanifest",
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    # The service worker must be served from the root to look after the whole page.
    worker = service_worker(version)

    @app.get("/sw.js", include_in_schema=False)
    def sw() -> Response:
        return Response(worker, media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


# Pages the service worker keeps, and the styles and scripts they load. The pages load
# these with ?v=<version>, so a new version of the page never runs an old cached script.
PAGE_FILES = {
    "/": "index.html",
    "/patterns": "patterns.html",
    "/lines": "lines.html",
    **{f"/lines/{line.key}": "lines.html" for line in mumbai_lines.LINES},
    "/stations": "stations.html",
    "/metro": "metro.html",
}
STATION_CODE = re.compile(r"[A-Za-z0-9]{1,8}")
PHOTO_TYPES = {".jpg", ".jpeg", ".png", ".webp", ".avif"}
HERO_KEYS = ("trip", "stations", "patterns", "lines", "metro")  # a header picture per page
# Pictures are drawn from code and fixed for a version: browsers may keep them a day.
ART_CACHE = {"Cache-Control": "public, max-age=86400"}


def _find_photos(code: str, name: str, folder: Path) -> dict:
    with commons.make_client() as client:
        return commons.fetch_station(client, code, name, folder)


@functools.lru_cache(maxsize=256)
def _station_svg(code: str, name: str, scene: int) -> str:
    return art.station_scene(code, name, scene)


SHELL_PAGES = tuple(PAGE_FILES)
VERSIONED = (
    "/static/styles.css",
    "/static/app.js",
    "/static/patterns.js",
    "/static/lines.js",
    "/static/stations.js",
    *(f"/art/hero/{key}.svg" for key in HERO_KEYS),
)


def _undoable(source: str, reported_at: datetime, now: datetime) -> bool:
    """Whether a report can be taken back from the page: logged there, minutes ago."""
    return source == WEB_SOURCE and timedelta(0) <= now - reported_at <= timedelta(
        minutes=UNDO_MINUTES
    )


def static_version() -> str:
    """A hash of every static file and the navigation: it changes whenever any part of the
    page does."""
    digest = hashlib.sha256()
    for path in sorted(STATIC.rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(STATIC).as_posix().encode())
            digest.update(path.read_bytes())
    # The navigation written into every page comes from code, not a static file: renaming
    # or recolouring a line must still give phones a new worker and fresh pages.
    digest.update(rail("/").encode())
    digest.update(Path(art.__file__).read_bytes())  # the pictures are drawn by code too
    return digest.hexdigest()[:12]


def page_html(name: str, version: str, path: str = "/") -> str:
    """A page with its styles and scripts linked as `?v=<version>` and the app's navigation
    (marked for `path`) written in at its `<!--rail-->` marker."""
    html = (STATIC / name).read_text("utf-8").replace("<!--rail-->", rail(path))
    for url in VERSIONED:
        html = html.replace(f'"{url}"', f'"{url}?v={version}"')
    html = HERO_IMG.sub(lambda m: _hero_photo(m.group(1), version), html)
    return html.replace("__VERSION__", version)


HERO_IMG = re.compile(r'<img class="hero-art" src="/art/hero/(\w+)\.svg\?v=[^"]*"[^>]*>')


def _hero_photo(key: str, version: str) -> str:
    """A page header's real photo, with its credit; the drawn scene stays as the stand-in
    when the photo can't load (offline: the drawing is kept with the page)."""
    drawn = f"/art/hero/{key}.svg?v={version}"
    photo = picked.hero(key)
    if photo is None:
        return f'<img class="hero-art" src="{drawn}" alt="" decoding="async">'
    credit = photo["credit"]
    esc = html_escape
    return (
        f'<img class="hero-art" src="{esc(photo["url"])}" srcset="{esc(photo["srcset"])}" '
        'referrerpolicy="no-referrer" '
        f'sizes="100vw" alt="" decoding="async" data-drawn="{drawn}" '
        "onerror=\"this.onerror=null;this.removeAttribute('srcset');this.src=this.dataset.drawn;"
        "this.parentElement.querySelector('.hero-credit')?.remove()\">"
        f'<p class="hero-credit">Photo: {esc(credit["author"])}, '
        f'<a href="{esc(credit["licence_url"])}" rel="noopener" target="_blank">'
        f"{esc(credit['licence'])}</a>, "
        f'<a href="{esc(credit["page"])}" rel="noopener" target="_blank">Wikimedia Commons</a></p>'
    )


def shell_files(version: str = "") -> list[str]:
    """What the service worker keeps so the page opens without the app: the pages, their
    styles and scripts (as the versioned URLs the pages use), fonts, manifest and icons."""
    suffix = f"?v={version}" if version else ""
    urls = [*SHELL_PAGES, "/manifest.webmanifest", *(url + suffix for url in VERSIONED)]
    for folder in ("fonts", "icons"):
        for path in sorted((STATIC / folder).iterdir()):
            if path.suffix in (".woff2", ".png"):
                urls.append(f"/static/{folder}/{path.name}")
    return urls


def service_worker(version: str | None = None) -> str:
    """sw.js with its cache version (so any change to the page makes phones fetch the new
    one), the pages it keeps and the list of files to keep."""
    version = version or static_version()
    source = (STATIC / "sw.js").read_text("utf-8")
    return (
        source.replace("__VERSION__", version)
        .replace("__PAGES__", json.dumps(list(SHELL_PAGES)))
        .replace("__SHELL__", json.dumps(shell_files(version)))
    )


def _last_collected(con: duckdb.DuckDBPyConnection) -> datetime | None:
    """The newest real reading or collector run, in Mumbai time (naive)."""
    from sitt.models.features import IST_OFFSET_MS

    (reading,) = con.execute(
        f"SELECT max(make_timestamp((epoch_ms(observed_at) + {IST_OFFSET_MS}) * 1000)) "
        "FROM observations WHERE source <> 'synthetic'"
    ).fetchone()
    has_runs = con.execute(
        "SELECT count(*) FROM information_schema.tables WHERE table_name = 'collector_runs'"
    ).fetchone()[0]
    run = None
    if has_runs:
        (run,) = con.execute(
            f"SELECT max(make_timestamp((epoch_ms(started_at) + {IST_OFFSET_MS}) * 1000)) "
            "FROM collector_runs"
        ).fetchone()
    found = [moment for moment in (reading, run) if moment is not None]
    return max(found) if found else None


def _enabled_sources() -> list[str]:
    from sitt.ingest.live import local

    return local.enabled_sources()


def _collect(db: Path, data_dir: Path) -> str:
    from sitt.ingest.live import local

    return local.collect_now(db, data_dir)
