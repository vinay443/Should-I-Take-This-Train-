// Stations: the list (/stations) and one station's page (/stations/<code>), whose pictures
// play as a slow slideshow behind its name. Reads /api/stations and /api/stations/<code>.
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

let offline = false;
async function getJSON(url) {
  const response = await fetch(url);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.error || `The app answered ${response.status}.`);
  if (response.headers.get("X-Sitt-Offline")) offline = true;
  return body;
}

function fail(text) {
  const message = $("message");
  message.textContent = text;
  message.hidden = false;
}

const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;

// ---- the list ----

async function showList() {
  const [stations, lines] = await Promise.all([getJSON("/api/stations"), getJSON("/api/lines")]);
  const colour = Object.fromEntries(lines.map((line) => [line.key, line.colour]));
  // A station on several lines is listed once; its own line decides its dot.
  const seen = new Set();
  const unique = stations.filter((s) => !seen.has(s.code) && seen.add(s.code));
  $("list-summary").textContent =
    `${unique.length} stations. Pick one to see its next trains.` +
    (offline ? " Not live: this is the copy kept on this device." : "");
  const version = document.body.dataset.version; // pictures are fixed for a version
  $("station-grid").replaceChildren(...unique.map((station) =>
    el("li", { "data-find": `${station.name} ${station.code}`.toLowerCase() },
      el("a", { class: "station-tile", href: `/stations/${encodeURIComponent(station.code)}`, colour: colour[station.line] || null, title: station.photo_credit || null },
        // Its day photo if there is one; otherwise the drawn city scene (no board under the name).
        tileImage(station, `/art/station/${encodeURIComponent(station.code)}/1.svg?v=${version}`),
        el("span", { class: "tile-name", text: station.name }),
        el("span", { class: "tile-code" }, el("span", { class: "dot", "aria-hidden": "true" }), station.code)))));
  $("station-list").hidden = false;
  showTileCredits(unique);

  $("station-filter").addEventListener("input", (event) => {
    const query = event.target.value.trim().toLowerCase();
    let shown = 0;
    for (const item of $("station-grid").children) {
      const match = !query || item.dataset.find.includes(query);
      item.hidden = !match;
      shown += match;
    }
    $("no-match").hidden = shown > 0;
  });
}

/** A tile's picture: its photo, else (offline, or blocked) its drawing, else nothing (the
 * tile's own colour shows). */
function tileImage(station, drawn) {
  const img = el("img", { src: station.photo || drawn, alt: "", loading: "lazy", decoding: "async", referrerpolicy: "no-referrer" });
  img.addEventListener("error", () => {
    if (img.getAttribute("src") !== drawn) img.src = drawn;
    else img.remove();
  });
  return img;
}

/** Who took each tile's photo, with the licence and the photo's Commons page. */
function showTileCredits(stations) {
  const credited = stations.filter((s) => s.photo_credit_info && s.photo_credit_info.page);
  $("tile-credits").hidden = !credited.length;
  $("tile-credit-list").replaceChildren(...credited.map((s) => {
    const c = s.photo_credit_info;
    return el("li", {}, `${s.name}: `, c.author || "unknown", ", ",
      c.licence_url ? el("a", { href: c.licence_url, rel: "noopener", target: "_blank", text: c.licence }) : (c.licence || ""),
      ", ", el("a", { href: c.page, rel: "noopener", target: "_blank", text: "Wikimedia Commons" }));
  }));
}

// ---- one station ----

let tints = [];

function showCredit(credit, tinted = false) {
  const line = $("photo-credit");
  if (!credit) { line.hidden = true; return; }
  // Commons photos are free to use with the photographer, the licence (linked) and the
  // source named.
  const licence = credit.licence_url
    ? el("a", { href: credit.licence_url, rel: "noopener", target: "_blank", text: credit.licence })
    : credit.licence || "";
  line.title = credit.title ? credit.title.replace(/^File:/, "") : "";
  line.replaceChildren("Photo: ", credit.author || "unknown", ", ", licence, ", ",
    el("a", { href: credit.page, rel: "noopener", target: "_blank", text: "Wikimedia Commons" }),
    // No real night photo of this station yet: its day photo, darkened for the evening.
    tinted ? " (day photo, night tint)" : "");
  line.hidden = false;
}

