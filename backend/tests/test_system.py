import hashlib
import json
import sqlite3
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app import db, worker
from app.main import app
from app.maintenance import copy_database
from app.protocol import mock_run
from app.seed import seed


@pytest.fixture
def clients(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'test.db')
    seed()
    with TestClient(app) as alice, TestClient(app) as bob, TestClient(app) as boss:
        for name, client in [('alice', alice), ('bob', bob), ('boss', boss)]:
            assert client.post('/api/v1/auth/login', json={'username': name, 'password': 'Demo12345!'}).status_code == 200
        yield alice, bob, boss


def post(client, path, data, key=None):
    return client.post('/api/v1' + path, json=data, headers={'Idempotency-Key': key or uuid.uuid4().hex})


def create(client, scenario='normal', key=None):
    return post(client, '/orders', dict(customer='测试客户', goal='运行任务 A', budget=5000,
                                      ability='初学者', timeline='两周', scenario=scenario, consultation_mode='paid'), key).json()['id']


def drain():
    for _ in range(40):
        if not worker.run_once():
            return
    pytest.fail('队列未在有限步骤内结束')


def report(client, oid):
    return client.get(f'/api/v1/orders/{oid}/reports').json()[0]


def approve(boss, oid, decision='approve', comment=''):
    r = report(boss, oid)
    return post(boss, f'/orders/{oid}/review', dict(version=r['version'], sha256=r['sha256'], decision=decision, comment=comment))


def test_tabs_in_one_cookie_jar_pay_approve_download_and_logout(clients):
    browser = clients[0]
    customer_slot, owner_slot = uuid.uuid4().hex, uuid.uuid4().hex
    for name, slot in [('alice', customer_slot), ('boss', owner_slot)]:
        browser.headers['X-Session-Slot'] = slot
        post(browser, '/auth/login', {'username': name, 'password': 'Demo12345!'}).raise_for_status()

    browser.headers['X-Session-Slot'] = customer_slot
    assert browser.get('/api/v1/auth/me').json()['role'] == 'customer'
    order = dict(customer='图书角', goal='管理借阅', budget=300, ability='表格', timeline='三天',
                 scenario='normal', consultation_mode='paid', payment_method='wechat')
    oid = post(browser, '/orders', order, 'checkout-retry').json()['id']
    assert post(browser, '/orders', order, 'checkout-retry').json()['id'] == oid
    drain()
    assert 'content' not in report(browser, oid)
    assert browser.get('/api/v1/admin/tasks').status_code == 403
    browser.headers['X-Session-Slot'] = owner_slot
    assert report(browser, oid)['content']
    assert approve(browser, oid).status_code == 200
    assert post(browser, '/auth/logout', {}).status_code == 200
    assert browser.get('/api/v1/auth/me').status_code == 401
    del browser.headers['X-Session-Slot']
    download = browser.get(f'/api/v1/orders/{oid}/download', params={'slot': customer_slot})
    assert download.status_code == 200
    assert browser.get(f'/api/v1/orders/{oid}/download', params={'slot': owner_slot}).status_code == 401


