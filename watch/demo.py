"""Made-up ships for work on the map page. WATCH_DEMO=1 uses them and needs no database.

The ships sail up and down the Gulf of Finland, between a point south of Hanko and a point
south of Kotka, each in a lane of its own. Where a ship is depends only on the time, so the
track of a ship always fits its latest position. A ship reports every 10 seconds. One ship in 20
lies at anchor and one in 20 is moored, each where its way starts.
"""

import random
import time

STEP = 10  # seconds between two reports of a ship
UNDER_WAY, AT_ANCHOR, MOORED = 0, 1, 5  # AIS's numbers for what a ship is doing
WEST = (59.55, 23.00)  # latitude and longitude of the route's two ends
EAST = (59.95, 26.60)
ROUTE_NM = 111.4  # the distance between them in nautical miles
COURSE_EAST = 77.6  # the course from the west end to the east end, in degrees


class DemoStore:
    def __init__(self, ships: int = 200, seed: int = 8801) -> None:
        rng = random.Random(seed)
        # MMSI, where on the way there and back it starts (0 to 2), its lane as degrees of
        # latitude beside the route, and its speed in knots.
        self._ships = [
            (
                230000001 + number,
                rng.uniform(0, 2),
                rng.uniform(-0.05, 0.08),
                round(rng.uniform(6, 20), 1),
            )
            for number in range(ships)
        ]
        self._status = {}
        for number, (mmsi, start, lane, _) in enumerate(self._ships):
            status = {3: AT_ANCHOR, 4: MOORED}.get(number % 20, UNDER_WAY)
            self._status[mmsi] = status
            if status != UNDER_WAY:
                self._ships[number] = (mmsi, start, lane, 0.0)
        self._by_mmsi = {ship[0]: ship for ship in self._ships}

    @staticmethod
    def _at(ship: tuple, when: int) -> dict:
        _, start, lane, knots = ship
        # 0 to 1 is the way east, 1 to 2 the way back west.
        way = (start + knots * when / 3600 / ROUTE_NM) % 2
        east = way < 1
        part = way if east else 2 - way
        course = COURSE_EAST if east else COURSE_EAST + 180
        return {
            "time": when,
            "lat": round(WEST[0] + part * (EAST[0] - WEST[0]) + lane, 6),
            "lon": round(WEST[1] + part * (EAST[1] - WEST[1]), 6),
            "sog": knots,
            "cog": course,
            "heading": round(course),
        }

    @staticmethod
    def _now() -> int:
        return int(time.time()) // STEP * STEP

    async def latest(self) -> list[dict]:
        now = self._now()
        return [
            {"mmsi": ship[0], **self._at(ship, now), "nav_status": self._status[ship[0]]}
            for ship in self._ships
        ]

    async def track(self, mmsi: int, minutes: int, limit: int) -> list[dict]:
        ship = self._by_mmsi.get(mmsi)
        if ship is None:
            return []
        now = self._now()
        reports = min(minutes * 60 // STEP + 1, limit)
        return [self._at(ship, now - back * STEP) for back in range(reports - 1, -1, -1)]

    async def close(self) -> None:
        pass