function slideshow(urls, drawn, name, credits = [], srcsets = [], tinted = []) {
  const holder = $("slides");
  tints = tinted;
  showCredit(credits[0], tints[0]);
  holder.classList.toggle("tinted", Boolean(tinted[0]));
  const slides = urls.map((url, i) => {
    const img = el("img", {
      src: url, srcset: srcsets[i] || null, sizes: srcsets[i] ? "100vw" : null,
      referrerpolicy: "no-referrer",
      alt: i === 0 ? `Picture of ${name}` : "",
      class: ["slide", i === 0 ? "on" : "", tinted[i] ? "tint" : ""].filter(Boolean).join(" "),
      decoding: "async", loading: i === 0 ? "eager" : "lazy",
    });
    // A photo that won't load (offline, or a broken file) gives way to a drawing.
    // Once a photo shows, fetch its drawing too, so the service worker keeps it for
    // offline use (the photo itself comes from Wikimedia and isn't kept).
    img.addEventListener("load", () => {
      if (!drawn.includes(img.getAttribute("src"))) fetch(drawn[i % drawn.length]).catch(() => {});
    }, { once: true });
    img.addEventListener("error", () => {
      if (drawn.includes(img.getAttribute("src"))) { img.style.visibility = "hidden"; return; }
      img.removeAttribute("srcset");
      img.classList.remove("tint");
      tints[i] = false;
      if (img.classList.contains("on")) holder.classList.remove("tinted");
      img.src = drawn[i % drawn.length];
      credits[i] = null; // a drawing carries no photo credit
      if (img.classList.contains("on")) showCredit(null);
    }, { once: true });
    return img;
  });
  holder.replaceChildren(...slides);
  if (slides.length < 2) return;

  const dots = urls.map((_, i) => el("i", { class: i === 0 ? "on" : null }));
  $("slide-dots").replaceChildren(...dots);
  $("slide-controls").hidden = false;
  let index = 0;
  let paused = reduceMotion; // with reduced motion the first picture simply stays
  const button = $("slide-pause");
  const label = () => {
    button.textContent = paused ? "Play pictures" : "Pause pictures";
    button.setAttribute("aria-pressed", String(paused));
  };
  label();
  button.addEventListener("click", () => { paused = !paused; label(); });
  setInterval(() => {
    if (paused || document.hidden) return; // nothing changes in a background tab
    slides[index].classList.remove("on");
    dots[index].classList.remove("on");
    index = (index + 1) % slides.length;
    slides[index].classList.add("on");
    dots[index].classList.add("on");
    showCredit(credits[index], tints[index]);
    holder.classList.toggle("tinted", Boolean(tints[index]));
  }, 6000);
}

function fact(label, value) {
  return el("div", { class: "fact" }, el("dt", { text: label }), el("dd", { text: value }));
}

function setUpFindPhotos(station) {
  const box = $("find-photos");
  box.hidden = station.photos || offline;
  if (box.hidden) return;
  const button = $("find-photos-button");
  button.addEventListener("click", async () => {
    button.disabled = true;
    button.textContent = "Looking on Wikimedia Commons…";
    try {
      const response = await fetch(`/api/stations/${encodeURIComponent(station.code)}/photos`, { method: "POST" });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.error || "Couldn't reach Wikimedia Commons.");
      if (!body.found.length) {
        $("find-photos-text").textContent = "No suitable photo of this station is on Wikimedia Commons yet, so the drawings stay.";
        button.hidden = true;
        return;
      }
      location.reload(); // show them
    } catch (error) {
      $("find-photos-text").textContent = `${error.message} The drawings stay for now.`;
      button.disabled = false;
      button.textContent = "Try again";
    }
  });
}

async function showStation(code) {
  const station = await getJSON(`/api/stations/${encodeURIComponent(code)}`);
  document.title = `${station.name} · Should I take this train?`;
  $("list-hero").hidden = true;
  $("poster").hidden = false;
  $("station-name").textContent = station.name;
  $("station-code").textContent = station.code;
  $("poster-lines").replaceChildren(...station.lines.map((line) =>
    el("a", { class: "line-chip", href: `/lines/${line.key}`, colour: line.colour },
      el("span", { class: "dot", "aria-hidden": "true" }), line.name)));
  slideshow(station.slides, station.drawn || [], station.name, station.credits || [],
    station.srcsets || [], station.tints || []);
  setUpFindPhotos(station);

  const [first, last] = station.first_last || ["–", "–"];
  $("station-facts").replaceChildren(
    fact("Trains today", station.trains_today.toLocaleString("en-IN")),
    fact("First train", first),
    fact("Last train", last));
  $("plan-from").href = `/?from=${encodeURIComponent(station.code)}`;

  const list = $("departures");
  if (station.departures.length) {
    list.replaceChildren(...station.departures.map((d) =>
      el("li", { class: "departure" },
        el("span", { class: "d-time" }, d.time, d.day === "tomorrow" ? el("small", { text: "tomorrow" }) : null),
        el("span", { class: d.type === "fast" ? "t-kind fast" : "t-kind" },
          el("span", { "aria-hidden": "true", text: d.type === "fast" ? "F" : "S" }),
          el("span", { class: "sr-only", text: d.type })),
        el("span", { class: "d-toward" }, el("strong", { text: d.toward }),
          // The train's name, when it says more than where it's going.
          d.train !== d.toward ? el("small", { text: d.train }) : null))));
  } else {
    list.replaceChildren(el("li", { class: "departure empty", text: "No trains leave from here in the loaded timetable." }));
  }
  if (offline) {
    // A kept copy can be old: say when it's from, and leave out trains that have gone.
    const [day, time] = station.as_of.split(" ");
    $("next-note").textContent = `Not live: the app on your PC can't be reached, so this is the copy kept on this device from ${time} on ${day}.`;
    const now = new Date();
    const today = now.toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
    const clock = now.toLocaleTimeString("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit" });
    if (day === today) {
      for (const item of [...list.children]) {
        const shown = item.querySelector(".d-time");
        if (shown && !shown.querySelector("small") && shown.firstChild.textContent < clock) item.remove();
      }
    }
  }
  $("station-one").hidden = false;
}

const parts = location.pathname.split("/").filter(Boolean); // ["stations"] or ["stations", code]
(parts.length > 1 ? showStation(decodeURIComponent(parts[1])) : showList()).catch((error) => {
  fail(navigator.onLine === false || error instanceof TypeError
    ? "Can't reach the app on your PC right now. Stations come back as soon as it's running."
    : error.message);
});
