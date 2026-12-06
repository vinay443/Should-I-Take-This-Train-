"""Poster art for the app, drawn here as SVG: no photos are downloaded or shipped.

Each station gets three scenes (on the platform, the line crossing the city, the tracks
running in), in one of five Mumbai skies picked from its code, so every station looks
different but always the same. The yellow station board carries the station's own name.
Page heroes (`hero_scene`) use the same parts without a board.

Everything is flat shapes and gradients: a scene is ~6-12 KB and draws fast on a phone.
Real photos can replace the art for any station (see `photos_for` in app.py).
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from xml.sax.saxutils import escape

W, H = 1600, 1000
HORIZON = 600


@dataclass(frozen=True)
class Sky:
    name: str
    stops: tuple[str, ...]  # top to horizon
    sun: str
    far: str  # distant skyline
    near: str  # close silhouettes, platform, structures
    window: str  # lit windows
    accent: str  # train stripe, neon
    water: str


SKIES = (
    Sky(
        "dusk",
        ("#26196e", "#7b3bd0", "#ff5fa8", "#ffb25c"),
        "#ffe08a",
        "#6a2f9a",
        "#1a1240",
        "#ffc46b",
        "#ff5fa8",
        "#3a2a8f",
    ),
    Sky(
        "golden",
        ("#3657e8", "#b44fd6", "#ff7ab8", "#ffc46b"),
        "#fff3b8",
        "#b4508f",
        "#331a58",
        "#ffe08a",
        "#ffc46b",
        "#5a3fb0",
    ),
    Sky(
        "night",
        ("#08071f", "#1e1866", "#5b2aa6", "#c23f9e"),
        "#ffe3f2",
        "#2c2472",
        "#0b0922",
        "#ffd36b",
        "#5fd4f4",
        "#1a1550",
    ),
    Sky(
        "monsoon",
        ("#1f5fe0", "#3fa6f0", "#8fdcf6", "#ffe7a6"),
        "#fff6c4",
        "#3459c2",
        "#16245e",
        "#ffe08a",
        "#ff5fa8",
        "#2a6fd8",
    ),
    Sky(
        "dawn",
        ("#4b3fd8", "#ff7ab8", "#ffa25c", "#ffe39a"),
        "#fff6d6",
        "#c25a96",
        "#3d1d5e",
        "#ffe08a",
        "#5fd4f4",
        "#7a4fc8",
    ),
)


def _rng(*parts: str) -> random.Random:
    seed = hashlib.sha256("/".join(parts).encode()).hexdigest()
    return random.Random(int(seed[:16], 16))


def sky_for(code: str, scene: int) -> Sky:
    """A station's sky for one scene: three different skies per station, fixed by its code."""
    start = int(hashlib.sha256(code.encode()).hexdigest()[:8], 16)
    return SKIES[(start + scene * 2) % len(SKIES)]


def _head(sky: Sky, label: str) -> list[str]:
    stops = "".join(
        f'<stop offset="{i / (len(sky.stops) - 1):.2f}" stop-color="{c}"/>'
        for i, c in enumerate(sky.stops)
    )
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" '
        f'preserveAspectRatio="xMidYMid slice" role="img" '
        f'aria-label="{escape(label, {chr(34): "&quot;"})}">',
        "<defs>",
        f'<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">{stops}</linearGradient>',
        f'<radialGradient id="glow"><stop offset="0" stop-color="{sky.sun}" stop-opacity=".75"/>'
        f'<stop offset="1" stop-color="{sky.sun}" stop-opacity="0"/></radialGradient>',
        '<linearGradient id="fade" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{sky.near}" stop-opacity="0"/>'
        f'<stop offset="1" stop-color="{sky.near}" stop-opacity=".9"/></linearGradient>',
        "</defs>",
        f'<rect width="{W}" height="{H}" fill="url(#sky)"/>',
    ]