def test_full_loop_and_isolation(clients):
    alice, bob, boss = clients
    oid = create(alice, 'demo', 'same-create-key')
    assert create(alice, 'demo', 'same-create-key') == oid
    drain()
    assert alice.get(f'/api/v1/orders/{oid}').json()['status'] == 'awaiting_input'
    for suffix in ['', '/events', '/reports', '/download']:
        assert bob.get(f'/api/v1/orders/{oid}{suffix}').status_code == 404
    assert post(bob, f'/orders/{oid}/requirements', {'content': '越权'}).status_code == 404
    assert post(bob, f'/orders/{oid}/feedback', {'rating': 5, 'scope': 'private'}).status_code == 404
    assert bob.get('/api/v1/orders').json() == []
    assert alice.get('/api/v1/admin/tasks').status_code == 403
    for _ in range(2):
        assert post(alice, f'/orders/{oid}/requirements', {'content': '要能登录、审批、下载'}, 'same-supplement').json()['revision'] == 2
    drain()
    detail = alice.get(f'/api/v1/orders/{oid}').json()
    assert detail['status'] == 'pending_approval' and detail['reworks'] == 1
    assert alice.get(f'/api/v1/orders/{oid}/download').status_code == 409
    assert 'content' not in report(alice, oid)
    assert approve(boss, oid).status_code == 200
    downloaded = alice.get(f'/api/v1/orders/{oid}/download')
    assert downloaded.status_code == 200
    assert hashlib.sha256(downloaded.content).hexdigest() == report(boss, oid)['sha256']
    assert post(alice, f'/orders/{oid}/feedback', {'rating': 5, 'scope': 'private', 'comment': '已运行'}).status_code == 200
    with db.connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM feedback').fetchone()[0] == 1
        assert conn.execute('SELECT COUNT(*) FROM stage_results').fetchone()[0] == conn.execute('SELECT COUNT(*) FROM context_snapshots').fetchone()[0]
        assert conn.execute('SELECT COUNT(*) FROM tasks WHERE idempotency_key=?', (f'initial:{oid}',)).fetchone()[0] == 1


@pytest.mark.parametrize('values', [[], ['仅限内网', '预算不超过500元']])
def test_demo_constraints_continue_without_supplement(clients, values):
    alice, _, _ = clients
    path = f'/orders/{create(alice, "demo")}'
    drain()
    assert alice.get('/api/v1' + path).json()['requests_constraints']
    assert post(alice, path + '/constraints', {'revision': 1, 'constraints': values}).status_code == 200
    drain()
    order = alice.get('/api/v1' + path).json()
    assert order['confirmed_constraints'] == values and not order['requests_constraints']
    assert order['status'] == 'pending_approval'
    assert 'content' not in report(alice, order['id'])
    if values:
        assert '待核实' in report(clients[2], order['id'])['content']
    assert any(t['stage'] == 'architecture' and t['status'] == 'succeeded' for t in order['tasks'])


def test_same_unverified_constraints_end_review_rework(clients, monkeypatch):
    alice, _, boss = clients
    original = worker.b_adapter.ScenarioDemo.generate

    def generate(model, stage, context):
        payload, usage = original(model, stage, context)
        if stage == 'review':
            payload.update(decision='revise', revision_requests=[
                {'target_stage': 'architecture', 'action': '核实缺少的报价。'}])
        return payload, usage

    monkeypatch.setattr(worker.b_adapter.ScenarioDemo, 'generate', generate)
    oid = create(alice, 'demo')
    drain()
    assert post(alice, f'/orders/{oid}/constraints', {'revision': 1, 'constraints': ['报价需低于预算']}).status_code == 200
    drain()
    order = alice.get(f'/api/v1/orders/{oid}').json()
    assert order['status'] == 'pending_approval' and order['reworks'] == 1
    assert 'content' not in report(alice, oid)
    assert '待处理：核实缺少的报价' in report(boss, oid)['content']
    assert approve(boss, oid).status_code == 200
    assert alice.get(f'/api/v1/orders/{oid}/download').status_code == 200


def test_customer_confirms_constraints_for_current_version(clients, monkeypatch):
    alice, bob, boss = clients
    monkeypatch.setenv('MODEL_MODE', 'mimo')
    oid = create(alice)
    drain()
    order = alice.get(f'/api/v1/orders/{oid}').json()
    assert order['status'] == 'awaiting_input'
    body = {'revision': order['revision'], 'constraints': ['预算不超过5000元', '不得外传客户数据']}
    assert post(bob, f'/orders/{oid}/constraints', body).status_code == 404
    assert post(boss, f'/orders/{oid}/constraints', body).status_code == 403
    assert post(alice, f'/orders/{oid}/constraints', dict(body, revision=99)).status_code == 409
    assert post(alice, f'/orders/{oid}/constraints', body, 'confirm-once').status_code == 200
    assert post(alice, f'/orders/{oid}/constraints', body, 'confirm-once').status_code == 200
    with db.connect() as conn:
        row = conn.execute('SELECT constraints_json FROM confirmed_constraints WHERE order_id=?', (oid,)).fetchone()
        assert json.loads(row['constraints_json']) == body['constraints']


