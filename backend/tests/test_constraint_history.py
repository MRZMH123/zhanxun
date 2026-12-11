import uuid

from fastapi.testclient import TestClient

from app import db, worker
from app.main import app


def test_confirmation_survives_revision_and_worker_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'constraint-history.db')
    monkeypatch.setenv('MODEL_MODE', 'mimo')
    with TestClient(app) as client:
        def post(path, data, code=200):
            response = client.post('/api/v1/' + path, json=data, headers={'Idempotency-Key': uuid.uuid4().hex})
            assert response.status_code == code
            return response.json()

        account = {'username': 'sample_customer', 'password': 'SamplePass123'}
        post('auth/register', account)
        post('auth/login', account)
        order = post('orders', dict(customer='样本', goal='生成报告', budget=5000, ability='Python',
                                    timeline='两周', consultation_mode='paid'))
        path = f"orders/{order['id']}"
        assert worker.run_once()
        post(path + '/constraints', {'revision': 1, 'constraints': ['无硬约束']})
        post(path + '/requirements', {'content': '需要下载。'})
        detail = client.get('/api/v1/' + path).json()
        assert detail['revision'] == 2 and detail['confirmed_constraints'] == []
        post(path + '/constraints', {'revision': 2, 'constraints': ['本地部署']})
        post(path + '/constraints', {'revision': 2, 'constraints': []}, 409)
        assert client.get('/api/v1/' + path).json()['confirmed_constraints'] == ['本地部署']
        post(path + '/requirements', {'content': '保留来源。'})
        # Reproduce an old installation that lost its confirmation on revision 4.
        with db.connect() as conn:
            conn.execute('DELETE FROM confirmed_constraints WHERE order_id=? AND revision=4', (order['id'],))
        assert worker.run_once()
        assert client.get('/api/v1/' + path).json()['status'] == 'awaiting_input'
        db.init_db()
        db.init_db()
        detail = client.get('/api/v1/' + path).json()
        assert detail['status'] == 'queued' and detail['confirmed_constraints'] == ['本地部署']
        assert sum(t['status'] == 'pending' for t in detail['tasks']) == 1
