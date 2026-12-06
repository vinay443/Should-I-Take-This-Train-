"""The app's navigation, written into every page by the server (at the `<!--rail-->` marker)
so it is there on first paint, works without JavaScript and is cached with the page.

On a wide screen it is a sidebar: the main tabs, then "Local railways" with every Mumbai
line. On a phone the same element becomes a bottom tab bar with the four main tabs only
(the line list is one tap away on the Lines tab).
"""

from __future__ import annotations

from html import escape

from sitt.lines import LINES

# Simple line icons, drawn for this app (24px grid, stroked with currentColor).
_ICONS = {
    "trip": '<circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="18" r="2.5"/>'
    '<path d="M8.5 6H15a3.5 3.5 0 0 1 0 7H9a3.5 3.5 0 0 0 0 7h6.5"/>',
    "patterns": '<path d="M5 20V11M10 20V5M15 20v-7M20 20V8"/>',
    "lines": '<path d="M4 7h16M4 12h16M4 17h16"/><circle cx="9" cy="7" r="1.6"/>'
    '<circle cx="15" cy="12" r="1.6"/><circle cx="7" cy="17" r="1.6"/>',
    "stations": '<path d="M3 10.5 12 4l9 6.5"/><path d="M5.5 10v9.5h13V10"/>'
    '<rect x="8" y="12.5" width="8" height="3.5" rx="1"/><path d="M10.5 19.5v-2h3v2"/>',
    "metro": '<rect x="5" y="3.5" width="14" height="14" rx="4"/><path d="M5 11h14"/>'
    '<circle cx="9" cy="14.5" r="1"/><circle cx="15" cy="14.5" r="1"/>'
    '<path d="m8 21 2-3.5M16 21l-2-3.5"/>',
}

TABS = (
    ("/", "trip", "Trip", ""),
    ("/stations", "stations", "Stations", ""),
    ("/patterns", "patterns", "Patterns", ""),
    ("/lines", "lines", "Lines", "rail-only-phone"),
    ("/metro", "metro", "Metro", ""),
)


def _icon(name: str) -> str:
    return (
        '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" '
        'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
        f'stroke-linejoin="round">{_ICONS[name]}</svg>'
    )


def _current(href: str, path: str) -> str:
    return ' aria-current="page"' if href == path else ""


def rail(path: str) -> str:
    """The navigation for the page at `path`, with that page marked as the current one."""
    in_lines = path == "/lines" or path.startswith("/lines/")
    in_stations = path.startswith("/stations/")
    tabs = ""
    for href, icon, label, cls in TABS:
        # A line's own page keeps the Lines tab lit on a phone, where the sidebar list is
        # hidden; a station's page keeps the Stations tab lit.
        near = (href == "/lines" and in_lines) or (href == "/stations" and in_stations)
        classes = " ".join(c for c in (cls, "near" if near else "") if c)
        attr = f' class="{classes}"' if classes else ""
        # On a line's page the Lines tab (shown on phones only) says it leads to the
        # current section, as the hidden sidebar link to that line can't.
        current = ' aria-current="true"' if near and path not in ("/lines", "/stations") else ""
        tabs += (
            f'<li{attr}><a href="{href}"{_current(href, path) or current}>'
            f"{_icon(icon)}<span>{label}</span></a></li>"
        )
    lines = "".join(
        f'<li><a href="/lines/{line.key}" style="--line-colour:{line.colour}"'
        f"{_current(f'/lines/{line.key}', path)}>"
        f'<span class="dot" aria-hidden="true"></span>{escape(line.name)}</a></li>'
        for line in LINES
    )
    heading_current = ' aria-current="page"' if path == "/lines" else ""
    return (
        '<nav class="rail" aria-label="App">'
        '<a class="brand" href="/"><span class="brand-mark" aria-hidden="true"></span>'
        "<span>Which train?</span></a>"
        f'<ul class="rail-tabs">{tabs}</ul>'
        '<div class="rail-section">'
        f'<a class="rail-heading" href="/lines" id="rail-lines"{heading_current}>'
        "Local railways</a>"
        f'<ul class="rail-lines" aria-labelledby="rail-lines">{lines}</ul>'
        "</div></nav>"
    )
