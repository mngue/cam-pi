import time

import pytest

from catcam.recordings.timestamps import to_api, to_stored


@pytest.fixture(autouse=True)
def new_york(monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_to_api_attaches_the_offset_in_effect_on_that_date():
    assert to_api("2026-07-01 12:00:00") == "2026-07-01T12:00:00-04:00"
    assert to_api("2026-01-15 12:00:00") == "2026-01-15T12:00:00-05:00"


def test_to_api_passes_empty_and_unparseable_values_through():
    assert to_api(None) is None
    assert to_api("") == ""
    assert to_api("garbage") == "garbage"


def test_to_stored_converts_an_aware_bound_to_pi_local_time():
    # Midnight in Los Angeles is 03:00 on the Pi.
    assert to_stored("2026-07-01T00:00:00-07:00") == "2026-07-01 03:00:00"
    assert to_stored("2026-07-01T04:00:00.000Z") == "2026-07-01 00:00:00"


def test_to_stored_keeps_naive_bounds_as_pi_local():
    assert to_stored("2026-07-01T00:00") == "2026-07-01 00:00:00"
    assert to_stored("2026-07-01 08:30:15") == "2026-07-01 08:30:15"


def test_round_trip_is_stable_for_pagination_cursors():
    stored = "2026-11-01 01:30:00"  # inside the fall-back repeated hour
    assert to_stored(to_api(stored)) == stored
