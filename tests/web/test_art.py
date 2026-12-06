"""The drawn station pictures and page headers (sitt.web.art)."""

import xml.etree.ElementTree as ET

from sitt.web import art


def test_each_station_gets_three_valid_scenes_that_never_change():
    for scene in range(3):
        svg = art.station_scene("DR", "Dadar", scene)
        root = ET.fromstring(svg)
        assert root.tag.endswith("svg") and root.get("aria-label").startswith("Dadar:")
        assert svg == art.station_scene("DR", "Dadar", scene)  # same station, same picture
        assert len(svg) < 20_000  # light enough for a phone
    skies = {art.sky_for("DR", scene).name for scene in range(3)}
    assert len(skies) == 3  # three different skies


def test_names_are_escaped_and_long_ones_wrap_onto_two_lines():
    svg = art.station_scene("XX", "Bandra & <Khar> Road", 0)
    ET.fromstring(svg)  # still valid XML
    quoted = ET.fromstring(art.station_scene("XX", 'A" onload="alert(1)', 0))
    assert quoted.get("onload") is None and quoted.get("aria-label").startswith('A" onload')
    assert "Bandra &amp; &lt;Khar&gt; Road" in svg
    long = art.station_scene("CSMT", "Chhatrapati Shivaji Maharaj Terminus", 0)
    texts = [t.text for t in ET.fromstring(long).iter("{http://www.w3.org/2000/svg}text")]
    assert "Chhatrapati Shivaji" in texts and "Maharaj Terminus" in texts


def test_page_headers_are_decorative():
    for key in ("trip", "stations", "patterns", "lines", "metro"):
        root = ET.fromstring(art.hero_scene(key))
        assert root.get("aria-hidden") == "true" and root.get("aria-label") is None
