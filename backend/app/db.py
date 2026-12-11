import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

DB_PATH = Path(os.getenv('DB_PATH', str(Path(__file__).resolve().parents[2] / 'data/app.db')))
STAGES = ('requirement', 'research', 'architecture', 'review')


def encode(value):
    return json.dumps(value, ensure_ascii=False)


@contextmanager
def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    try:
        db.execute('BEGIN IMMEDIATE')
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_db():
    with connect() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS users (
          id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL, role TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions (
          token TEXT PRIMARY KEY, user_id INTEGER REFERENCES users(id), expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS orders (
          id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id), customer TEXT NOT NULL,
          goal TEXT NOT NULL, budget REAL NOT NULL, ability TEXT NOT NULL, timeline TEXT NOT NULL,
          revision INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'queued',
          is_simulated INTEGER NOT NULL DEFAULT 1, scenario TEXT NOT NULL, reworks INTEGER NOT NULL DEFAULT 0,
          questions TEXT NOT NULL DEFAULT '[]', review_comment TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS requirements (
          id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(id), revision INTEGER NOT NULL,
          content TEXT NOT NULL, UNIQUE(order_id, revision));
        CREATE TABLE IF NOT EXISTS context_snapshots (
          id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(id), revision INTEGER NOT NULL,
          content TEXT NOT NULL, created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS tasks (
          id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(id), stage TEXT NOT NULL,
          revision INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
          lease_until REAL NOT NULL DEFAULT 0, fencing_token INTEGER NOT NULL DEFAULT 0,
          row_version INTEGER NOT NULL DEFAULT 0, idempotency_key TEXT UNIQUE NOT NULL,
          correlation_id TEXT NOT NULL, error TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS tasks_queue ON tasks(status, lease_until);
        CREATE TABLE IF NOT EXISTS stage_runs (
          id INTEGER PRIMARY KEY, task_id INTEGER REFERENCES tasks(id), fencing_token INTEGER NOT NULL,
          status TEXT NOT NULL, started_at REAL NOT NULL, finished_at REAL);
        CREATE INDEX IF NOT EXISTS stage_runs_active_start ON stage_runs(started_at)
          WHERE status='running' AND finished_at IS NULL;
        CREATE TABLE IF NOT EXISTS stage_results (
          id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(id), task_id INTEGER UNIQUE REFERENCES tasks(id),
          stage TEXT NOT NULL, revision INTEGER NOT NULL, result TEXT NOT NULL, input_refs TEXT NOT NULL,
          stale INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(id), stage TEXT NOT NULL,
          revision INTEGER NOT NULL, kind TEXT NOT NULL, result TEXT NOT NULL,
          correlation_id TEXT NOT NULL, created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS report_versions (
          id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(id), version INTEGER NOT NULL,
          revision INTEGER NOT NULL, content TEXT NOT NULL, sha256 TEXT NOT NULL, created_at REAL NOT NULL,
          UNIQUE(order_id, version));
        CREATE TRIGGER IF NOT EXISTS immutable_report_update BEFORE UPDATE ON report_versions
          BEGIN SELECT RAISE(ABORT, 'reports are immutable'); END;
        CREATE TRIGGER IF NOT EXISTS immutable_report_delete BEFORE DELETE ON report_versions
          BEGIN SELECT RAISE(ABORT, 'reports are immutable'); END;
        CREATE TABLE IF NOT EXISTS review_records (
          id INTEGER PRIMARY KEY, report_id INTEGER REFERENCES report_versions(id), boss_id INTEGER REFERENCES users(id),
          decision TEXT NOT NULL, sha256 TEXT NOT NULL, comment TEXT NOT NULL, created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS feedback (
          id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(id), user_id INTEGER REFERENCES users(id),
          report_id INTEGER REFERENCES report_versions(id), rating INTEGER NOT NULL,
          scope TEXT NOT NULL, comment TEXT NOT NULL, created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS requests (
          user_id INTEGER REFERENCES users(id), key TEXT NOT NULL, fingerprint TEXT NOT NULL,
          response TEXT NOT NULL, PRIMARY KEY(user_id, key));
        CREATE TABLE IF NOT EXISTS knowledge_snapshots (
          id INTEGER PRIMARY KEY, repository TEXT NOT NULL, ref TEXT NOT NULL, commit_sha TEXT NOT NULL,
          path TEXT NOT NULL, captured_at REAL NOT NULL, license TEXT NOT NULL, content TEXT NOT NULL,
          UNIQUE(repository, commit_sha, path));
        CREATE TABLE IF NOT EXISTS revision_evidence (
          order_id INTEGER NOT NULL REFERENCES orders(id),
          revision INTEGER NOT NULL, snapshots TEXT NOT NULL,
          PRIMARY KEY(order_id, revision));
        CREATE TABLE IF NOT EXISTS confirmed_constraints (
          order_id INTEGER NOT NULL REFERENCES orders(id), revision INTEGER NOT NULL,
          constraints_json TEXT NOT NULL, PRIMARY KEY(order_id, revision));
        CREATE TABLE IF NOT EXISTS worker_health (
          pid INTEGER PRIMARY KEY, memory_mb REAL NOT NULL, limit_mb REAL NOT NULL,
          paused INTEGER NOT NULL, seen_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS worker_slots (
          role TEXT PRIMARY KEY CHECK(role IN ('primary','standby')), pid INTEGER UNIQUE NOT NULL);
        CREATE TABLE IF NOT EXISTS quota_credits (
          id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), order_id INTEGER NOT NULL REFERENCES orders(id),
          boss_id INTEGER NOT NULL REFERENCES users(id), count INTEGER NOT NULL, day_start REAL NOT NULL, created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS simulated_refunds (
          id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL UNIQUE REFERENCES orders(id), boss_id INTEGER NOT NULL REFERENCES users(id),
          amount_cents INTEGER NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS qr_checkouts (
          order_id INTEGER PRIMARY KEY REFERENCES orders(id),
          method TEXT NOT NULL CHECK(method IN ('wechat','alipay')),
          amount_cents INTEGER NOT NULL CHECK(amount_cents > 0));
        CREATE TABLE IF NOT EXISTS support_messages (
          id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id), sender_id INTEGER NOT NULL REFERENCES users(id),
          sender_role TEXT NOT NULL, content TEXT NOT NULL, created_at REAL NOT NULL, read_at REAL);
        CREATE INDEX IF NOT EXISTS support_order ON support_messages(order_id,id);
        ''')
        db.executescript(Path(__file__).with_name('library.sql').read_text('utf-8'))
        db.execute('BEGIN IMMEDIATE')
        user_columns = {row['name'] for row in db.execute('PRAGMA table_info(users)')}
        if 'blocked' not in user_columns:
            try:
                db.execute('ALTER TABLE users ADD COLUMN blocked INTEGER NOT NULL DEFAULT 0')
            except sqlite3.OperationalError:
                if 'blocked' not in {row['name'] for row in db.execute('PRAGMA table_info(users)')}:
                    raise
        columns = {row['name'] for row in db.execute('PRAGMA table_info(orders)')}
        if 'consultation_mode' not in columns:
            try:
                db.execute("ALTER TABLE orders ADD COLUMN consultation_mode TEXT NOT NULL DEFAULT 'legacy'")
            except sqlite3.OperationalError:
                # API and worker may initialize the same old database at once.
                if 'consultation_mode' not in {row['name'] for row in db.execute('PRAGMA table_info(orders)')}:
                    raise
        if 'pinned' not in columns:
            try:
                db.execute('ALTER TABLE orders ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0')
            except sqlite3.OperationalError:
                if 'pinned' not in {row['name'] for row in db.execute('PRAGMA table_info(orders)')}:
                    raise


        from . import library
        library.discover_archives(db)
        library.process_queue(db)

        # Older versions asked again after a supplement even if the customer had confirmed.
        stuck = db.execute("""SELECT o.id,o.revision,o.questions,
                 (SELECT c.constraints_json FROM confirmed_constraints c WHERE c.order_id=o.id
                  AND c.revision<o.revision ORDER BY c.revision DESC LIMIT 1) AS previous
                 FROM orders o WHERE o.status='awaiting_input' AND o.consultation_mode='paid'
                 AND NOT EXISTS (SELECT 1 FROM confirmed_constraints c WHERE c.order_id=o.id AND c.revision=o.revision)""").fetchall()
        for row in stuck:
            if row['previous'] is None or not any('确认硬约束' in q for q in json.loads(row['questions'])):
                continue
            values = json.loads(row['previous'])
            if len(values) == 1 and values[0].rstrip('。') in ('无', '无硬约束', '没有硬约束'):
                values = []
            db.execute('INSERT INTO confirmed_constraints VALUES(?,?,?)', (row['id'], row['revision'], encode(values)))
            db.execute("UPDATE orders SET status='queued',questions='[]' WHERE id=?", (row['id'],))
            enqueue(db, row['id'], 'requirement', row['revision'], f'constraints:{row["id"]}:{row["revision"]}')
            event(db, row['id'], 'requirement', row['revision'], 'constraints_carried_forward')


def event(db, order_id, stage, revision, kind, result='', correlation_id=None):
    db.execute('INSERT INTO events(order_id,stage,revision,kind,result,correlation_id,created_at) VALUES(?,?,?,?,?,?,?)',
               (order_id, stage, revision, kind, result, correlation_id or uuid.uuid4().hex, time.time()))


def enqueue(db, order_id, stage, revision, key, correlation_id=None):
    assert stage in STAGES
    db.execute('INSERT OR IGNORE INTO tasks(order_id,stage,revision,idempotency_key,correlation_id,created_at) VALUES(?,?,?,?,?,?)',
               (order_id, stage, revision, key, correlation_id or uuid.uuid4().hex, time.time()))


def invalidate(db, order_id, stage):
    affected = STAGES[STAGES.index(stage):]
    marks = ','.join('?' for _ in affected)
    db.execute(f'UPDATE stage_results SET stale=1 WHERE order_id=? AND stage IN ({marks})', (order_id, *affected))


def evidence_for(db, order_id, revision):
    """Freeze public snapshot contents once, including an empty evidence set."""
    existing = db.execute('SELECT snapshots FROM revision_evidence WHERE order_id=? AND revision=?',
                          (order_id, revision)).fetchone()
    if existing:
        pinned = json.loads(existing['snapshots'])
        if not pinned or isinstance(pinned[0], dict):
            return pinned  # Older revisions contain complete immutable snapshots.
    else:
        rows = db.execute("""SELECT k.id FROM knowledge_snapshots k
            LEFT JOIN github_sources s ON s.repo=k.repository
            WHERE (s.approved=1 AND k.commit_sha=s.head) OR
                  ((s.repo IS NULL OR (s.approved=1 AND s.head IS NULL)) AND k.commit_sha=(SELECT h.commit_sha FROM knowledge_snapshots h
                     WHERE h.repository=k.repository ORDER BY h.id DESC LIMIT 1)) ORDER BY k.id""")
        pinned = [row[0] for row in rows]
        db.execute('INSERT INTO revision_evidence VALUES(?,?,?)', (order_id, revision, encode(pinned)))
    return [dict(row) for row in db.execute(
        '''SELECT k.*,f.kind,f.topic,f.facts FROM knowledge_snapshots k LEFT JOIN snapshot_facts f ON f.snapshot_id=k.id
           WHERE k.id IN (SELECT value FROM json_each(?)) ORDER BY k.id''',(encode(pinned),))]