def test_free_and_simulated_paid_reports_are_distinct(clients):
    alice, _, boss = clients
    base = dict(customer='测试', goal='技术方案对比', budget=5000, ability='Python', timeline='两周', scenario='normal')
    free_id = post(alice, '/orders', dict(base, consultation_mode='free')).json()['id']
    paid_id = post(alice, '/orders', dict(base, consultation_mode='paid')).json()['id']
    drain()
    free_report = report(boss, free_id)['content']
    paid_report = report(boss, paid_id)['content']
    assert '免费资讯' in free_report and '通用方案比较' in free_report
    assert '模拟付费模式' in paid_report and '没有实际收款' in paid_report
    assert '验证计划' in paid_report and '执行状态：未执行' in paid_report


def test_free_direct_delivery_without_boss_review(clients):
    alice, bob, boss = clients
    body = dict(customer='测试', goal='通用技术对比', budget=500, ability='Python', timeline='两周', scenario='normal', consultation_mode='free')
    oid = post(alice, '/orders', body).json()['id']
    drain()
    assert alice.get(f'/api/v1/orders/{oid}').json()['status'] == 'approved'
    assert alice.get(f'/api/v1/orders/{oid}/download').status_code == 200
    assert bob.get(f'/api/v1/orders/{oid}/download').status_code == 404
    with db.connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM review_records').fetchone()[0] == 0
        assert [r['stage'] for r in conn.execute('SELECT stage FROM stage_results WHERE order_id=?', (oid,))] == ['requirement', 'research']


def test_free_failure_does_not_enter_boss_queue(clients):
    alice, bob, boss = clients
    body = dict(customer='测试', goal='技术对比', budget=1, ability='Python', timeline='一周', consultation_mode='free')
    oid = post(alice, '/orders', body).json()['id']
    def offline(context): raise TimeoutError('model offline')
    for _ in range(4): assert worker.run_once(offline)
    assert alice.get(f'/api/v1/orders/{oid}').json()['status'] == 'failed'
    assert boss.get('/api/v1/admin/tasks').json() == []
    assert post(bob, f'/orders/{oid}/retry-free', {}).status_code == 404
    assert post(alice, f'/orders/{oid}/retry-free', {}, 'free-retry-key').status_code == 200
    assert post(alice, f'/orders/{oid}/retry-free', {}, 'free-retry-key').status_code == 200
    assert alice.get('/api/v1/quota').json()['used'] == 1
    drain()
    assert alice.get(f'/api/v1/orders/{oid}/download').status_code == 200


def test_pin_and_cancel_inflight_are_owned_and_fenced(clients):
    alice, bob, _ = clients
    first, second = create(alice), create(alice)
    assert post(bob, f'/orders/{first}/pin', {'pinned': True}).status_code == 404
    assert post(bob, f'/orders/{first}/cancel', {}).status_code == 404
    assert post(alice, f'/orders/{first}/pin', {'pinned': True}).status_code == 200
    assert alice.get('/api/v1/orders').json()[0]['id'] == first
    task = worker.claim()
    worker.start(task)
    context = worker.context_for(task)
    assert post(alice, f'/orders/{first}/cancel', {}, 'cancel-test-001').status_code == 200
    assert post(alice, f'/orders/{first}/cancel', {}, 'cancel-test-001').status_code == 200
    with pytest.raises(worker.LeaseLost): worker.finish(task, mock_run(context), context)
    assert post(alice, f'/orders/{first}/requirements', {'content': '不能复活订单'}).status_code == 409
    drain()
    assert alice.get(f'/api/v1/orders/{first}').json()['status'] == 'cancelled'


