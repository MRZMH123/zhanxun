import json
import time

from app import db, worker
from app.protocol import mock_run


def make_order(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'orders.db')
    monkeypatch.setattr(worker, 'MEMORY_LIMIT_MB', 100_000)
    monkeypatch.setenv('MODEL_MODE', 'demo')
    db.init_db()
    with db.connect() as conn:
        conn.execute("INSERT INTO users(id,username,password,role) VALUES(1,'customer','unused','customer')")
        conn.execute("""
            INSERT INTO orders(id,user_id,customer,goal,budget,ability,timeline,scenario,created_at)
            VALUES(1,1,'测试团队','建设网站',5000,'Python','两周','normal',?)
        """, (time.time(),))
        conn.execute("INSERT INTO requirements(order_id,revision,content) VALUES(1,1,'网站')")
        db.enqueue(conn, 1, 'requirement', 1, 'initial:1')


def test_existing_mock_order_restarts_without_fabricating_upstream(tmp_path, monkeypatch):
    make_order(tmp_path, monkeypatch)
    # Persist a pre-integration A handoff using the original injectable adapter.
    assert worker.run_once(mock_run)
    assert worker.run_once()
    with db.connect() as conn:
        legacy = conn.execute('SELECT stale,result FROM stage_results').fetchone()
        assert legacy['stale'] and 'handoff' not in json.loads(legacy['result'])['content']
        pending = conn.execute("SELECT stage FROM tasks WHERE status='pending'").fetchall()
        assert [row['stage'] for row in pending] == ['requirement']
        assert conn.execute("SELECT COUNT(*) FROM events WHERE kind='legacy_mock_restart'").fetchone()[0] == 1
    for _ in range(10):
        if not worker.run_once():
            break
    with db.connect() as conn:
        assert conn.execute('SELECT status FROM orders').fetchone()[0] == 'pending_approval'
        active = conn.execute('SELECT result FROM stage_results WHERE stale=0 ORDER BY id').fetchall()
        assert [json.loads(r['result'])['content']['handoff']['stage'] for r in active] == [
            'intake', 'research', 'architecture', 'review']


def test_pinned_evidence_survives_new_collection_within_revision(tmp_path, monkeypatch):
    make_order(tmp_path, monkeypatch)
    insert = '''INSERT INTO knowledge_snapshots(repository,ref,commit_sha,path,captured_at,license,content)
                VALUES('org/project','main',?,'README.md',1,'MIT','reference')'''
    with db.connect() as conn:
        conn.execute(insert, ('a' * 40,))
    assert worker.run_once(mock_run)
    with db.connect() as conn:
        conn.execute(insert, ('b' * 40,))
    task = worker.claim()
    worker.start(task)
    assert [s['commit_sha'] for s in worker.context_for(task)['evidence']] == ['a' * 40]
