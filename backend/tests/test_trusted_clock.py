from datetime import datetime, timezone

import pytest

from app.trusted_clock import TrustedClock, TrustedTimeUnavailable, quota_period


def test_clock_uses_monotonic_and_fails_closed_when_stale(monkeypatch):
    elapsed = [10.0]
    clock = TrustedClock(max_age=5, monotonic=lambda: elapsed[0])
    monkeypatch.setattr(clock, '_fetch', lambda: 1000.0)
    assert clock.now() == 1000.0
    elapsed[0] = 13.0
    assert clock.now() == 1003.0
    def offline():
        raise OSError('offline')
    monkeypatch.setattr(clock, '_fetch', offline)
    elapsed[0] = 15.0
    with pytest.raises(TrustedTimeUnavailable):
        clock.now()
    with pytest.raises(TrustedTimeUnavailable):
        clock.now()


def test_clock_requires_external_calibration(monkeypatch):
    clock = TrustedClock()
    monkeypatch.setattr(clock, '_fetch', lambda: (_ for _ in ()).throw(ValueError('missing date')))
    with pytest.raises(TrustedTimeUnavailable):
        clock.now()


def test_china_midnight_and_countdown():
    before = datetime(2026, 11, 6, 15, 59, 50, tzinfo=timezone.utc).timestamp()
    after = datetime(2026, 11, 6, 16, 0, 0, tzinfo=timezone.utc).timestamp()
    assert quota_period(before)['seconds_until_reset'] == 10
    assert quota_period(before)['end'] == after
    assert quota_period(after)['start'] == after
    assert quota_period(after)['seconds_until_reset'] == 86400
