"""Dataset audit: the figures a schema decision relies on, checked on a hand-computed file."""

from pathlib import Path

import pytest

from polarops.dataset_audit import audit_csv, render_markdown

pytestmark = pytest.mark.unit

# One degree of latitude is 111.19 km on a 6371 km sphere; the rows are one hour apart.
CSV = """timestamp,vehicle_gps_latitude,vehicle_gps_longitude,temp,label
2021-01-01 00:00:00,10,20,1,a
2021-01-01 01:00:00,11,20,,a
2021-01-01 01:00:00,11,20,,a
2021-01-01 02:00:00,12,20,7,b
"""


@pytest.fixture
def csv_path(tmp_path: Path) -> Path:
    path = tmp_path / "data.csv"
    path.write_text(CSV, encoding="utf-8")
    return path


def test_reports_shape_duplicates_and_nulls(csv_path: Path) -> None:
    report = audit_csv(csv_path)

    assert (report.rows, report.duplicate_rows, report.duplicate_timestamps) == (4, 1, 1)
    temp = {column.name: column for column in report.columns}["temp"]
    assert (temp.null_rate, temp.minimum, temp.maximum, temp.distinct) == (0.5, "1.0", "7.0", 2)


def test_reports_speed_implied_by_consecutive_positions(csv_path: Path) -> None:
    report = audit_csv(csv_path)

    # Steps in time order: 111.19 km/h, a zero-duration step (ignored), 111.19 km/h.
    assert report.median_implied_speed_kmh == pytest.approx(111.19, abs=0.01)


def test_same_file_gives_same_hash_and_markdown(csv_path: Path) -> None:
    first, second = audit_csv(csv_path), audit_csv(csv_path)

    assert first.sha256 == second.sha256
    assert render_markdown(first) == render_markdown(second)
    assert "| temp | float64 | 50.0% | 1.0 | 7.0 | 2 |" in render_markdown(first)


def test_reports_lag_one_autocorrelation(tmp_path: Path) -> None:
    path = tmp_path / "alternating.csv"
    path.write_text("x\n1\n-1\n1\n-1\n1\n", encoding="utf-8")

    # A strictly alternating series is perfectly anti-correlated with its own lag.
    assert audit_csv(path).max_abs_lag1_autocorrelation == pytest.approx(1.0)
