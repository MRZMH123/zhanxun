import uuid
from fastapi.testclient import TestClient
from app import db
from app.main import app
from app.seed import seed


def post(c, path, body=None, key=None):
    return c.post('/api/v1'+path, json=body or {}, headers={'Idempotency-Key':key or uuid.uuid4().hex})


def test_support_actions_permissions_and_idempotence(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'support.db')
    seed()
    with TestClient(app) as alice, TestClient(app) as bob, TestClient(app) as boss:
        for client,name in [(alice,'alice'),(bob,'bob'),(boss,'boss')]:
            assert post(client,'/auth/login',{'username':name,'password':'Demo12345!'}).status_code == 200
        body={'customer':'虚构客户','goal':'测试','budget':1,'ability':'Python','timeline':'一周','consultation_mode':'free'}
        oid=post(alice,'/orders',body).json()['id']
        assert post(alice,f'/admin/support/{oid}/credit',{'count':1}).status_code == 403
        assert post(boss,f'/admin/support/{oid}/credit',{'count':2}).status_code == 409
        assert post(boss,f'/admin/support/{oid}/credit',{'count':1},'credit-0001').status_code == 200
        assert post(boss,f'/admin/support/{oid}/credit',{'count':1},'credit-0001').status_code == 200
        assert alice.get('/api/v1/quota').json()['remaining'] == 3
        assert post(boss,f'/admin/support/{oid}/refund').status_code == 409
        body['consultation_mode']='paid'
        paid=post(alice,'/orders',body).json()['id']
        response=post(boss,f'/admin/support/{paid}/refund',key='refund-0001')
        assert response.json()['status'] == 'simulated' and response.json()['amount_cents'] == 300
        assert post(boss,f'/admin/support/{paid}/refund',key='refund-0001').status_code == 200
        assert post(boss,f'/admin/support/{paid}/refund').status_code == 409
        assert post(boss,f'/admin/support/{oid}/block').status_code == 200
        assert alice.get('/api/v1/orders').status_code == 401
        assert post(alice,'/auth/login',{'username':'alice','password':'Demo12345!'}).status_code == 403
        assert bob.get('/api/v1/orders').status_code == 200
