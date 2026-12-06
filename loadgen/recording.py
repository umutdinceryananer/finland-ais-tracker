"""Reads the Digitraffic recording that `poc/ais-probe` in the infra repo made on 5 November 2026.

The recording is a folder of gzip parts, `ais-<start>-<part>.tsv.gz`, one per hour. Each line holds
the receive time in milliseconds, the MQTT topic and the raw JSON, separated by tabs. Only
`vessels-v2/<mmsi>/location` lines are position reports. Metadata and status lines are skipped.
"""

import glob
import gzip
import json
import os
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass


@dataclass(frozen=True)
class Report:
    number: int  # the position of the report in the recording, counting from 0
    body: dict  # what is sent to ingest: the recorded message, the mmsi from the topic and the source

    @property
    def key(self) -> tuple:
        """What tracker saves the report once by: the ship, the time and the position (infra #10).

        A report with the same ship and time as another one but another position is a different
        report, and both are saved. The README says how often the recording has them.
        """
        return (self.body["mmsi"], self.body["time"], self.body["lat"], self.body["lon"])


def parts(folder: str) -> list[str]:
    files = sorted(glob.glob(os.path.join(folder, "ais-*.tsv.gz")))
    if not files:
        raise FileNotFoundError(f"no ais-*.tsv.gz files in {folder}")
    return files


def read(folder: str, shift_seconds: int = 0, on_skip: Callable[[str], None] | None = None) -> Iterator[Report]:
    """Yields the position reports in recorded order, with `shift_seconds` added to every time.

    A line that cannot be read is skipped, and so is the rest of a part that breaks off, so that a
    long run does not end on one of them. `on_skip` is told which, so that the run can count them.
    """
    number = 0
    for path in parts(folder):
        part = os.path.basename(path)
        with gzip.open(path, "rt", encoding="utf-8") as lines:
            try:
                for line_number, line in enumerate(lines, 1):
                    try:
                        _received_ms, topic, raw = line.rstrip("\n").split("\t", 2)
                        segments = topic.split("/")
                        if len(segments) != 3 or segments[2] != "location":
                            continue
                        body = json.loads(raw)
                        body["mmsi"] = int(segments[1])
                        # ingest requires the source, so that the map can tell the replay from the
                        # live feed (infra docs/decisions.md, Data sources). The live bridge sends
                        # "live".
                        body["source"] = "recording"
                        body["time"] += shift_seconds
                    except (ValueError, KeyError, TypeError):
                        if on_skip is not None:
                            on_skip(f"line {line_number} of {part}")
                        continue
                    yield Report(number, body)
                    number += 1
            except (EOFError, gzip.BadGzipFile, zlib.error, UnicodeDecodeError):
                if on_skip is not None:
                    on_skip(f"the rest of {part}")


def first_time(folder: str) -> int:
    """The time of the first position report in the recording, epoch seconds."""
    for report in read(folder):
        return report.body["time"]
    raise ValueError(f"no position reports in {folder}")
