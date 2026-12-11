import uuid
from fastapi.testclient import TestClient
from app import db
from app.main import app
from app.seed import seed


def post(client, path, data, key=None):
    return client.post('/api/v1'+path, json=data, headers={'Idempotency-Key':key or uuid.uuid4().hex})


def test_support_thread_read_receipts_and_isolation(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'support.db')
    seed()
    with TestClient(app) as alice, TestClient(app) as bob, TestClient(app) as boss:
        for client,name in [(alice,'alice'),(bob,'bob'),(boss,'boss')]:
            assert post(client,'/auth/login',{'username':name,'password':'Demo12345!'}).status_code == 200
        oid=post(alice,'/orders',{'customer':'客户','goal':'测试','budget':1,'ability':'Python','timeline':'一周','consultation_mode':'paid'}).json()['id']
        path=f'/orders/{oid}/support'
        assert alice.get('/api/v1/support/tickets').status_code == 403
        assert bob.get('/api/v1'+path).status_code == 404
        assert post(boss,path,{'content':'未发起'}).status_code == 409
        assert post(alice,path,{'content':'x'*101}).status_code == 422
        first=post(alice,path,{'content':'订单遇到问题'},'support-001')
        assert first.status_code == 200 and post(alice,path,{'content':'订单遇到问题'},'support-001').json() == first.json()
        assert boss.get('/api/v1/support/tickets').json()[0]['unread_count'] == 1
        assert post(boss,path,{'content':'我会处理'}).status_code == 200
        assert alice.get('/api/v1/support/unread').json()['orders'] == [oid]
        fetched=alice.get('/api/v1'+path).json()
        last=fetched['messages'][-1]['id']
        assert post(boss,path,{'content':'新消息'}).status_code == 200
        assert post(alice,path+'/read',{'through_id':last}).status_code == 200
        assert alice.get('/api/v1/support/unread').json()['orders'] == [oid]
        fetched=alice.get('/api/v1'+path).json()
        assert post(alice,path+'/read',{'through_id':fetched['messages'][-1]['id']}).status_code == 200
        assert alice.get('/api/v1/support/unread').json()['orders'] == []
