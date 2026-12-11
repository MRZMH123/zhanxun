import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta

from fastapi.testclient import TestClient
from app import db
from app.main import app, daily_quota
from app.trusted_clock import clock, TrustedTimeUnavailable
from app.seed import seed


def test_free_limit_idempotency_paid_and_midnight(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'quota.db')
    seed()
    with TestClient(app) as client:
        assert client.post('/api/v1/auth/login', json={'username': 'alice', 'password': 'Demo12345!'}).status_code == 200
        order = {'customer':'测试', 'goal':'技术选型', 'budget':100, 'ability':'Python', 'timeline':'两周', 'consultation_mode':'free'}
        headers = {'Idempotency-Key':'quota-retry-001'}
        first = client.post('/api/v1/orders', json=order, headers=headers)
        assert first.status_code == 200
        assert client.post('/api/v1/orders', json=order, headers=headers).json() == first.json()
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda i: client.post('/api/v1/orders', json=order, headers={'Idempotency-Key':f'quota-parallel-{i}'}).status_code, range(4)))
        assert sorted(results) == [200, 200, 429, 429]
        quota = client.get('/api/v1/quota').json()
        assert quota['remaining'] == 0 and quota['used'] == 3
        paid = dict(order, consultation_mode='paid')
        assert client.post('/api/v1/orders', json=paid, headers={'Idempotency-Key':'quota-paid-001'}).status_code == 200
        assert client.get('/api/v1/quota').json()['used'] == 3
        oid = first.json()['id']
        assert client.post(f'/api/v1/orders/{oid}/requirements', json={'content':'补充信息'}, headers={'Idempotency-Key':'quota-extra-001'}).status_code == 200
        assert client.get('/api/v1/quota').json()['used'] == 3
        tz = timezone(timedelta(hours=8))
        now = datetime.fromtimestamp(time.time(), tz)
        tomorrow = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tzinfo=tz).timestamp()
        with db.connect() as conn:
            uid = conn.execute("SELECT id FROM users WHERE username='alice'").fetchone()[0]
            assert daily_quota(conn, uid, tomorrow - 0.001)['remaining'] == 0
            assert daily_quota(conn, uid, tomorrow)['remaining'] == 3


def test_unavailable_external_time_never_uses_local_clock(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'offline.db')
    seed()
    monkeypatch.setattr(clock, 'now', lambda: (_ for _ in ()).throw(TrustedTimeUnavailable('offline')))
    with TestClient(app) as client:
        client.post('/api/v1/auth/login', json={'username':'alice','password':'Demo12345!'})
        assert client.get('/api/v1/quota').status_code == 503
        body = {'customer':'c','goal':'g','budget':1,'ability':'a','timeline':'t','consultation_mode':'free'}
        assert client.post('/api/v1/orders', json=body, headers={'Idempotency-Key':'offline-free'}).status_code == 503
        body['consultation_mode'] = 'paid'
        assert client.post('/api/v1/orders', json=body, headers={'Idempotency-Key':'offline-paid'}).status_code == 200