def test_report_rejection_and_new_revision(clients):
    alice, _, boss = clients
    oid = create(alice)
    drain()
    old = report(boss, oid)
    assert approve(boss, oid, 'reject').status_code == 422
    assert approve(boss, oid, 'reject', '请明确未验证项').status_code == 200
    drain()
    new = report(boss, oid)
    assert new['version'] == 2 and '请明确未验证项' not in new['content']
    assert post(boss, f'/orders/{oid}/review', dict(version=old['version'], sha256=old['sha256'], decision='approve')).status_code == 409
    assert approve(boss, oid).status_code == 200
    assert post(alice, f'/orders/{oid}/requirements', {'content': '新增导出功能'}).status_code == 200
    assert alice.get(f'/api/v1/orders/{oid}/download').status_code == 409
    drain()
    assert report(boss, oid)['version'] == 3
    assert alice.get(f'/api/v1/orders/{oid}/download').status_code == 409
    with db.connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM stage_results WHERE stale=1').fetchone()[0] > 0
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE report_versions SET content='changed'")


def test_customer_notice_tracks_current_review_and_hides_boss_comment(clients):
    alice, bob, boss = clients
    oid = create(alice)
    drain()
    assert alice.get('/api/v1/orders').json()[0]['customer_notice'] is None
    assert approve(boss, oid, 'reject', '内部修改意见').status_code == 200
    order = alice.get('/api/v1/orders').json()[0]
    assert order['customer_notice'] == 'improving'
    assert order['review_comment'] == ''
    assert alice.get(f'/api/v1/orders/{oid}').json()['review_comment'] == ''
    assert bob.get('/api/v1/orders').json() == []
    drain()
    assert alice.get('/api/v1/orders').json()[0]['customer_notice'] == 'improving'
    assert approve(boss, oid).status_code == 200
    assert alice.get('/api/v1/orders').json()[0]['customer_notice'] == 'approved'
    assert post(alice, f'/orders/{oid}/requirements', {'content': '新一轮需求'}).status_code == 200
    assert alice.get('/api/v1/orders').json()[0]['customer_notice'] is None


def test_rework_limit(clients):
    alice, _, boss = clients
    oid = create(alice, 'over_limit')
    drain()
    detail = alice.get(f'/api/v1/orders/{oid}').json()
    assert detail['status'] == 'needs_human' and detail['reworks'] == 3
    tasks = boss.get('/api/v1/admin/tasks').json()
    assert len(tasks) == 1
    for _ in range(2):
        assert post(boss, f'/admin/tasks/{tasks[0]["id"]}/retry', {'content': '检查后重试'}, 'retry-human-once').status_code == 200
    drain()
    assert alice.get(f'/api/v1/orders/{oid}').json()['status'] == 'needs_human'


def test_fencing_recovery_and_heartbeat(clients):
    alice, _, _ = clients
    create(alice)
    old = worker.claim()
    worker.start(old)
    context = worker.context_for(old)
    worker.heartbeat(old)
    with db.connect() as conn:
        conn.execute('UPDATE tasks SET lease_until=? WHERE id=?', (time.time() - 1, old['id']))
    new = worker.claim()
    assert new['id'] == old['id'] and new['fencing_token'] > old['fencing_token']
    with pytest.raises(worker.LeaseLost):
        worker.finish(old, mock_run(context), context)
    worker.start(new)
    context = worker.context_for(new)
    worker.finish(new, mock_run(context), context)
    with pytest.raises(worker.LeaseLost):
        worker.finish(new, mock_run(context), context)
    drain()


