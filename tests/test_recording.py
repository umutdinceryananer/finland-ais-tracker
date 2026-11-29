import gzip
import json

import pytest

from loadgen import recording


def write_part(folder, name, lines):
    with gzip.open(folder / name, "wt", encoding="utf-8") as f:
        for received_ms, topic, message in lines:
            f.write(f"{received_ms}\t{topic}\t{json.dumps(message)}\n")


@pytest.fixture
def folder(tmp_path):
    write_part(
        tmp_path,
        "ais-20261104-230328-000.tsv.gz",
        [
            (1, "vessels-v2/230025040/location", {"time": 1000, "lat": 60.1, "lon": 24.9, "sog": 0.0}),
            (2, "vessels-v2/212018000/metadata", {"name": "X-PRESS ELBE"}),
            (3, "vessels-v2/status", {"updated": 1001}),
        ],
    )
    write_part(
        tmp_path,
        "ais-20261104-230328-001.tsv.gz",
        [(4, "vessels-v2/265123000/location", {"time": 1005, "lat": 59.4, "lon": 24.7})],
    )
    return str(tmp_path)


def test_reads_only_positions_in_order_and_adds_the_mmsi(folder):
    reports = list(recording.read(folder))
    assert [r.number for r in reports] == [0, 1]
    assert reports[0].body == {"time": 1000, "lat": 60.1, "lon": 24.9, "sog": 0.0, "mmsi": 230025040}
    assert [r.id for r in reports] == ["230025040:1000", "265123000:1005"]


def test_moves_every_time_by_the_same_shift(folder):
    reports = list(recording.read(folder, shift_seconds=500))
    assert [r.body["time"] for r in reports] == [1500, 1505]


def test_first_time(folder):
    assert recording.first_time(folder) == 1000


def test_empty_folder_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        list(recording.read(str(tmp_path)))
