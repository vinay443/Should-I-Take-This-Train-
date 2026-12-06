// Local railways: every Mumbai suburban line (/lines) and one line's page (/lines/<key>).
// Reads /api/lines and /api/lines/<key>; the navigation itself comes with the page.
"use strict";

const $ = (id) => document.getElementById(id);

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k === "colour") node.style.setProperty("--line-colour", v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  node.append(...children.flat().filter((c) => c != null && c !== false));
  return node;
}

const count = (n, one, many) => `${n.toLocaleString("en-IN")} ${n === 1 ? one : many}`;
const dot = () => el("span", { class: "dot", "aria-hidden": "true" });

function fail(text) {
  $("subtitle").textContent = "";
  const message = $("message");
  message.textContent = text;
  message.hidden = false;
}

// Set when the service worker answered from its copy because the PC couldn't be reached.
let offline = false;

async function getJSON(url) {
  const response = await fetch(url);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.error || `The app answered ${response.status}.`);
  if (response.headers.get("X-Sitt-Offline")) offline = true;
  return body;
}

const NOT_LIVE = " Not live: the app on your PC can't be reached, so this is the copy kept on this device.";

function statusText(line) {
  return line.loaded ? `${count(line.trains, "train", "trains")} loaded` : "No timetable yet";
}

async function showAll() {
  const lines = await getJSON("/api/lines");
  const loaded = lines.filter((line) => line.loaded).length;
  $("subtitle").textContent =
    `${lines.length} suburban lines. ${loaded ? `Trips can be planned on ${loaded} of them.` : "No timetable is loaded yet."}${offline ? NOT_LIVE : ""}`;
  $("line-grid").replaceChildren(...lines.map((line) =>
    el("li", {},
      el("a", { class: "line-card", href: `/lines/${line.key}`, colour: line.colour },
        el("span", { class: "line-name" }, dot(), line.name),
        el("span", { class: "line-route", text: line.route }),
        el("span", { class: line.loaded ? "status on" : "status", text: statusText(line) })))));
  $("all-lines").hidden = false;
}

function fact(label, value) {
  return el("div", { class: "fact" }, el("dt", { text: label }), el("dd", { text: value }));
}

async function showOne(key) {
  const line = await getJSON(`/api/lines/${encodeURIComponent(key)}`);
  document.title = `${line.name} · Should I take this train?`;
  $("hero").style.setProperty("--line-colour", line.colour);
  $("eyebrow").replaceChildren(dot(), line.railway);
  $("eyebrow").hidden = false;
  $("title").textContent = line.name;
  $("subtitle").textContent = line.route + (offline ? `.${NOT_LIVE}` : "");

  $("facts").replaceChildren(
    fact("Trains", line.trains.toLocaleString("en-IN")),
    fact("Fast / slow", line.loaded ? `${line.fast} / ${line.slow}` : "–"),
    fact("Stations", line.stations.toLocaleString("en-IN")));

  const note = $("line-note");
  if (line.loaded) {
    note.replaceChildren(
      el("p", { text: `The timetable for the ${line.name} is loaded: ${count(line.trains, "train", "trains")} over ${count(line.stations, "station", "stations")}, so the trip planner can compare its trains.` }),
      el("p", {}, el("a", { class: "primary cta", href: "/", text: "Plan a trip" })));
  } else {
    note.replaceChildren(
      el("p", { text: `No timetable for the ${line.name} is loaded yet, so trips on it can't be planned here.` }),
      el("p", {}, "To add it, convert its timetable to the app's CSV format (see ",
        el("code", { text: "docs/timetable-format.md" }), ") and load it on the PC with ",
        el("code", { text: `--line ${line.key}` }), "."));
  }
  if (line.station_list.length) {
    const track = $("track");
    track.style.setProperty("--line-colour", line.colour);
    track.replaceChildren(...line.station_list.map((station) =>
      el("li", {}, station.name, el("small", { text: station.code }))));
    track.hidden = false;
    $("stations-heading").hidden = false;
  }
  $("one-line").hidden = false;
}

const parts = location.pathname.split("/").filter(Boolean); // ["lines"] or ["lines", key]
(parts.length > 1 ? showOne(decodeURIComponent(parts[1])) : showAll()).catch((error) => {
  const what = parts.length > 1 ? "This line's details come" : "The line list comes";
  fail(navigator.onLine === false || error instanceof TypeError
    ? `Can't reach the app on your PC right now. ${what} back as soon as it's running.`
    : error.message);
});
