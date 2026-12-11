import json
import time
import uuid

from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.seed import seed


def test_dashboard_authorization_and_truthful_metrics(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'dashboard.db')
    seed()
    with TestClient(app) as customer, TestClient(app) as boss:
        for client, username in ((customer, 'alice'), (boss, 'boss')):
            response = client.post('/api/v1/auth/login', json={'username': username, 'password': 'Demo12345!'})
            assert response.status_code == 200
        assert customer.get('/api/v1/admin/dashboard').status_code == 403
        body = {'customer': 'demo', 'goal': 'test', 'budget': 1, 'ability': 'Python', 'timeline': '2 weeks'}
        for _ in range(2):
            response = customer.post('/api/v1/orders', json=body, headers={'Idempotency-Key': uuid.uuid4().hex})
            assert response.status_code == 200
        with db.connect() as conn:
            task_id = conn.execute('SELECT id FROM tasks LIMIT 1').fetchone()[0]
            order_id = conn.execute('SELECT id FROM orders LIMIT 1').fetchone()[0]
            result = {'content': {'handoff': {'usage': {'input_tokens': 12, 'output_tokens': 7}}}}
            conn.execute('INSERT INTO stage_results(order_id,task_id,stage,revision,result,input_refs,created_at) VALUES(?,?,?,?,?,?,?)',
                         (order_id, task_id, 'requirement', 1, json.dumps(result), '[]', time.time()))
            conn.execute('INSERT INTO knowledge_snapshots(repository,ref,commit_sha,path,captured_at,license,content) VALUES(?,?,?,?,?,?,?)',
                         ('example/public', 'main', 'a' * 40, 'README.md', time.time(), 'MIT', 'not for the dashboard'))
        payload = boss.get('/api/v1/admin/dashboard').json()
        assert payload['today']['timezone'] == 'Asia/Shanghai'
        assert payload['today']['customers'] == 1
        assert payload['today']['simulated_orders'] == 2
        assert payload['today']['real_payments'] is None and payload['today']['visits'] is None
        assert payload['tokens']['input_tokens'] == 12 and payload['tokens']['output_tokens'] == 7
        assert payload['tokens']['complete'] is False
        assert payload['knowledge'][0]['repository'] == 'example/public'
        assert 'content' not in payload['knowledge'][0]


def test_qr_orders_count_once_at_face_value_without_confirming_a_receipt(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'qr-orders.db')
    seed()
    with TestClient(app) as customer, TestClient(app) as boss:
        for client, username in ((customer, 'alice'), (boss, 'boss')):
            assert client.post('/api/v1/auth/login', json={'username': username, 'password': 'Demo12345!'}).status_code == 200

        def submit(body, key=None):
            return customer.post('/api/v1/orders', json=body, headers={'Idempotency-Key': key or uuid.uuid4().hex})

        base = dict(customer='扫码测试', goal='编写库存清单', budget=9000, ability='Excel', timeline='5天')
        paid = dict(base, consultation_mode='paid', payment_method='wechat')
        legacy = submit(paid).json()['id']
        assert submit(dict(base, consultation_mode='free')).status_code == 200
        # A client-supplied amount cannot override the consultation price.
        acknowledged = dict(paid, payment_flow='qr_acknowledged', amount_cents=1)
        assert submit(dict(acknowledged, consultation_mode='free')).status_code == 422
        assert submit(dict(acknowledged, payment_method=None)).status_code == 422
        for method in ['wechat', 'alipay']:
            body = dict(acknowledged, payment_method=method)
            key = uuid.uuid4().hex
            oid = submit(body, key).json()['id']
            assert submit(body, key).json() == {'id': oid}
            assert submit(dict(body, budget=1), key).status_code == 409
            detail = customer.get(f'/api/v1/orders/{oid}').json()
            assert (detail['payment_flow'], detail['payment_method'], detail['qr_amount_cents']) == ('qr_acknowledged', method, 300)
            assert detail['status'] == 'queued' and len(detail['tasks']) == 1 and not detail['is_simulated']
            events = customer.get(f'/api/v1/orders/{oid}/events').json()
            assert [(e['kind'], e['result']) for e in events if e['kind'] in ('qr_acknowledged', 'simulated_payment')] == [('qr_acknowledged', method)]
            assert boss.post(f'/api/v1/admin/support/{oid}/refund', json={}, headers={'Idempotency-Key': uuid.uuid4().hex}).status_code == 409
        listed = boss.get('/api/v1/orders').json()
        assert sum(o['payment_flow'] == 'qr_acknowledged' for o in listed) == 2
        assert next(o for o in listed if o['id'] == legacy)['qr_amount_cents'] is None
        today = boss.get('/api/v1/admin/dashboard').json()['today']
        assert (today['orders'], today['simulated_orders'], today['qr_orders'], today['qr_amount_cents']) == (4, 2, 2, 600)
        assert today['real_payments'] is None
        with db.connect() as conn:
            conn.execute('UPDATE orders SET created_at=? WHERE id=?', (today['start_unix'] - 1, oid))
        today = boss.get('/api/v1/admin/dashboard').json()['today']
        assert (today['qr_orders'], today['qr_amount_cents']) == (1, 300)
