"""Externally calibrated UTC clock for quota accounting.

HTTPS Date provides second precision, not a cryptographically signed timestamp.
Never substitute the workstation wall clock when calibration is unavailable.
"""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import secrets
import threading
import time

import httpx


class TrustedTimeUnavailable(RuntimeError):
    """No sufficiently fresh external time is available."""


class TrustedClock:
    def __init__(self, max_age=300, timeout=3.0, monotonic=time.monotonic):
        self.max_age = max_age
        self.timeout = timeout
        self.monotonic = monotonic
        self._epoch = None
        self._anchor = None
        self._lock = threading.Lock()

    def _fetch(self):
        # Unique URL and no-cache headers reduce the risk of a cached Date.
        # TLS verification is enabled; proxies cannot change the endpoint.
        nonce = secrets.token_hex(12)
        with httpx.Client(timeout=self.timeout, follow_redirects=False, trust_env=False) as client:
            response = client.get('https://www.cloudflare.com/cdn-cgi/trace',
                                  params={'clock_nonce': nonce},
                                  headers={'Cache-Control': 'no-cache, no-store', 'Pragma': 'no-cache'})
            response.raise_for_status()
            age = response.headers.get('age')
            if age and (not age.isdecimal() or int(age) > 0):
                raise ValueError('cached response')
            date_header = response.headers.get('date')
            if not date_header:
                raise ValueError('missing Date header')
            date = parsedate_to_datetime(date_header)
            if date.tzinfo is None or date.utcoffset() != timedelta(0):
                raise ValueError('Date is not UTC')
            return date.timestamp()

    def now(self):
        with self._lock:
            mark = self.monotonic()
            if self._anchor is not None and 0 <= mark - self._anchor < self.max_age:
                return self._epoch + mark - self._anchor
            try:
                epoch = self._fetch()
                received = self.monotonic()
                if received < mark or received - mark > self.timeout + 1:
                    raise ValueError('time source response too slow')
                self._epoch, self._anchor = epoch, received
            except (httpx.HTTPError, OSError, ValueError, OverflowError, TypeError) as exc:
                self._epoch = self._anchor = None
                raise TrustedTimeUnavailable('无法取得可信时间，请稍后重试') from exc
            return self._epoch


clock = TrustedClock()


def quota_period(timestamp):
    """Return fixed UTC+8 day bounds and server-calculated countdown."""
    tz = timezone(timedelta(hours=8))
    current = datetime.fromtimestamp(timestamp, tz)
    start = datetime(current.year, current.month, current.day, tzinfo=tz)
    end = start + timedelta(days=1)
    return {'start': start.timestamp(), 'end': end.timestamp(), 'resets_at': end.isoformat(),
            'seconds_until_reset': max(0, int(end.timestamp() - timestamp))}
