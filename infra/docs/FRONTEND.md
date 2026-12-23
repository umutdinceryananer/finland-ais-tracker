# Frontend guide

## Overview
The Ship Tracker shows every ship in the Baltic Sea on a live map. The frontend talks to one service, `watch`,
which serves a small read-only JSON API and the map page itself. There is no login, no WebSocket and no build
step: the current page is plain HTML and JavaScript with Leaflet.

## Base URLs and ports
| Where | URL | Notes |
|---|---|---|
| Production | `https://ships.yananer.dev:8443` | HTTPS on 8443, because TalTech blocks 80 and 443. Reachable only from TalTech's network |
| Staging | `https://staging.ships.yananer.dev:8443` | Every merge to `main` of watch lands here |
| Laptop | `http://localhost:8080` | `WATCH_DEMO=1 python -m watch`, see "Run locally" |

Only these paths reach watch through Traefik: `/`, `/static/...`, `/v1/positions`, `/v1/ships/...`.
`/docs` (interactive API page) works only locally.

## Endpoints
### `GET /v1/positions` — the latest position of every ship
```json
{"read_at": 1796436187,
 "ships": [{"mmsi": 230111111, "time": 1796436180, "lat": 59.775364, "lon": 24.35533,
            "sog": 9.2, "cog": 77.6, "heading": 78}]}
```
- About 750 ships with the real recording. A ship stays in the list after it goes silent.
- `503` with `Retry-After: 1` only right after watch starts, before its first database read.
- Gzipped if the browser sends `Accept-Encoding: gzip` (browsers do).

### `GET /v1/ships/{mmsi}/track?minutes=60` — one ship's recent positions
```json
{"mmsi": 230111111,
 "positions": [{"time": 1796434380, "lat": 59.741203, "lon": 24.201877, "sog": 9.1, "cog": 77.2, "heading": 78}]}
```
- Oldest first. `minutes` is 1–1440, default 60, counted back from the ship's own newest report.
- At most 5,000 positions (the newest ones). Unknown ship: empty list, status 200.

### `GET /` — the map page; its files are under `/static/`

## Live updates
Polling only. watch rereads the database every 2 seconds and keeps the answer in memory, so poll
`/v1/positions` every 2 s; polling more often gives nothing new. The map page (watch!4) does exactly this, and
moves existing markers instead of redrawing them.

**Freshness:** `read_at` is when watch last read the database. If it stops changing (e.g. ~10 s), the database is
away (failover) and the positions are old; show that, and keep the ships on the map.

**Times:** never compare a report's `time` with the browser clock. A replayed recording runs ahead of it. Measure
a ship's age against the newest `time` in the same answer.

## Data model
**Ship position** (item of `ships`): `mmsi` (int, ship ID), `time` (int, report time, Unix seconds), `lat`/`lon`
(degrees, 6 decimals), `sog` (speed in knots or `null`), `cog` (course in degrees or `null`), `heading` (bow
direction in degrees, int, or `null`).
**Track position**: the same without `mmsi`.
**Events** (ship silent for long, ship slow in a watch area): TODO(unknown), not in watch's API yet.
**Watch areas**: TODO(unknown), not in watch's API yet.

## Errors and limits
| Status | When |
|---|---|
| 422 | Track: MMSI not 1–999999999, or `minutes` outside 1–1440 |
| 503 + `Retry-After: 1` | Track: database did not answer within ~1.5 s (after one retry). Positions: not read yet |
| 500 | Unexpected error, body `{"detail": "watch could not answer"}` |

- Every answer has `X-Request-Id`; send your own and it is kept (handy for finding your request in the logs).
- All API answers have `Cache-Control: no-store`; the page has `no-cache`.
- No CORS headers: call the API from a page served by watch itself (same origin), or locally.
- Stated load: 20 reads per second in total.

## Run locally
```
cd iti8801-rebased-watch
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
WATCH_DEMO=1 python -m watch                        # PowerShell: $env:WATCH_DEMO="1"; python -m watch
```
Open http://localhost:8080. 200 made-up ships sail the Gulf of Finland and have tracks; no database needed.
Python 3.13+. Page files: `watch/static/` (`index.html`, `map.js`, `map.css`).

## Attribution
The map must name its tile source (OpenStreetMap) and the data source: Fintraffic / digitraffic.fi, CC 4.0 BY.

## Gaps and unknowns
- Events and watch areas: TODO(unknown), no API yet.
- The Leaflet map page is in production since 14 December (watch `v1.1.0`). The signs for ships at anchor or in port (watch!8) are on staging.
- Access from outside TalTech's network: TODO(unknown), currently blocked by the security group.
