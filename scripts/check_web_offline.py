"""Check the web app in a real (headless) Chromium: installable, and usable when the app
on the PC stops. Takes screenshots at phone and desktop width, light and dark.

    python3 scripts/check_web_offline.py [--out DIR] [--db PATH]

Needs Playwright with Chromium for whichever python3 runs it (not a project dependency):
`pip install playwright && playwright install chromium`. Without --db it builds a
throwaway database from the sample timetable. It starts `uv run sitt-web` itself on a free
port, stops it halfway to imitate the PC going away, and never touches the network beyond
127.0.0.1. Exits 1 if a check fails.
"""

import argparse
import contextlib
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "tests" / "fixtures" / "sample_timetable.csv"
SIZES = {"phone": (390, 844), "desktop": (1280, 900)}

failures: list[str] = []


def check(ok: bool, what: str) -> None:
    print(f"  {'ok  ' if ok else 'FAIL'} {what}")
    if not ok:
        failures.append(what)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def sample_db(folder: Path) -> Path:
    db = folder / "sitt.duckdb"
    env = os.environ | {"SITT_DB_PATH": str(db)}
    subprocess.run(["uv", "run", "sitt-init-db"], cwd=ROOT, env=env, check=True)
    subprocess.run(
        ["uv", "run", "python", "-m", "sitt.ingest.timetable", str(SAMPLE), "--db", str(db)],
        cwd=ROOT,
        env=env,
        check=True,
    )
    return db


@contextlib.contextmanager
def server(db: Path, port: int):
    process = subprocess.Popen(
        ["uv", "run", "sitt-web", "--db", str(db), "--port", str(port), "--no-browser"],
        cwd=ROOT,
    )
    url = f"http://127.0.0.1:{port}/"
    try:
        for _ in range(100):
            with contextlib.suppress(OSError):
                urllib.request.urlopen(url + "api/status", timeout=1)
                break
            time.sleep(0.2)
        else:
            raise SystemExit("sitt-web did not start")
        yield process, url
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(10)


def stop(process: subprocess.Popen) -> None:
    process.terminate()
    process.wait(10)


def saved_trains_leave(page, shot: Path) -> None:
    """Offline, move the clock on: trains that have left drop out of the saved answer."""
    answers = page.evaluate("JSON.parse(localStorage.getItem('answers'))")
    answer = max(answers.values(), key=lambda entry: entry["saved_at"])["answer"]
    shown = page.locator(".trains li").count()
    first = datetime.fromisoformat(answer["options"][0]["predicted_departure"])
    page.clock.set_system_time(first + timedelta(minutes=5))
    page.click("#go")
    page.wait_for_function(f"document.querySelectorAll('.trains li').length === {shown - 1}")
    notes = page.inner_text("#notes")
    check("1 train in the saved answer has left" in notes, f"departed train dropped: {notes!r}")
    page.screenshot(path=shot, full_page=True)
    page.clock.set_system_time(first + timedelta(days=3))
    page.click("#go")
    page.wait_for_function("document.querySelectorAll('.trains li').length === 0")
    reason = page.inner_text("#reason")
    check(reason.startswith("Every train in this saved answer"), f"all gone: {reason[:50]!r}")
    check(page.is_hidden(".why"), "explanation hidden once the picked train has left")
    page.clock.set_system_time(datetime.now(UTC))


def button_edge_cases(browser, url: str) -> None:
    """The live button with the app reachable: an erroring status check must not leave it
    stuck on "needs the PC", and it must stay disabled while a request is running.

    Without a service worker (as on a phone over plain http://): Playwright can't intercept
    requests a service worker makes, so faked answers would never reach the page."""
    context = browser.new_context(service_workers="block")
    page = context.new_page()
    page.goto(url)
    page.wait_for_selector("#answer:not([hidden]) .trains li")
    live = page.locator("#live")
    page.evaluate("setOffline(true)")
    page.route("**/api/status", lambda route: route.fulfill(status=500, body="{}"))
    page.click("#go")
    page.wait_for_function("!document.getElementById('go').disabled")
    page.wait_for_timeout(300)  # let the follow-up status check finish
    check(live.is_enabled(), "PC answers but its status check fails: live button usable")
    page.unroute("**/api/status")

    def slow(route):
        page.wait_for_timeout(1500)
        route.continue_()

    page.route("**/api/recommend*", slow)
    page.evaluate("setOffline(true)")
    page.click("#go")
    page.evaluate("window.dispatchEvent(new Event('online'))")  # re-checks the status
    page.wait_for_timeout(700)
    check(live.is_disabled(), "live button stays disabled while a request is running")
    page.wait_for_function("!document.getElementById('go').disabled")
    page.unroute("**/api/recommend*")
    check(live.is_enabled(), "and usable again afterwards")
    context.close()


