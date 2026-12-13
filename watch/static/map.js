// The map page: every ship of /v1/positions on a Leaflet map, and the track of the ship that was
// clicked. The README, The map page, says what it does, and What watch serves what the API answers.
"use strict";

const ASK_EVERY_MS = 2000;
// A request that takes longer than this counts as failed, so the page never waits in silence.
const GIVE_UP_MS = 5000;
// watch reads the positions every 2 seconds. When read_at stands still for this long, the
// database does not answer and these are the positions from before.
const LATE_AFTER_MS = 10000;
// With no ships yet the map shows the Gulf of Finland.
const GULF_OF_FINLAND = [[59.2, 21.5], [60.8, 30.3]];
// The first view shows the ships in here. A few ships report from far inland in Russia, and
// fitting them in too would make the Baltic small.
const BALTIC = L.latLngBounds([[53.5, 9], [66.5, 30.5]]);

// Half steps of zoom let the first view come closer than whole steps would.
const map = L.map("map", { preferCanvas: true, zoomSnap: 0.5 }).fitBounds(GULF_OF_FINLAND);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 18,
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
}).addTo(map);
map.attributionControl.addAttribution(
  'Reports: <a href="https://www.digitraffic.fi/en/marine-traffic/">Fintraffic / digitraffic.fi</a>, ' +
  '<a href="https://creativecommons.org/licenses/by/4.0/">CC 4.0 BY</a>');

const state = document.getElementById("state");
const markers = new Map();  // mmsi -> circle marker, with the ship's latest position in .ship
let newest = 0;             // the newest report time in the last answer
let placed = false;         // whether the map has moved to the ships yet
let lastRead = null;
let lastReadChanged = Date.now();
let track = null;           // { mmsi, line } of the clicked ship

const clock = (seconds) => new Date(seconds * 1000).toISOString().slice(11, 19) + " UTC";
const valid = (s) => Math.abs(s.lat) <= 90 && Math.abs(s.lon) <= 180;

// The reports of a replayed recording run ahead of the clock, so a report's age is measured
// against the newest report in the answer and never against the browser's clock.
function age(ship) {
  const behind = newest - ship.time;
  if (behind < 60) return "newest";
  if (behind < 3600) return Math.round(behind / 60) + " min before the newest";
  return (behind / 3600).toFixed(1) + " h before the newest";
}

function describe(marker) {
  const s = marker.ship;
  const knots = s.sog == null ? "unknown" : s.sog.toFixed(1) + " kn";
  const course = s.cog == null ? "unknown" : s.cog.toFixed(1) + "°";
  return '<div class="ship"><b>MMSI ' + s.mmsi + "</b><br>Speed " + knots + "<br>Course " + course +
    "<br>Report " + clock(s.time) + " (" + age(s) + ")</div>";
}

function look(ship) {
  // Ships silent for more than 10 minutes, measured against the newest report, are grey.
  const silent = newest - ship.time > 600;
  return { radius: 4, weight: 1, color: silent ? "#7b8794" : "#0b4f8a",
    fillColor: silent ? "#cbd2d9" : "#2f80ed", fillOpacity: 0.85 };
}

function show(ships) {
  const seen = new Set();
  for (const ship of ships) {
    if (!valid(ship)) continue;
    seen.add(ship.mmsi);
    let marker = markers.get(ship.mmsi);
    if (marker) {
      // A ship already on the map moves. Nothing is drawn again from scratch.
      marker.setLatLng([ship.lat, ship.lon]);
    } else {
      marker = L.circleMarker([ship.lat, ship.lon]).addTo(map);
      marker.bindTooltip(describe, { direction: "top" });
      marker.on("click", () => showTrack(ship.mmsi));
      markers.set(ship.mmsi, marker);
    }
    marker.ship = ship;
    marker.setStyle(look(ship));
    if (marker.isTooltipOpen()) marker.getTooltip().update();  // describe() runs again
  }
  for (const [mmsi, marker] of markers) {
    if (!seen.has(mmsi)) { marker.remove(); markers.delete(mmsi); }
  }
  // The track goes on to where its ship is now.
  if (track && markers.has(track.mmsi)) {
    const ship = markers.get(track.mmsi).ship;
    if (ship.time > track.until) { track.line.addLatLng([ship.lat, ship.lon]); track.until = ship.time; }
  }
  if (!placed && seen.size > 0) {
    const inBaltic = [...seen].map((mmsi) => markers.get(mmsi).getLatLng()).filter((p) => BALTIC.contains(p));
    map.fitBounds(inBaltic.length ? L.latLngBounds(inBaltic) : BALTIC, { padding: [20, 20] });
    placed = true;
  }
}

async function ask(path) {
  const answer = await fetch(path, { signal: AbortSignal.timeout(GIVE_UP_MS) });
  if (!answer.ok) throw new Error("status " + answer.status);
  return answer.json();
}

async function showTrack(mmsi) {
  if (track) track.line.remove();
  const line = L.polyline([], { color: "#d9480f", weight: 3 }).addTo(map);
  track = { mmsi, line, until: Infinity };
  try {
    const { positions } = await ask("/v1/ships/" + mmsi + "/track?minutes=60");
    if (track.line !== line) return;  // another ship was clicked in the meantime
    line.setLatLngs(positions.filter(valid).map((p) => [p.lat, p.lon]));
    track.until = positions.length ? positions[positions.length - 1].time : 0;
  } catch (error) {
    if (track.line === line) { line.remove(); track = null; }
    say("No track for " + mmsi + ": " + error.message + ".", true);
  }
}

function say(text, late) {
  state.textContent = text;
  state.className = late ? "late" : "";
}

async function refresh() {
  try {
    const { read_at, ships } = await ask("/v1/positions");
    newest = ships.reduce((most, s) => Math.max(most, s.time), 0);
    if (read_at !== lastRead) { lastRead = read_at; lastReadChanged = Date.now(); }
    show(ships);
    const late = Date.now() - lastReadChanged >= LATE_AFTER_MS;
    say(markers.size + " ships. Positions read at " + clock(read_at) +
      (late ? ", and not since. The ships stay where they were last seen." : "."), late);
  } catch (error) {
    say("No new positions: " + error.message + ". The ships stay where they were last seen.", true);
  } finally {
    setTimeout(refresh, ASK_EVERY_MS);
  }
}

refresh();