def _sun(sky: Sky, x: float, y: float, r: float) -> str:
    """The sun (or moon) cut by bands, as it sinks behind the haze."""
    bands = "".join(
        f'<rect x="{x - r:.0f}" y="{y + r * k:.0f}" width="{2 * r:.0f}" height="{r * g:.0f}" '
        f'fill="url(#sky)" opacity=".85"/>'
        for k, g in ((0.25, 0.06), (0.45, 0.09), (0.65, 0.12))
    )
    return (
        f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{r * 2.6:.0f}" fill="url(#glow)"/>'
        f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{r:.0f}" fill="{sky.sun}"/>{bands}'
    )


def _skyline(
    rng: random.Random,
    sky: Sky,
    base: float,
    tall: float,
    colour: str,
    lit: bool,
    opacity: float = 1.0,
) -> str:
    parts, x = [], -20.0
    while x < W:
        w = rng.uniform(40, 120)
        h = rng.uniform(0.25, 1.0) * tall
        parts.append(f'<rect x="{x:.0f}" y="{base - h:.0f}" width="{w:.0f}" height="{h + 2:.0f}"/>')
        if rng.random() < 0.18:  # a tower with a spire
            parts.append(
                f'<rect x="{x + w / 2 - 3:.0f}" y="{base - h - 40:.0f}" width="6" height="42"/>'
            )
        x += w + rng.uniform(-10, 6)
    shapes = f'<g fill="{colour}" opacity="{opacity}">{"".join(parts)}</g>'
    if not lit:
        return shapes
    windows = []
    for _ in range(90):
        wx, wy = rng.uniform(0, W), base - rng.uniform(12, tall * 0.85)
        windows.append(f'<rect x="{wx:.0f}" y="{wy:.0f}" width="6" height="9"/>')
    return shapes + f'<g fill="{sky.window}" opacity=".7">{"".join(windows)}</g>'


def _palm(x: float, base: float, h: float, colour: str, lean: float) -> str:
    top_x, top_y = x + lean, base - h
    trunk = (
        f'<path d="M{x - 6:.0f} {base} Q{x + lean * 0.4:.0f} {base - h * 0.5:.0f} {top_x - 3:.0f} '
        f"{top_y:.0f} L{top_x + 3:.0f} {top_y:.0f} Q{x + lean * 0.4 + 8:.0f} {base - h * 0.5:.0f} "
        f'{x + 6:.0f} {base} Z"/>'
    )
    fronds = "".join(
        f'<path d="M{top_x:.0f} {top_y:.0f} q{dx * 0.5:.0f} {-30 + abs(dx) * 0.1:.0f} {dx:.0f} '
        f'{dy:.0f} q{-dx * 0.45:.0f} {-12:.0f} {-dx:.0f} {-dy + 6:.0f} Z"/>'
        for dx, dy in ((-110, 30), (-80, 55), (-40, 70), (40, 70), (85, 50), (115, 25), (0, -5))
    )
    return f'<g fill="{colour}">{trunk}{fronds}</g>'


def _train(x: float, y: float, length: float, cars: int, sky: Sky, h: float = 110) -> str:
    """A local train side-on: cream body, a stripe in the sky's accent, windows and doors."""
    out = []
    car = length / cars
    for i in range(cars):
        cx = x + i * car
        out.append(
            f'<rect x="{cx + 3:.0f}" y="{y:.0f}" width="{car - 6:.0f}" height="{h:.0f}" '
            f'rx="14" fill="#f4ecdf"/>'
        )
        out.append(
            f'<rect x="{cx + 3:.0f}" y="{y + h * 0.62:.0f}" width="{car - 6:.0f}" '
            f'height="{h * 0.14:.0f}" fill="{sky.accent}"/>'
        )
        for k in range(5):
            wx = cx + 18 + k * (car - 36) / 5
            out.append(
                f'<rect x="{wx:.0f}" y="{y + h * 0.18:.0f}" width="{(car - 36) / 5 - 12:.0f}" '
                f'height="{h * 0.3:.0f}" rx="5" fill="{sky.near}" opacity=".85"/>'
            )
        for d in (0.3, 0.7):  # open doors, Mumbai style
            out.append(
                f'<rect x="{cx + car * d - 14:.0f}" y="{y + h * 0.12:.0f}" width="28" '
                f'height="{h * 0.8:.0f}" rx="4" fill="{sky.near}"/>'
            )
    out.append(
        f'<rect x="{x:.0f}" y="{y + h:.0f}" width="{length:.0f}" height="10" fill="{sky.near}"/>'
    )
    return "".join(out)


def _wires(sky: Sky, y: float, poles: list[float], top: float) -> str:
    """Overhead wires on their masts: the line every Mumbai local runs under."""
    masts = "".join(
        f'<rect x="{p - 5:.0f}" y="{top:.0f}" width="10" height="{y - top:.0f}"/>'
        f'<rect x="{p - 5:.0f}" y="{top + 14:.0f}" width="120" height="7"/>'
        for p in poles
    )
    return (
        f'<g fill="{sky.near}">{masts}</g>'
        f'<path d="M0 {top + 40:.0f} H{W} M0 {top + 62:.0f} H{W}" stroke="{sky.near}" '
        f'stroke-width="3" opacity=".8"/>'
    )


def _board(name: str, code: str, x: float, y: float) -> str:
    """The yellow station board, with the name in black, as on every platform. Long names
    go on two lines; the board stays inside the picture."""
    words = name.split()
    if len(name) > 18 and len(words) > 1:
        cut = min(range(1, len(words)), key=lambda i: abs(len(" ".join(words[:i])) - len(name) / 2))
        lines = [" ".join(words[:cut]), " ".join(words[cut:])]
    else:
        lines = [name]
    longest = max(len(line) for line in lines)
    size = 74 if longest <= 12 else 62 if longest <= 18 else 50
    width = min(W - 120, max(520, longest * size * 0.6 + 120))
    height = 110 + size * 1.05 * len(lines)
    left = min(max(x - width / 2, 60), W - 60 - width)
    text = "".join(
        f'<text x="{width / 2:.0f}" y="{40 + size * (0.85 + 1.05 * i):.0f}" text-anchor="middle" '
        f'font-family="Arial, Helvetica, sans-serif" font-weight="700" font-size="{size}" '
        f'fill="#14122e">{escape(line)}</text>'
        for i, line in enumerate(lines)
    )
    return (
        f'<g transform="translate({left:.0f} {y:.0f})">'
        f'<rect x="{width * 0.18:.0f}" y="-60" width="10" height="64" fill="#1a1240"/>'
        f'<rect x="{width * 0.82 - 10:.0f}" y="-60" width="10" height="64" fill="#1a1240"/>'
        f'<rect width="{width:.0f}" height="{height:.0f}" rx="10" fill="#ffd43b" '
        f'stroke="#1a1240" stroke-width="8"/>{text}'
        f'<text x="{width / 2:.0f}" y="{height - 26:.0f}" text-anchor="middle" '
        f'font-family="Arial, sans-serif" font-weight="700" font-size="28" letter-spacing="6" '
        f'fill="#14122e">{escape(code)}</text>'
        "</g>"
    )


def _platform_scene(name: str, code: str, sky: Sky, rng: random.Random) -> list[str]:
    out = [_sun(sky, rng.uniform(300, 1300), rng.uniform(330, 470), rng.uniform(80, 130))]
    out.append(_skyline(rng, sky, HORIZON, 260, sky.far, lit=False, opacity=0.8))
    out.append(_skyline(rng, sky, HORIZON + 40, 200, sky.near, lit=sky.name in ("night", "dusk")))
    out.append(f'<rect y="{HORIZON + 38}" width="{W}" height="{H}" fill="{sky.near}"/>')
    out.append(_train(-60 + rng.uniform(-200, 0), 640, 1900, 6, sky))
    # The platform edge, its yellow line, and the canopy overhead on its columns.
    out.append(
        f'<path d="M0 820 H{W} V{H} H0 Z" fill="{sky.near}"/>'
        f'<rect y="820" width="{W}" height="12" fill="#ffd43b" opacity=".9"/>'
    )
    cols = "".join(f'<rect x="{x}" y="250" width="22" height="580"/>' for x in range(120, W, 340))
    out.append(
        f'<g fill="{sky.near}">{cols}'
        f'<path d="M-20 170 L{W + 20} 120 L{W + 20} 260 L-20 290 Z"/></g>'
    )
    out.append(f'<path d="M-20 290 L{W + 20} 260" stroke="{sky.accent}" stroke-width="6"/>')
    out.append(_board(name, code, W / 2, 380))
    out.append(f'<rect y="{H - 260}" width="{W}" height="260" fill="url(#fade)"/>')
    return out


def _city_scene(name: str, code: str, sky: Sky, rng: random.Random) -> list[str]:
    out = [_sun(sky, rng.uniform(500, 1100), 470, rng.uniform(130, 190))]
    out.append(_skyline(rng, sky, HORIZON, 330, sky.far, lit=False, opacity=0.75))
    out.append(_skyline(rng, sky, HORIZON + 20, 240, sky.near, lit=True))
    # Water below the city: the Arabian Sea, or a creek.
    stripes = "".join(
        f'<rect x="{rng.uniform(-100, W):.0f}" y="{y}" width="{rng.uniform(120, 420):.0f}" '
        f'height="4" fill="{sky.sun}" opacity="{0.15 + 0.4 * (y - 700) / 300:.2f}"/>'
        for y in range(700, H, 22)
    )
    out.append(f'<rect y="{HORIZON + 18}" width="{W}" height="{H}" fill="{sky.water}"/>{stripes}')
    # A viaduct across the water with the train on it.
    arches = "".join(
        f'<path d="M{x} 800 V{H} H{x + 30} V830 Q{x + 95} 760 {x + 160} 830 '
        f'V{H} H{x + 190} V800 Z"/>'
        for x in range(-40, W, 190)
    )
    out.append(f'<g fill="{sky.near}"><rect y="770" width="{W}" height="40"/>{arches}</g>')
    out.append(_train(rng.uniform(-300, 200), 662, 1500, 5, sky, h=104))
    out.append(_palm(rng.uniform(60, 260), 830, 520, sky.near, 40))
    out.append(_palm(rng.uniform(1300, 1520), 840, 560, sky.near, -50))
    return out


def _tracks_scene(name: str, code: str, sky: Sky, rng: random.Random) -> list[str]:
    vx, hz = W / 2 + rng.uniform(-150, 150), 560
    out = [_sun(sky, vx + rng.uniform(-260, 260), 420, rng.uniform(70, 110))]
    out.append(_skyline(rng, sky, hz, 220, sky.far, lit=False, opacity=0.85))
    out.append(_skyline(rng, sky, hz + 10, 140, sky.near, lit=sky.name != "monsoon"))
    out.append(f'<rect y="{hz + 8}" width="{W}" height="{H}" fill="{sky.near}"/>')
    # Four rails running to the vanishing point, with sleepers closing up into the distance.
    rails = "".join(
        f'<path d="M{vx + off * 0.02:.0f} {hz + 10} L{vx + off:.0f} {H}"/>'
        for off in (-900, -560, 300, 640)
    )
    sleepers = "".join(
        f'<path d="M{vx - 900 * t:.0f} {hz + 10 + (H - hz) * t:.0f} '
        f'H{vx + 640 * t:.0f}" stroke-width="{2 + 10 * t:.1f}"/>'
        for t in (k * k / 196 for k in range(2, 15))
    )
    out.append(
        f'<g stroke="{sky.accent}" stroke-width="6" opacity=".9">{rails}</g>'
        f'<g stroke="{sky.far}" opacity=".7">{sleepers}</g>'
    )
    # Masts shrinking towards the horizon.
    masts = []
    for t in (1.0, 0.62, 0.4, 0.26, 0.17):
        for side in (-1, 1):
            x = vx + side * 860 * t
            base = hz + (H - hz) * t
            masts.append(
                f'<rect x="{x - 8 * t:.0f}" y="{base - 520 * t:.0f}" width="{16 * t:.1f}" '
                f'height="{520 * t:.0f}"/>'
            )
            masts.append(
                f'<rect x="{min(x, x - side * 300 * t):.0f}" y="{base - 500 * t:.0f}" '
                f'width="{300 * t:.0f}" height="{9 * t:.1f}"/>'
            )
    out.append(f'<g fill="{sky.near}">{"".join(masts)}</g>')
    # A train coming in, head on, headlight burning.
    t = 0.34
    tw, th = 520 * t, 560 * t
    tx, ty = vx - 130 * t - tw / 2 + 60, hz + (H - hz) * t - th
    out.append(
        f'<circle cx="{tx + tw / 2:.0f}" cy="{ty + th * 0.2:.0f}" r="{tw * 0.9:.0f}" '
        'fill="url(#glow)"/>'
        f'<rect x="{tx:.0f}" y="{ty:.0f}" width="{tw:.0f}" height="{th:.0f}" '
        f'rx="{tw * 0.12:.0f}" fill="#f4ecdf"/>'
        f'<rect x="{tx + tw * 0.1:.0f}" y="{ty + th * 0.12:.0f}" width="{tw * 0.8:.0f}" '
        f'height="{th * 0.28:.0f}" rx="8" fill="{sky.near}"/>'
        f'<rect x="{tx:.0f}" y="{ty + th * 0.58:.0f}" width="{tw:.0f}" '
        f'height="{th * 0.1:.0f}" fill="{sky.accent}"/>'
        f'<circle cx="{tx + tw / 2:.0f}" cy="{ty + th * 0.48:.0f}" r="{tw * 0.06:.0f}" '
        'fill="#fff8d6"/>'
    )
    # The board up on its post, clear of the page title that sits along the bottom.
    out.append(_board(name, code, 300 if vx > W / 2 else W - 300, 170))
    return out


SCENES = (_platform_scene, _city_scene, _tracks_scene)
SCENE_NAMES = ("on the platform", "the line crossing the city", "the tracks running in")


def station_scene(code: str, name: str, scene: int) -> str:
    """Scene 0, 1 or 2 for a station, as an SVG document."""
    sky = sky_for(code, scene)
    rng = _rng(code, str(scene))
    label = f"{name}: an illustration of {SCENE_NAMES[scene]}, at {sky.name}"
    body = SCENES[scene](name, code, sky, rng)
    return "".join([*_head(sky, label), *body, "</svg>"])


def hero_scene(key: str) -> str:
    """A wide city-and-train scene for a page's header, without a station board."""
    sky = {
        "trip": SKIES[0],
        "patterns": SKIES[2],
        "lines": SKIES[1],
        "metro": SKIES[4],
        "stations": SKIES[3],
    }.get(key, SKIES[0])
    rng = _rng("hero", key)
    out = [
        _sun(sky, 1150, 430, 150),
        _skyline(rng, sky, HORIZON, 340, sky.far, lit=False, opacity=0.8),
        _skyline(rng, sky, HORIZON + 30, 250, sky.near, lit=True),
        f'<rect y="{HORIZON + 28}" width="{W}" height="{H}" fill="{sky.near}"/>',
        _train(-120, 690, 1300, 4, sky, h=96),
        _palm(1420, 860, 560, sky.near, -40),
        _wires(sky, 820, [80, 760, 1440], 560),
    ]
    return "".join([*_head(sky, ""), *out, "</svg>"]).replace(
        'role="img" aria-label=""', 'aria-hidden="true"'
    )
