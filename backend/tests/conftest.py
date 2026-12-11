import time
import pytest


@pytest.fixture(autouse=True)
def local_test_time(monkeypatch):
    # Unit tests do not make external time requests; production never uses this fixture.
    monkeypatch.setenv('MODEL_MODE', 'demo')
    from app.main import clock
    monkeypatch.setattr(clock, 'now', time.time)
