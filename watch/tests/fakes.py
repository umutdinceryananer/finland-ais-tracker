"""What the tests use in place of the database."""


class FakeStore:
    """A store with the ships and tracks that a test gives it, and the error it should raise."""

    def __init__(self, ships=None, tracks=None):
        self.ships = ships or []
        self.tracks = tracks or {}
        self.error: Exception | None = None
        self.asked: list[tuple] = []
        self.closed = False

    async def latest(self) -> list[dict]:
        if self.error:
            raise self.error
        return list(self.ships)

    async def track(self, mmsi: int, minutes: int, limit: int) -> list[dict]:
        self.asked.append((mmsi, minutes, limit))
        if self.error:
            raise self.error
        return self.tracks.get(mmsi, [])

    async def close(self) -> None:
        self.closed = True


def position(time: int, lat: float = 59.5, lon: float = 24.7, **rest) -> dict:
    return {"time": time, "lat": lat, "lon": lon, "sog": 11.2, "cog": 87.5, "heading": 88, **rest}


def ship(mmsi: int, time: int, **rest) -> dict:
    return {"mmsi": mmsi, **position(time, **{"nav_status": 0, **rest})}