def folded_trip_checks(browser, url: str) -> None:
    """On a phone the trip form folds to one line once there is an answer. The line names the
    trip really asked about, focus isn't lost, and a failed request unfolds the form."""
    context = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
    page = context.new_page()
    page.goto(url)
    page.wait_for_selector("#answer:not([hidden]) .trains li")
    check(page.is_visible("#trip-line") and not page.is_visible("#from"), "phone: trip folded")
    check("leaving now" in page.inner_text("#trip-text"), "folded line: leaving now")

    page.click("#edit-trip")
    page.focus("#to")
    page.keyboard.press("Enter")
    page.wait_for_function("document.getElementById('trip').classList.contains('folded')")
    focused = page.evaluate("document.activeElement.id")
    check(focused == "edit-trip", f"Enter in a field: focus kept on the trip line ({focused!r})")

    page.click("#edit-trip")
    page.check('input[name="when"][value="later"]')
    page.fill("#at", "")
    tomorrow = page.evaluate(
        "new Date(Date.now() + 864e5).toLocaleDateString('en-CA', {timeZone: 'Asia/Kolkata'})"
    )
    page.fill("#date", tomorrow)
    page.click("#go")
    page.wait_for_function("document.getElementById('trip').classList.contains('folded')")
    text = page.inner_text("#trip-text")
    check("from 00:00 tomorrow" in text, f"date without a time: line says when ({text!r})")

    # Like tapping a saved route while folded: the trip changes without opening the form.
    page.route("**/api/recommend*", lambda route: route.abort())
    page.evaluate("document.getElementById('to').value = 'Thane (TNA)'")
    page.click("#go")
    page.wait_for_selector("#message:not([hidden])")
    check(
        not page.evaluate("document.getElementById('trip').classList.contains('folded')"),
        "unreachable, nothing saved: the form stays open",
    )
    context.close()


