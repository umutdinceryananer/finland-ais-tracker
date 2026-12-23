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

// From this zoom on a ship that lies still has a sign beside its dot. Further out the signs would
// cover each other.
const SIGNS_FROM_ZOOM = 9;
// What a ship says it is doing, in AIS's numbers.
const AT_ANCHOR = 1;
const MOORED = 5;
// The crew sets that by hand and may forget to change it, so a ship that sails gets no sign. A
// ship at anchor swings around it with up to 2 knots.
const STILL_KNOTS = 2;
const draw = (lines) => '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" ' +
  'stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">' + lines + "</svg>";
const SIGNS = {
  anchor: { text: "At anchor", html: draw(
    '<circle cx="8" cy="3" r="1.5"/><path d="M8 4.5V14M5 7h6M2.5 9.5C3 12.5 5.5 14 8 14s5-1.5 5.5-4.5"/>') },
  port: { text: "In port, moored", html: draw(
    '<path d="M1.5 9h9l-1.2 4H3zM4 9V5.5h3.5V9M13.5 2v12"/>') },
  unknown: { text: "Speed not reported", html: "?" },
};

const state = document.getElementById("state");
const markers = new Map();  // mmsi -> circle marker, with the ship's latest position in .ship
const signs = new Map();    // mmsi -> the sign beside the dot, with its name in .kind
const signLayer = L.layerGroup();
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

// A ship that does not know its speed or course sends 102.3 knots or 360 degrees instead.
const speed = (ship) => (ship.sog == null || ship.sog > 102.2 ? null : ship.sog);
const course = (ship) => (ship.cog == null || ship.cog >= 360 ? null : ship.cog);

function signOf(ship) {
  const knots = speed(ship);
  const still = knots == null || knots < STILL_KNOTS;
  if (still && ship.nav_status === AT_ANCHOR) return "anchor";
  if (still && ship.nav_status === MOORED) return "port";
  return knots == null ? "unknown" : null;
}

function showSign(ship) {
  const kind = signOf(ship);
  let sign = signs.get(ship.mmsi);
  if (sign && sign.kind !== kind) { signLayer.removeLayer(sign); signs.delete(ship.mmsi); sign = null; }
  if (!kind) return;
  if (sign) { sign.setLatLng([ship.lat, ship.lon]); return; }
  sign = L.marker([ship.lat, ship.lon], { interactive: false, keyboard: false,
    icon: L.divIcon({ className: "sign " + kind, html: SIGNS[kind].html, iconSize: [18, 18], iconAnchor: [-6, 9] }) });
  sign.kind = kind;
  signs.set(ship.mmsi, sign);
  signLayer.addLayer(sign);
}

// What the signs mean, in the corner of the map while they are shown.
const legend = L.control({ position: "bottomleft" });
legend.onAdd = () => {
  const box = L.DomUtil.create("div", "legend");
  box.innerHTML = Object.entries(SIGNS).map(([kind, { text, html }]) =>
    '<div><span class="sign ' + kind + '">' + html + "</span>" + text + "</div>").join("");
  return box;
};

function showOrHideSigns() {
  const close = map.getZoom() >= SIGNS_FROM_ZOOM;
  if (close === map.hasLayer(signLayer)) return;
  if (close) { signLayer.addTo(map); legend.addTo(map); } else { signLayer.remove(); legend.remove(); }
}
map.on("zoomend", showOrHideSigns);

function describe(marker) {
  const s = marker.ship;
  const knots = speed(s) == null ? "not reported" : speed(s).toFixed(1) + " kn";
  const degrees = course(s) == null ? "not reported" : course(s).toFixed(1) + "°";
  const kind = signOf(s);
  const doing = kind === "anchor" || kind === "port" ? "<br>" + SIGNS[kind].text : "";
  return '<div class="ship"><b>MMSI ' + s.mmsi + "</b>" + doing + "<br>Speed " + knots + "<br>Course " + degrees +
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
    showSign(ship);
    if (marker.isTooltipOpen()) marker.getTooltip().update();  // describe() runs again
  }
  for (const [mmsi, marker] of markers) {
    if (seen.has(mmsi)) continue;
    marker.remove();
    markers.delete(mmsi);
    if (signs.has(mmsi)) { signLayer.removeLayer(signs.get(mmsi)); signs.delete(mmsi); }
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