def test_protocol_rollback_retries_and_memory(clients, monkeypatch):
    alice, _, _ = clients
    create(alice)
    monkeypatch.setattr(worker, 'MEMORY_LIMIT_MB', 0)
    assert worker.claim() is None
    monkeypatch.setattr(worker, 'MEMORY_LIMIT_MB', 100000)

    def broken(context):
        raise TimeoutError('must not be logged')
    for _ in range(4):
        assert worker.run_once(broken)
    with db.connect() as conn:
        task = conn.execute('SELECT * FROM tasks').fetchone()
        assert task['status'] == 'needs_human' and task['attempts'] == 4
        assert 'must not be logged' not in task['error']
    create(alice)

    def wrong(context):
        result = mock_run(context)
        result.order_id += 100
        return result
    worker.run_once(wrong)
    with db.connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM stage_results').fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM context_snapshots').fetchone()[0] == 0
    create(alice)
    task = worker.claim()
    worker.start(task)
    context = worker.context_for(task)
    # 注入事务内故障，验证结果和快照不会半写入。
    with db.connect() as conn:
        conn.execute("CREATE TRIGGER break_snapshot BEFORE INSERT ON context_snapshots BEGIN SELECT RAISE(ABORT, 'test'); END")
    with pytest.raises(sqlite3.IntegrityError):
        worker.finish(task, mock_run(context), context)
    with db.connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM stage_results').fetchone()[0] == 0


def test_concurrent_claim_and_backup(clients, tmp_path):
    alice, _, _ = clients
    create(alice)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: worker.claim(), range(2)))
    assert sum(t is not None for t in results) == 1
    backup = tmp_path / 'backup.db'
    restored = tmp_path / 'restored.db'
    copy_database(db.DB_PATH, backup)
    copy_database(backup, restored)
    with sqlite3.connect(restored) as conn:
        assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert conn.execute('SELECT COUNT(*) FROM orders').fetchone()[0] == 1
    with pytest.raises(ValueError):
        copy_database(backup, restored)


def test_auth_and_idempotency_conflict(clients):
    alice, _, _ = clients
    create(alice, key='conflict-key')
    response = post(alice, '/orders', dict(customer='另一个', goal='不同内容', budget=1, ability='无', timeline='一天'), 'conflict-key')
    assert response.status_code == 409
    response = alice.post('/api/v1/orders', json={}, headers={'Origin': 'https://evil.example'})
    assert response.status_code == 403
    assert post(alice, '/auth/logout', {}).status_code == 200
    assert alice.get('/api/v1/orders').status_code == 401
    assert post(alice, '/auth/register', {'username': 'newuser', 'password': 'Testing123!'}).status_code == 200
    assert post(alice, '/auth/login', {'username': 'newuser', 'password': 'Testing123!'}).json()['role'] == 'customer'


def test_supplement_blocks_running_old_worker(clients):
    alice, _, _ = clients
    oid = create(alice)
    task = worker.claim()
    worker.start(task)
    context = worker.context_for(task)
    assert post(alice, f'/orders/{oid}/requirements', {'content': '新版本需求'}).status_code == 200
    with pytest.raises(worker.LeaseLost):
        worker.finish(task, mock_run(context), context)
    drain()
    assert alice.get(f'/api/v1/orders/{oid}').json()['status'] == 'pending_approval'


def test_collection_failure_keeps_snapshot(clients, monkeypatch):
    from app import maintenance
    with db.connect() as conn:
        conn.execute('INSERT INTO knowledge_snapshots(repository,ref,commit_sha,path,captured_at,license,content) VALUES(?,?,?,?,?,?,?)',
                     (maintenance.REPOSITORY, 'fixture', 'a' * 40, 'README.md', 1, 'BSD-3-Clause', 'test snapshot'))
    def offline(*args, **kwargs):
        raise RuntimeError('network unavailable')
    monkeypatch.setattr(maintenance.httpx, 'Client', offline)
    with pytest.raises(RuntimeError):
        maintenance.collect()
    with db.connect() as conn:
        assert conn.execute('SELECT content FROM knowledge_snapshots').fetchone()[0] == 'test snapshot'