def no_train_checks(browser, url: str) -> None:
    """With no train at all, only the reason shows: no basis line, no empty list heading,
    no "Why this train?". A normal answer afterwards brings them back."""

    context = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
    page = context.new_page()
    page.goto(url)
    page.wait_for_selector("#answer:not([hidden]) .trains li")
    real = page.evaluate("fetch('/api/recommend?from=KYN&to=CSMT').then((r) => r.json())")
    empty = real | {
        "options": [],
        "choice": None,
        "reason": "No train runs from Kalyan to Panvel without a change.",
    }
    page.route("**/api/recommend*", lambda route: route.fulfill(json=empty))
    page.click("#edit-trip") if page.is_visible("#edit-trip") else None
    page.click("#go")
    page.wait_for_function("document.getElementById('reason').textContent.startsWith('No train')")
    hidden = page.evaluate(
        "['basis', 'trains-heading'].map((id) => document.getElementById(id).hidden)"
        ".concat(document.querySelector('#answer details.why').hidden)"
    )
    check(hidden == [True, True, True], f"no train: only the reason shows ({hidden})")
    page.unroute("**/api/recommend*")
    page.click("#edit-trip") if page.is_visible("#edit-trip") else None
    page.click("#go")
    page.wait_for_selector("#answer .trains li")
    shown = page.evaluate(
        "['basis', 'trains-heading'].map((id) => !document.getElementById(id).hidden)"
        ".concat(!document.querySelector('#answer details.why').hidden)"
    )
    check(shown == [True, True, True], f"a train again: basis, heading and why back ({shown})")

    # A journey with one change: a button for each part asks for it, from that train's time,
    # without replacing the trip you asked about.
    change = {"from": "KYN", "at": "TNA", "to": "CSMT"} | {
        "first_departs": "2026-10-19T08:04+05:30",
        "second_departs": "2026-10-19T08:53+05:30",
    }
    page.route("**/api/recommend*", lambda route: route.fulfill(json=empty | {"change": change}))
    page.click("#edit-trip") if page.is_visible("#edit-trip") else None
    page.click("#go")
    page.wait_for_selector("#change:not([hidden]) button")
    page.unroute("**/api/recommend*")
    url_before = page.url
    route_before = page.evaluate("localStorage.getItem('last-route')")
    buttons = page.locator("#change button").all_text_contents()
    check(
        len(buttons) == 2 and ", 08:04" in buttons[0] and ", 08:53" in buttons[1],
        f"one change: a button for each part ({buttons})",
    )
    named = page.locator("#change button").nth(1).get_attribute("aria-label") or ""
    check(named.startswith("Ask Thane to "), f"part buttons are named for speech ({named!r})")
    page.locator("#change button").nth(1).focus()
    with page.expect_request("**/api/recommend*") as asked:
        page.keyboard.press("Enter")
    query = asked.value.url.split("?", 1)[1]
    check(
        all(p in query for p in ("from=TNA", "to=CSMT", "at=08%3A53", "date=2026-10-19")),
        f"the second part is asked from its train's time ({query})",
    )
    page.wait_for_selector("#answer .trains li")
    page.wait_for_function("document.activeElement && document.activeElement.id === 'reason'")
    check(page.is_hidden("#change"), "an ordinary answer has no change buttons")
    check(
        page.url == url_before
        and page.evaluate("localStorage.getItem('last-route')") == route_before,
        "a part asked doesn't replace the address or the remembered route",
    )
    back = page.inner_text("#back-button") if page.is_visible("#back-button") else ""
    check(back.startswith("← Back to "), f"a way back to the whole trip ({back!r})")
    with page.expect_request("**/api/recommend*") as asked:
        page.click("#back-button")
    query = asked.value.url.split("?", 1)[1]
    check(
        "at=" not in query and "from=TNA" not in query, f"back asks the whole trip again ({query})"
    )
    try:
        page.wait_for_selector("#back", state="hidden", timeout=5000)
        gone = True
    except Exception:
        gone = False
    check(gone, "no way back once back")

    # The PC can't be reached: a saved answer with a change offers no part buttons.
    page.route("**/api/recommend*", lambda route: route.fulfill(json=empty | {"change": change}))
    page.click("#edit-trip") if page.is_visible("#edit-trip") else None
    page.click("#go")
    page.wait_for_selector("#change:not([hidden]) button")
    page.route("**/api/recommend*", lambda route: route.abort())
    page.click("#edit-trip") if page.is_visible("#edit-trip") else None
    page.click("#go")
    page.wait_for_selector("#stale:not([hidden])")
    check(page.is_hidden("#change"), "offline, a saved answer offers no part buttons")
    page.unroute("**/api/recommend*")

    # A saved route chip asks "leaving now", even after a part set a time.
    page.click("#edit-trip") if page.is_visible("#edit-trip") else None
    page.check('input[name="when"][value="later"]')
    page.fill("#at", "08:53")
    page.click("#save")
    chip = page.locator("#saved .route-chip button").first
    with page.expect_request("**/api/recommend*") as asked:
        chip.click()
    query = asked.value.url.split("?", 1)[1]
    check("at=" not in query, f"a route chip asks leaving now ({query})")
    context.close()


def crowd_undo_checks(browser, url: str, tag: str, shot: Path) -> None:
    """A crowd report just logged can be taken back from the list under the form; if the PC
    can't be reached the report stays and the page says so."""
    size, scheme = tag.split("/")
    width, height = SIZES[size]
    context = browser.new_context(
        viewport={"width": width, "height": height}, color_scheme=scheme, service_workers="block"
    )
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url)
    page.wait_for_selector("#answer:not([hidden]) .trains li")
    page.fill("#log-station", "Kalyan (KYN)")
    page.fill("#log-time", "07:12")
    page.click("#crowd-options label:nth-child(5)")
    page.click("#log-form button[type=submit]")
    undo = page.locator("#reports li").first.locator("button.undo")
    undo.wait_for()
    name = undo.get_attribute("aria-label") or ""
    check(name.startswith("Undo report: 07:12 fast from KYN"), f"{tag}: Undo named ({name!r})")
    page.screenshot(path=shot)

    page.route("**/api/reports/*", lambda route: route.abort())  # the PC goes away
    undo.focus()
    page.keyboard.press("Enter")
    page.wait_for_function("document.getElementById('toast').textContent.includes('still there')")
    check(page.locator("#reports button.undo").count() == 1, f"{tag}: unreachable, report kept")
    still = True
    try:
        page.wait_for_function(
            "document.activeElement.classList.contains('undo') && !document.activeElement.disabled",
            timeout=3000,
        )
    except Exception:
        still = False
    check(still, f"{tag}: unreachable, focus stays on the Undo button, usable again")
    page.unroute("**/api/reports/*")

    page.locator("#reports button.undo").first.dblclick()  # a double tap: one request
    page.wait_for_function("document.getElementById('toast').textContent.startsWith('Taken back')")
    page.wait_for_timeout(500)
    toast = page.text_content("#toast")
    check(toast.startswith("Taken back"), f"{tag}: double tap, no error after ({toast!r})")
    page.wait_for_function("!document.querySelector('#reports button.undo')")
    focused = page.evaluate("document.activeElement.id")
    check(focused == "log-heading", f"{tag}: after Undo, focus on the section ({focused!r})")
    check(not errors, f"{tag}: no script errors in the undo flow ({errors})")
    context.close()


