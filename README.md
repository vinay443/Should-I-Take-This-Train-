# Should I Take This Train?

Helps you decide whether to board the Mumbai local in front of you or wait for the next one.
The first target is the Central line around Kalyan.

**Status: finished (v1.0, December 2026).** Everything planned works on real data; what is
left needs outside data rather than code ([Status](#status)).

**The easiest way to use it is the web app:** `uv run sitt-web` opens a page in your browser
where you pick a trip, see which train to take with its predicted delay and crowding, check
live status on demand, log how crowded your train was, and see how late trains have really
been by hour (**Delay patterns**). It can go on your phone's home
screen and still shows the last answer if the PC drops off ([`docs/web.md`](docs/web.md)).

Ask the Telegram bot `/next KYN CSMT` and it answers along the lines of:

> Take the 08:12 fast: arrives 08:58 ±4 min, likely packed, but the next best (08:27 fast)
> arrives 15 min later.

## Try it in two minutes

With [uv](https://docs.astral.sh/uv/) installed, from a fresh clone, and using the small
**invented** sample timetable (no downloads, no accounts):

```bash
uv sync
uv run sitt-init-db
uv run python -m sitt.ingest.timetable tests/fixtures/sample_timetable.csv
uv run sitt-next KYN CSMT --at 07:00
```

You get a recommendation and a table of the next trains:

```
Kalyan -> Chhatrapati Shivaji Maharaj Terminus, asked at 07:00 on Tue 13 Oct 2026

Wait for the 07:12 fast: arrives 08:19, earliest arrival, likely seats free.

   Leaves     Train         Arrives  Leaving  Crowding        Tags
   07:03      slow to CSMT  08:24    on time  2/5 seats free
>  07:12      fast to CSMT  08:19    on time  2/5 seats free
   ...
```

Then open the web app on the same data:

```bash
uv run sitt-web
```

(Its **Delay patterns** page, and `uv run sitt-patterns`, stay empty until real readings
have been collected: the sample timetable comes with none.)

Or try `--why`, `--train 07:12`, or another pair such as `Kalyan Thane` on the command line. For real trains,
load the official timetable instead ([Load the timetable](#load-the-timetable)), and add
`--collect` to fetch live running status once before answering.

## What is real and what is synthetic

Read this before trusting any number the project shows you.

| Part | Status |
| --- | --- |
| **Timetable** | **Real.** Converted from Central Railway's official timetable PDFs: 895 main-line trains, with AC, 15-car and ladies' special markers, and optionally the Harbour line's 312 DOWN trains (w.e.f. 1 May 2026; its UP PDF isn't in the project yet). The base edition is from October 2024, with the AC supplement of 16 April 2025 and the 15-car supplement of 15 August 2026 applied. **Not yet included:** the 12 services Central Railway converted to AC from 29 June 2026 (Monday to Saturday). Central Railway's timetable page still lists the April 2025 AC supplement as the latest (checked 13 October 2026), so they show as non-AC until a newer one is published. |
| **Live observations** | **Real, and very few.** Collected from NTES on one PC on 5–6 October 2026; since then only when someone presses **Check live first** or runs `sitt-collect` (16 and 17 October so far: 2,631 readings in all; nothing collects in the background). NTES reports locals beyond Kalyan and long-distance trains, not CSMT–Kalyan locals. m-Indicator (Mobond) is switched off: no permission yet. |
| **Delay data used for development** | **Synthetic.** Invented by a generator from guesses about how delays behave. |
| **Delay model and its accuracy figures** | **Trained and tested on that synthetic data.** They show the pipeline works. They say nothing about real trains, and such a model is not used for recommendations. A real model is trained only once there is enough real data (`sitt-retrain`), and used only at the stations it was trained on. |
| **Crowding** | **A rule-of-thumb estimate**, not a measurement and not a trained model. It is adjusted by your own crowd reports as you log them. |
| **Crowd reports** | **Real**, whatever you log through the bot. Each is matched to a scheduled train where that can be done with confidence. |
| **Megablocks** | **Real but partial.** Only the date and line can be fetched; the section and times are entered by hand. |
| **`/next` and `sitt-next` today** | **Timetable times**, or the typical past delay where a few real readings exist, overridden by a **live reading** for any train read in the last 30 minutes, and the crowding estimate. Every reply says which. With no train between two stations it says why, and between the main and Harbour lines names the quickest journey with one change, by the timetable. |

Everything synthetic is labelled where it appears: `source = 'synthetic'` in the data, a
banner in the dashboard, and a line in any bot reply that uses it. Once real observations
have been collected, the same commands run on them with no code changes.

## Setup

Requires [uv](https://docs.astral.sh/uv/). uv installs Python 3.12 for you if needed.

```bash
uv sync
```

```bash
cp .env.example .env
```

```bash
uv run sitt-init-db
```

This creates the DuckDB database at `data/sitt.duckdb`, or wherever `SITT_DB_PATH` points.
The schema, with a comment on each table, is in
[`src/sitt/db/schema.sql`](src/sitt/db/schema.sql). Applying it again to an existing database
is safe.

## Load the timetable

**The short way.** Put the PDFs (below) in one folder and run:

```bash
uv run sitt-timetable-reload path/to/folder
```

It finds them by their contents, whatever they're called, makes a copy of the database
first (`data/sitt-before-reload-<time>.duckdb`), converts and loads the main line, and the
Harbour line too if its PDF is there. Readings and crowd reports are kept. Stop `sitt-web`
first: it won't change a database that is in use. `--dry-run` only lists what it found.

**Step by step.** Download four PDFs from Central Railway. Their URLs are at the top of
[`src/sitt/ingest/cr_pdf.py`](src/sitt/ingest/cr_pdf.py): the main-line DOWN and UP
timetables, and the AC and 15-car supplements. Then convert them to the project's CSV format
([`docs/timetable-format.md`](docs/timetable-format.md)):

```bash
uv run python -m sitt.ingest.cr_pdf dn.pdf up.pdf --ac-supplement ac.pdf --15-car-supplement cars.pdf -o central.csv
```

The converter prints one line for every train a supplement changed, added or couldn't be
applied to. Load the result, replacing any earlier timetable for the line:

```bash
uv run python -m sitt.ingest.timetable central.csv --replace
```

**Harbour line (optional, DOWN direction only for now).** Convert Central Railway's Harbour
DOWN PDF (`DN HB REVISED PTT WEF 01.05.2026.pdf`, same page) and load it as its own line:

```bash
uv run python -m sitt.ingest.cr_pdf "DN HB REVISED PTT WEF 01.05.2026.pdf" --line harbour --edition 2026-05-01 -o harbour.csv
uv run python -m sitt.ingest.timetable harbour.csv --line harbour --replace
```

Routes like CSMT → Panvel or Kurla → Vashi then answer in the web app and `sitt-next`, at
timetable level (there are no live Harbour readings). The main line's answers don't change:
stations on both lines (CSMT, Masjid, Sandhurst Road, Kurla) keep their main line places.
Trains back towards CSMT need the Harbour UP PDF, which isn't in the project yet (this
cloud workspace can't download from Central Railway's site). Until it is, the app says so
when a trip needs them, and doesn't suggest journeys that would.

To try things without the PDFs, load the small invented sample instead:

```bash
uv run python -m sitt.ingest.timetable tests/fixtures/sample_timetable.csv
```

## The web app

```bash
uv run sitt-web
```

Opens <http://127.0.0.1:8000>: trip picker, the recommended train on an indicator-style
board, the next trains with predicted delay and crowding, "Check live first", crowd logging
and saved routes, plus **Stations** (a page per station with its next trains, its name over a slideshow of
real photos from Wikimedia Commons, day and night, fetched with `uv run sitt-photos`), Delay patterns, **Local railways** (every Mumbai suburban line and
whether its timetable is loaded) and a Metro tab that is a placeholder for now. A sidebar on
wide screens, a tab bar on phones, light and dark. It works offline and runs until you press
Ctrl+C. Details and the JSON API:
[`docs/web.md`](docs/web.md).

## Ask from the command line

No Telegram needed. `sitt-next` runs the same recommender as the bot's `/next`:

```bash
uv run sitt-next KYN CSMT
```

| Option | What it does |
| --- | --- |
| `--at 08:00` | Ask as if it were 08:00 (today, or the day given with `--date`) |
| `--date 2026-10-13` | Ask about another day |
| `--train 08:12` | Focus on the train leaving at 08:12: its predicted delay, crowding, and whether to take it |
| `--why` | The full explanation, as `/why` gives it |
| `-n 8` | Compare 8 trains instead of 5 |
| `--db path` | Use another database than `SITT_DB_PATH` |
| `--no-model` | Ignore any saved delay model |
| `--collect` | Fetch live running status once (one `sitt-collect` round) and then answer, so live readings are fresh. The only option that uses the network |

It prints the recommendation, then one row per train: when it leaves, predicted arrival,
how late it is predicted to leave, estimated crowding, and tags (AC, 15-car, ladies'
special). Without `--collect` it fetches nothing from the network. A mistyped station gets
"Did you mean…?". Exit code 0 means a train was recommended.

## Run the bot

Set up a Telegram bot token and your user ID as described in
[`docs/bot-setup.md`](docs/bot-setup.md), then:

```bash
uv run sitt-bot
```

| Command | What it does |
| --- | --- |
| `/next KYN CSMT` | Recommends one of the next trains, and lists each with its predicted arrival, estimated crowding and tags. `/next KYN CSMT 8:00` or `… tomorrow 8:12` plans ahead; `/next KYN CSMT live` fetches live status once first |
| `/why` | Explains the last recommendation |
| `/log 8:12 fast KYN packed` | Logs how crowded your train was, and says which scheduled train it matched. `/log` on its own asks step by step |
| `/mylogs` | Your last 10 reports |
| `/fav add work KYN CSMT 8:12` | Saves a route and your usual train |
| `/commute` | `/next` for your saved route; the return leg in the afternoon |

With a usual train saved, the bot also sends the recommendation before it leaves and asks,
with one tap, how crowded it was after it arrives. Both only happen while the bot is running.

How the recommendation is made, and its thresholds, are in
[`docs/recommender.md`](docs/recommender.md). The crowding rules are in
[`docs/crowding.md`](docs/crowding.md).

## Collect live data

The collector takes a snapshot of running status from NTES, and from m-Indicator (Mobond)
if that is ever switched on, and stores it as observations. See
[`docs/collector.md`](docs/collector.md).

- **m-Indicator is switched off everywhere by default.** It is a private endpoint of a
  commercial app. It needs two separate settings before a single request is made, and should
  stay off until Mobond has agreed. The checklist is in
  [`docs/data-sources.md`](docs/data-sources.md#turning-mobond-on-a-checklist-for-when-permission-arrives).
- **On GitHub:** the workflows exist but only start by hand. Run **Probe live sources** first
  to check the sources answer GitHub's servers.
- **On this machine:** `uv run sitt-collect` does one round and appends to the local database.
  **Collection is manual:** nothing is scheduled, and the project doesn't need it to be. Run it
  just before asking to get live readings into the recommendation:

  ```bash
  uv run sitt-next KYN CSMT --collect
  ```

  [`docs/collector.md`](docs/collector.md#6-running-it-on-this-windows-machine) also describes an
  optional Windows Task Scheduler setup, which is not in use.

Keeping an eye on it, and on the data:

| Command | What it does |
| --- | --- |
| `uv run sitt-health` | Runs expected and recorded, gaps, source failures, matched trains, data freshness. `--telegram` sends a daily summary; `--alert-only` sends a message only when something is wrong ([`collector.md`](docs/collector.md#8-the-health-report)) |
| `uv run sitt-timetable-reload FOLDER` | Reload the timetable from the PDFs in a folder, after backing up the database ([Load the timetable](#load-the-timetable)) |
| `uv run sitt-patterns` | How late trains have really been, by part of the day and direction, and fast against slow: the web app's **Delay patterns** page as text. `--days weekday` or `weekend` once there are readings on 2+ days of each; `--markdown` for docs ([`web.md`](docs/web.md#delay-patterns)) |
| `uv run sitt-dq` | Flags duplicates, implausible delays and timestamp mistakes; lists trains and stations the timetable doesn't know. Deletes nothing ([`data-quality.md`](docs/data-quality.md)) |
| `uv run sitt-match-logs` | Matches older crowd reports to scheduled trains ([`crowding.md`](docs/crowding.md#matching-a-report-to-a-train)) |
| `uv run sitt-retrain` | Trains on real data once there is enough, and promotes the model only if it beats the baselines. Until then, says how far along the data is ([`retraining.md`](docs/retraining.md)) |
| `uv run sitt-export export` | Writes the observations as monthly Parquet files, never including a source's own text. `compact` merges the collector's small files ([`collector.md`](docs/collector.md#9-export-and-compaction)) |

Megablocks (planned maintenance) are a separate, small job:
[`docs/megablocks.md`](docs/megablocks.md).

```bash
uv run sitt-block fetch
```

## Generate synthetic data and train the model

Real observations are still far too few to train on, so development uses invented ones for
the loaded timetable. They go into a separate database, never the real one. The assumptions are in
[`docs/synthetic-data.md`](docs/synthetic-data.md).

```bash
uv run python -m sitt.synth --weeks 16
```

Train the delay model on them, evaluate it against the baselines, and save it to `models/`:

```bash
uv run python -m sitt.models train
```

Write the results page:

```bash
uv run python -m sitt.models report --write docs/model-results.md
```

The current results are in [`docs/model-results.md`](docs/model-results.md), headed as
synthetic.

**A model trained on synthetic data is not used for recommendations.** `/next` and the
dashboard ignore it and give timetable times, so real trains never get predictions learned
from invented delays. To try such a model anyway, for testing, set
`SITT_ALLOW_SYNTHETIC_MODEL=true` in `.env`; every reply then says the predictions are
synthetic.

Training on real observations is `sitt-retrain`'s job. It checks there is enough data, leaves
out suspect readings, and promotes a model only if it beats the baselines:

```bash
uv run sitt-retrain
```

## Dashboard

```bash
uv run sitt-dashboard
```

Five pages: a timetable explorer, delay patterns, crowd reports, an interactive recommender
and model metrics. It can also be deployed to Streamlit Community Cloud without secrets. See
[`docs/dashboard.md`](docs/dashboard.md).

## Development

```bash
uv run ruff check
```

```bash
uv run ruff format
```

```bash
uv run pytest
```

To see which lines the tests reach (about 92% of `src/sitt` on 12 October 2026; the
Streamlit app itself shows as 0% because its headless test runs it as a script):

```bash
uv run pytest --cov=sitt --cov-report=term-missing:skip-covered
```

CI runs the same checks on every push and pull request, on Linux, and runs the tests on
Windows as well. Tests can't touch the network: any
attempt to connect beyond this machine fails the test that made it.

After changing dependencies, regenerate the file Streamlit Community Cloud installs from:

```bash
uv export --no-dev --no-hashes --no-emit-project --format requirements-txt -o requirements.txt
```

## Layout

```
src/sitt/
  config.py       settings from environment variables / .env
  db/             DuckDB schema and connection helpers
  timetable.py    queries over the timetable (next trains between stations)
  routes.py       each train's scheduled position at every station, including ones it passes
  holidays.py     days that run to the Sunday timetable (movable dates in holidays.toml)
  ingest/
    cr_pdf.py     Central Railway timetable PDFs -> timetable CSV
    overrides.py  manual corrections to the timetable (timetable_overrides.toml)
    timetable.py  timetable CSV -> database
    live/         live collector (NTES, m-Indicator), loader, local runner, run log
    blocks.py     megablocks: fetch, parse, enter by hand
  health.py       collector health report, Telegram summary and alerts
  dq.py           data-quality checks on observations
  matching.py     which scheduled train a crowd report is about
  export.py       Parquet export and compaction
  notify.py       sending a Telegram message without the bot running
  synth/          synthetic observation generator
  models/         delay features, baselines, LightGBM model, retraining, crowding estimate
  recommend.py    "take this train or wait?"
  next_cli.py     sitt-next: the recommender on the command line
  patterns.py     sitt-patterns and /patterns: delay by hour and direction from real readings
  web/            sitt-web: JSON API (FastAPI) and the page (static HTML, CSS, JS)
  bot/            Telegram bot: logging, /next, saved routes, /commute, its own messages
  dashboard/      Streamlit app
scripts/          web app checks in a real browser and its icons; optional PowerShell scripts
                  for Task Scheduler (not in use: collection is manual)
streamlit_app.py  entry point for Streamlit Community Cloud
tests/
docs/
data/             local databases and collected files (gitignored)
models/           trained models (gitignored)
```

## Documentation

| Doc | About |
| --- | --- |
| [`data-sources.md`](docs/data-sources.md) | What timetable, live and crowding data exists, what was tried, and the checklist for turning Mobond on |
| [`timetable-format.md`](docs/timetable-format.md) | The timetable CSV format and loader, manual overrides, station codes and holidays |
| [`collector.md`](docs/collector.md) | The live collector: local runs, the run log, health report and alerts, export, GitHub workflows |
| [`data-quality.md`](docs/data-quality.md) | The checks on observations and what gets flagged |
| [`retraining.md`](docs/retraining.md) | Training on real data: readiness gates, promotion, the model registry |
| [`line-state.md`](docs/line-state.md) | Backtest: do late trains just arriving predict yours? (A small, inconsistent gain: not used yet) |
| [`live-drift.md`](docs/live-drift.md) | How much a live reading's delay changes before the train arrives (real data), and what the recommender does about it |
| [`long-distance-feature.md`](docs/long-distance-feature.md) | An experimental model input, switched off |
| [`expansion-assessment.md`](docs/expansion-assessment.md) | What adding the Harbour and Western lines would take |
| [`megablocks.md`](docs/megablocks.md) | Megablock announcements and manual entry |
| [`synthetic-data.md`](docs/synthetic-data.md) | The synthetic generator and its assumptions |
| [`synthetic-vs-real.md`](docs/synthetic-vs-real.md) | The synthetic generator's delays against the first real readings: the direction is the wrong way round |
| [`model-results.md`](docs/model-results.md) | Delay model results (synthetic), with one section on real data so far |
| [`crowding.md`](docs/crowding.md) | The crowding rules, and how reports are matched to trains |
| [`recommender.md`](docs/recommender.md) | The decision rule and thresholds |
| [`bot-setup.md`](docs/bot-setup.md) | Setting up and using the Telegram bot, saved routes and its own messages |
| [`web.md`](docs/web.md) | The web app (`sitt-web`): what the page does, using it on a phone, and its JSON API |
| [`dashboard.md`](docs/dashboard.md) | Running and deploying the dashboard |

## Status

**Finished: v1.0, December 2026.** All 58 items in [`PLAN.md`](PLAN.md) that could be done
in code are done; the full history is in [`PROGRESS.md`](PROGRESS.md).

What it does:

- **Timetable** from Central Railway's official PDFs, with supplements and manual overrides:
  895 main-line trains, and optionally the Harbour line's 312 trains away from CSMT, loaded
  in one command (`sitt-timetable-reload`).
- **Live delays** from NTES, fetched only when you ask (**Check live first** or
  `sitt-collect`; nothing runs in the background), with data-quality checks.
- **Recommender**: which train to take, with predicted delay and crowding, why, and what a
  live reading changed; between the main and Harbour lines, the quickest journey with one
  change. In the **web app** (phone-friendly, works offline with the last answer), the
  **Telegram bot**, the **dashboard** and **`sitt-next`**.
- **Crowd reports** from the bot and the web app (with Undo), which adjust the estimate.
- **Delay patterns** by part of the day, direction and train type, with a weekday/weekend
  switch that turns itself on once there are readings on two weekend days.
- **Models and backtests**: baselines, a LightGBM model trained on synthetic data, a
  pipeline (`sitt-retrain`) that trains on real data only once there is enough (28 days)
  and keeps a model only if it beats the baselines, and backtests of live-reading drift,
  line state and the "typical past delay" baseline (`python -m sitt.models.baseline_check`).

What is left, none of it code:

1. **Readings.** Pressing **Check live first** now and then is all it takes. With enough
   days, Delay patterns' weekday/weekend split appears, `baseline_check` says whether the
   baseline should count each run once (at 200 runs), and `sitt-retrain` trains a real
   delay model (at 28 days).
2. **The Harbour UP PDF** (`UP HB REVISED PTT WEF 01.05.2026.pdf`) from Central Railway's
   timetable page, then `uv run sitt-timetable-reload <folder>`: Harbour trains towards CSMT.
3. **The 2027 holidays** once Maharashtra publishes its list (checked 3 December 2026: not
   yet; only unofficial "expected" lists). The entries are in `src/sitt/holidays.toml`,
   marked tentative.
4. **Mobond's permission**, for live CSMT-Kalyan, Harbour and Western locals (the adapter is
   ready and off), and a new timetable edition when Central Railway publishes one.

To pick it up again: `git pull`, `uv sync`, then start from "Where this stopped" in
[`PROGRESS.md`](PROGRESS.md).
