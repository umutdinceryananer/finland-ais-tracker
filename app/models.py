from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class Report(BaseModel):
    """One AIS position report, in the shape of a Digitraffic `vessels-v2/<mmsi>/location` message.

    The load generator can send a recorded message as it is, plus the `mmsi`
    taken from the topic. Unknown fields are ignored, so a change in the feed
    does not break the intake. Only the fields below are published.
    """

    model_config = ConfigDict(extra="ignore")

    mmsi: int = Field(ge=100_000_000, le=999_999_999, description="9-digit ship ID")
    source: Literal["recording", "live"]
    time: int = Field(ge=946_684_800, description="When the position was measured, epoch seconds")
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    sog: Optional[float] = Field(default=None, ge=0, le=102.3, description="Speed over ground, knots")
    cog: Optional[float] = Field(default=None, ge=0, le=360, description="Course over ground, degrees (360 = not available)")
    heading: Optional[int] = Field(default=None, ge=0, le=511, description="True heading, degrees (511 = not available)")
    navStat: Optional[int] = Field(default=None, ge=0, le=15)
    rot: Optional[int] = Field(default=None, ge=-128, le=127)
    posAcc: Optional[bool] = None
    raim: Optional[bool] = None

    @property
    def message_id(self) -> str:
        """The id that the sender gets back: MMSI and time. tracker does not use it as its key."""
        return f"{self.mmsi}:{self.time}"


class Accepted(BaseModel):
    status: str = "accepted"
    id: str


class Problem(BaseModel):
    """The body of a 400 or a 503, as FastAPI writes it for an HTTPException."""

    detail: str