def run(db: Path, out: Path) -> None:
    from playwright.sync_api import sync_playwright

    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for name, (width, height) in SIZES.items():
            for scheme in ("light", "dark"):
                print(f"{name} {width}px, {scheme}")
                port = free_port()  # a fresh origin each time: no worker from the last run
                with server(db, port) as (process, url):
                    context = browser.new_context(
                        viewport={"width": width, "height": height},
                        color_scheme=scheme,
                        device_scale_factor=2 if name == "phone" else 1,
                        is_mobile=name == "phone",
                        has_touch=name == "phone",
                    )
                    # While the phone is online, Wikimedia answers with a photo (this workspace
                    # can't reach it, and the check must see the real case: photo first).
                    context.route(
                        WIKIMEDIA,
                        lambda route: route.fulfill(
                            status=200, content_type="image/jpeg", body=TINY_JPEG
                        ),
                    )
                    page = context.new_page()
                    page.clock.install()  # real time, but it can be moved forward later
                    errors: list[str] = []
                    page.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
                    page.goto(url)
                    page.wait_for_selector("#answer:not([hidden]) .trains li")
                    page.evaluate("navigator.serviceWorker.ready")
                    page.reload()  # now the worker controls the page
                    page.wait_for_selector("#answer:not([hidden]) .trains li")
                    controlled = page.evaluate("Boolean(navigator.serviceWorker.controller)")
                    check(controlled, "service worker controls the page")
                    if name == "phone" and scheme == "light":
                        cdp = context.new_cdp_session(page)
                        problems = cdp.send("Page.getInstallabilityErrors")["installabilityErrors"]
                        check(not problems, f"installable (Chrome says: {problems or 'no errors'})")
                        manifest = cdp.send("Page.getAppManifest")
                        check(not manifest.get("errors"), "manifest parses without errors")
                    check(page.is_hidden("#stale"), "no 'not live' note while the app answers")
                    page.screenshot(path=out / f"{name}-{scheme}-online.png", full_page=True)

                    # Other pages opened while online (the API docs, raw JSON) must never
                    # take the main page's place in the phone's copy.
                    # Local railways opened online: the list and a line's page.
                    page.goto(url + "lines")
                    page.wait_for_selector("#all-lines:not([hidden]) .line-card")
                    page.goto(url + "lines/central")
                    page.wait_for_selector("#track:not([hidden]) li")
                    page.goto(url + "stations/KYN")
                    page.wait_for_selector("#station-one:not([hidden]) .departure")
                    page.wait_for_function("document.querySelector('.slide.on')?.complete")
                    shown = page.evaluate("document.querySelector('.slide.on').currentSrc")
                    check("upload.wikimedia.org" in shown, "online, the station shows its photo")
                    page.wait_for_timeout(500)  # its drawing is fetched once the photo shows
                    page.goto(url + "api/docs")
                    errors.clear()  # the API docs load Swagger from a CDN, offline here
                    page.goto(url + "api/patterns")
                    stop(process)  # the PC goes away, and the phone has no internet either
                    context.unroute(WIKIMEDIA)
                    context.route(WIKIMEDIA, lambda route: route.abort("internetdisconnected"))
                    page.goto(url)
                    check(
                        page.title() == "Should I take this train?",
                        f"offline, / is still the app after other pages ({page.title()!r})",
                    )
                    page.wait_for_selector("#stale:not([hidden])", timeout=10_000)
                    stale = page.inner_text("#stale")
                    check(stale.startswith("Not live."), f"saved answer marked: {stale[:60]}…")
                    check(page.locator(".trains li").count() > 0, "saved trains still listed")
                    line = page.inner_text("#data-line")
                    check(line.startswith("Offline"), f"header says offline: {line[:40]}…")
                    page.screenshot(path=out / f"{name}-{scheme}-offline.png", full_page=True)

                    # The line pages opened before still open, with their data, marked not live.
                    page.goto(url + "lines/central")
                    page.wait_for_selector("#one-line:not([hidden])", timeout=10_000)
                    stations = page.locator("#track li").count()
                    check(stations > 0, "offline, a line page keeps its stations")
                    sub = page.inner_text("#subtitle")
                    check("Not live" in sub, f"offline line page says not live: {sub[:70]}…")
                    page.goto(url + "lines")
                    page.wait_for_selector("#all-lines:not([hidden]) .line-card", timeout=10_000)
                    listed = page.inner_text("#subtitle")
                    check("Not live" in listed, "offline line list says not live")
                    # A station opened before: its page, trains and first picture still there.
                    page.goto(url + "stations/KYN")
                    page.wait_for_selector("#station-one:not([hidden]) .departure", timeout=10_000)
                    note = page.inner_text("#next-note")
                    check("Not live" in note, "offline station page says not live")
                    drawn = page.evaluate("document.querySelector('.slide.on').naturalWidth > 0")
                    check(drawn, "offline, the station's picture is still shown")
                    page.goto(url)
                    page.wait_for_selector("#stale:not([hidden])", timeout=10_000)

                    live = page.locator("#live")
                    check(
                        live.is_disabled() and live.inner_text() == "Live check needs the PC",
                        f"offline, the live button says it needs the PC ({live.inner_text()!r})",
                    )
                    saved_trains_leave(page, out / f"{name}-{scheme}-offline-later.png")

                    # A trip with no saved answer says so instead of showing nothing useful.
                    if page.is_visible("#edit-trip"):  # phone: the form is folded
                        page.click("#edit-trip")
                    page.fill("#to", "Thane (TNA)")
                    page.click("#go")
                    page.wait_for_selector("#message:not([hidden])")
                    check(
                        "no saved answer" in page.inner_text("#message"),
                        "unsaved trip offline gets a clear message",
                    )
                    # The PC comes back: asking again gets a live answer and the button back.
                    with server(db, port):
                        page.fill("#to", "CSMT")
                        page.click("#go")
                        page.wait_for_function(
                            "document.getElementById('live').textContent === 'Check live first'"
                        )
                        check(
                            live.is_enabled() and page.is_hidden("#stale"),
                            "back online: live button enabled, no 'not live' note",
                        )
                        button_edge_cases(browser, url)
                        if name == "phone":
                            folded_trip_checks(browser, url)
                            no_train_checks(browser, url)
                        crowd_undo_checks(
                            browser, url, f"{name}/{scheme}", out / f"{name}-{scheme}-undo.png"
                        )
                    check(not errors, f"no script errors ({errors})")
                    context.close()
        browser.close()


WIKIMEDIA = "https://upload.wikimedia.org/**"
# The smallest valid JPEG (1x1, grey).
TINY_JPEG = bytes.fromhex(
    "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707070909080a0c140d0c0b0b0c1912130f141d1a1f1e1d1a1c1c20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc0000b080001000101011100ffc4001f0000010501010101010100000000000000000102030405060708090a0bffc400b5100002010303020403050504040000017d01020300041105122131410613516107227114328191a1082342b1c11552d1f02433627282090a161718191a25262728292a3435363738393a434445464748494a535455565758595a636465666768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9faffda0008010100003f00fbd3ffd9"
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--out",
        type=Path,
        default=Path(tempfile.gettempdir()) / "sitt-web-offline",
        help="where the screenshots go (default: a folder in the system temp directory)",
    )
    parser.add_argument("--db", type=Path, help="database to use (a copy is safest)")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        run(args.db or sample_db(Path(folder)), args.out)
    print(f"screenshots in {args.out}")
    print("all checks passed" if not failures else f"{len(failures)} check(s) failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
