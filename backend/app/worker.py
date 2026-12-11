import hashlib
import json
import os
import threading
import time

import psutil

from . import library
from . import b_adapter
from .db import STAGES, connect, encode, enqueue, event, evidence_for, invalidate
from .protocol import StageOutput

LEASE_SECONDS = 30
MAX_ATTEMPTS = 4  # 首次执行 + 三次重试
MEMORY_LIMIT_MB = float(os.getenv('WORKER_MEMORY_MB', '256'))


class LeaseLost(Exception):
    pass


def memory_mb():
    return psutil.Process().memory_info().rss / 1024 ** 2


def claim():
    rss = memory_mb()
    now = time.time()
    with connect() as db:
        db.execute('INSERT OR REPLACE INTO worker_health VALUES(?,?,?,?,?)',
                   (os.getpid(), rss, MEMORY_LIMIT_MB, rss >= MEMORY_LIMIT_MB, now))
        if rss >= MEMORY_LIMIT_MB:
            return None
        expired = db.execute("SELECT * FROM tasks WHERE status IN ('leased','running') AND lease_until<=?", (now,)).fetchall()
        for task in expired:
            state = 'needs_human' if task['attempts'] >= MAX_ATTEMPTS else 'pending'
            if state == 'needs_human':
                mode = db.execute('SELECT consultation_mode FROM orders WHERE id=?', (task['order_id'],)).fetchone()
                if mode and mode['consultation_mode'] == 'free': state = 'failed'
            db.execute('UPDATE tasks SET status=?,row_version=row_version+1,error=? WHERE id=?',
                       (state, 'lease_expired', task['id']))
            db.execute("UPDATE stage_runs SET status='expired',finished_at=? WHERE task_id=? AND finished_at IS NULL", (now, task['id']))
            event(db, task['order_id'], task['stage'], task['revision'], 'lease_expired', state, task['correlation_id'])
            if state in ('needs_human', 'failed'):
                db.execute('UPDATE orders SET status=? WHERE id=?', (state, task['order_id']))
        task = db.execute("SELECT t.* FROM tasks t JOIN orders o ON o.id=t.order_id WHERE t.status='pending' AND t.revision=o.revision ORDER BY t.id LIMIT 1").fetchone()
        if not task:
            return None
        db.execute("UPDATE tasks SET status='leased',attempts=attempts+1,lease_until=?,fencing_token=fencing_token+1,row_version=row_version+1 WHERE id=?", (now + LEASE_SECONDS, task['id']))
        return dict(db.execute('SELECT * FROM tasks WHERE id=?', (task['id'],)).fetchone())


def guarded(db, task):
    live = db.execute('SELECT * FROM tasks WHERE id=?', (task['id'],)).fetchone()
    if (not live or live['status'] not in ('leased', 'running') or live['lease_until'] <= time.time()
            or live['fencing_token'] != task['fencing_token'] or live['row_version'] != task['row_version']):
        raise LeaseLost('租约或任务版本已失效')
    order = dict(db.execute('SELECT * FROM orders WHERE id=?', (task['order_id'],)).fetchone())
    if order['revision'] != task['revision']:
        raise LeaseLost('需求版本已更新')
    return order


def start(task):
    with connect() as db:
        guarded(db, task)
        db.execute("UPDATE tasks SET status='running',row_version=row_version+1 WHERE id=?", (task['id'],))
        db.execute("INSERT INTO stage_runs(task_id,fencing_token,status,started_at) VALUES(?,?,'running',?)", (task['id'], task['fencing_token'], time.time()))
        db.execute("UPDATE orders SET status='processing' WHERE id=?", (task['order_id'],))
    task.update(status='running', row_version=task['row_version'] + 1)


def heartbeat(task):
    with connect() as db:
        guarded(db, task)
        db.execute('UPDATE tasks SET lease_until=? WHERE id=?', (time.time() + LEASE_SECONDS, task['id']))
        db.execute('UPDATE worker_health SET memory_mb=?,seen_at=? WHERE pid=?', (memory_mb(), time.time(), os.getpid()))


def context_for(task):
    with connect() as db:
        order = guarded(db, task)
        upstream = [dict(r) for r in db.execute(
            'SELECT * FROM stage_results WHERE order_id=? AND revision=? AND stale=0 ORDER BY id',
            (order['id'], order['revision'])) if STAGES.index(r['stage']) < STAGES.index(task['stage'])]
        for row in upstream:
            row['result'] = json.loads(row['result'])
        requirements = [dict(r) for r in db.execute('SELECT revision,content FROM requirements WHERE order_id=? ORDER BY revision', (order['id'],))]
        evidence = evidence_for(db, order['id'], order['revision'])
        confirmed = db.execute('SELECT constraints_json FROM confirmed_constraints WHERE order_id=? AND revision=?',
                               (order['id'], order['revision'])).fetchone()
        previous = db.execute("SELECT result FROM stage_results WHERE order_id=? AND revision=? AND stage='review' ORDER BY id DESC LIMIT 1", (order['id'], order['revision'])).fetchone()
        constraints = json.loads(confirmed[0]) if confirmed else None
        confirmation = (os.environ.get('MODEL_MODE','mimo') == 'mimo' and task['stage'] == 'requirement'
                        and order['consultation_mode'] != 'free' and constraints is None)
        hits = [] if confirmation else library.search(db,order,task,evidence,upstream,requirements,constraints)
        return dict(order=order, task=task, upstream=upstream, requirements=requirements, evidence=evidence, library_hits=hits,
                    confirmed_constraints=json.loads(confirmed['constraints_json']) if confirmed else None,
                    previous_review=json.loads(previous['result']) if previous else None)


def restart_without_case(db, task, order):
    invalidate(db,order['id'],STAGES[0])
    db.execute("UPDATE tasks SET status='failed',error='reference_withdrawn',lease_until=0 WHERE id=?", (task['id'],))
    db.execute("UPDATE stage_runs SET status='superseded',finished_at=? WHERE task_id=? AND finished_at IS NULL",
               (time.time(),task['id']))
    db.execute("UPDATE orders SET status='queued' WHERE id=?", (order['id'],))
    enqueue(db,order['id'],STAGES[0],order['revision'],f"withdrawn:{task['id']}")
    event(db,order['id'],STAGES[0],order['revision'],'reference_withdrawn')


def restart_legacy_order(task, context):
    """Restart only queued work whose prior handoffs cannot be used safely."""
    handoffs = [row['result']['content'].get('handoff') for row in context['upstream']]
    upgrade = 'b_upgrade'
    reason = 'legacy_mock_restart'
    if all(h is not None for h in handoffs):
        if not any(h['stage']=='research' and 'cited_sources' not in h and h['payload'].get('sources') for h in handoffs):
            return False
        # Old research used transient numeric IDs local to an in-memory index.
        upgrade = 'library_upgrade'
        reason = 'legacy_reference_restart' 
    with connect() as db:
        order = guarded(db, task)
        key = f'{upgrade}:{order["id"]}:{order["revision"]}'
        if db.execute('SELECT 1 FROM tasks WHERE idempotency_key=?', (key,)).fetchone():
            raise ValueError('invalid_handoff_after_upgrade')
        invalidate(db, order['id'], STAGES[0])
        db.execute("""
            UPDATE stage_runs SET status='superseded', finished_at=?
            WHERE finished_at IS NULL AND task_id IN
                (SELECT id FROM tasks WHERE order_id=? AND revision=?)
        """, (time.time(), order['id'], order['revision']))
        db.execute("""
            UPDATE tasks SET status='failed', error='superseded_by_b', lease_until=0,
                   row_version=row_version+1 WHERE order_id=? AND revision=?
            AND status IN ('pending','leased','running','needs_human')
        """, (order['id'], order['revision']))
        db.execute("UPDATE orders SET status='queued', questions='[]', reworks=0 WHERE id=?", (order['id'],))
        enqueue(db, order['id'], STAGES[0], order['revision'], key, task['correlation_id'])
        event(db, order['id'], STAGES[0], order['revision'], reason, 'queued', task['correlation_id'])
    return True


def finish(task, raw, context):
    out = StageOutput.model_validate(raw)
    if (out.order_id, out.stage, out.revision) != (task['order_id'], task['stage'], task['revision']):
        raise ValueError('protocol_identity_mismatch')
    if out.input_refs != [r['id'] for r in context['upstream']]:
        raise ValueError('protocol_refs_mismatch')
    expected = {'continue': 'completed', 'ask': 'awaiting_input', 'rework': 'rework', 'report': 'completed', 'human': 'needs_human'}
    if out.status != expected[out.next_action]:
        raise ValueError('protocol_action_mismatch')
    if (out.next_action in ('continue', 'rework')) != (out.next_stage is not None):
        raise ValueError('protocol_next_stage_mismatch')
    if out.next_action == 'report' and out.stage != 'review':
        raise ValueError('only_review_can_report')
    if out.next_action == 'ask' and not out.questions:
        raise ValueError('questions_required')
    now = time.time()
    with connect() as db:
        order = guarded(db, task)
        if library.expired_context(db, context):
            restart_without_case(db,task,order)
            return
        handoff = out.content.get('handoff',{})
        db.execute('UPDATE library_searches SET citations=? WHERE task_id=? AND attempt=?',
                   (encode(handoff.get('cited_ids',[])),task['id'],task['attempts']))
        # 事务同时保存结果、快照、事件和下一任务；旧 Worker 无法提交。
        current_refs = [r['id'] for r in db.execute(
            'SELECT id, stage FROM stage_results WHERE order_id=? AND revision=? AND stale=0 ORDER BY id',
            (order['id'], order['revision'])) if STAGES.index(r['stage']) < STAGES.index(out.stage)]
        if current_refs != out.input_refs:
            raise ValueError('stale_input_ref')
        invalidate(db, order['id'], out.stage)
        result_id = db.execute('INSERT INTO stage_results(order_id,task_id,stage,revision,result,input_refs,created_at) VALUES(?,?,?,?,?,?,?)',
                              (order['id'], task['id'], out.stage, out.revision, out.model_dump_json(), encode(out.input_refs), now)).lastrowid
        db.execute('INSERT INTO context_snapshots(order_id,revision,content,created_at) VALUES(?,?,?,?)',
                   (order['id'], out.revision, encode({'input': {k:v for k,v in context.items() if k!='evidence'}, 'output': out.model_dump(), 'result_id': result_id}), now))
        event(db, order['id'], out.stage, out.revision, out.next_action, out.status, task['correlation_id'])
        task_state, order_state = 'succeeded', 'queued'
        if out.next_action == 'ask':
            order_state = 'awaiting_input'
            db.execute('UPDATE orders SET questions=? WHERE id=?', (encode(out.questions), order['id']))
        elif out.next_action == 'human' or (out.next_action == 'rework' and order['reworks'] >= 3):
            task_state = order_state = 'failed' if order['consultation_mode'] == 'free' else 'needs_human'
            db.execute('UPDATE tasks SET error=? WHERE id=?', ('auto_generation_failed' if task_state == 'failed' else 'manual_review_required', task['id']))
        elif order.get('consultation_mode') == 'free' and out.stage == 'research' and out.next_action == 'continue':
            order_state = 'approved'
            version = db.execute('SELECT COALESCE(MAX(version),0)+1 FROM report_versions WHERE order_id=?', (order['id'],)).fetchone()[0]
            content = b_adapter.render_free_report(context, out, version)
            db.execute('INSERT INTO report_versions(order_id,version,revision,content,sha256,created_at) VALUES(?,?,?,?,?,?)',
                       (order['id'], version, out.revision, content, hashlib.sha256(content.encode()).hexdigest(), now))
            event(db, order['id'], out.stage, out.revision, 'auto_delivered', f'report_v{version}', task['correlation_id'])
            db.execute('INSERT INTO archive_queue(report_id) SELECT id FROM report_versions WHERE order_id=? AND version=?',(order['id'],version))
            library.process_queue(db)
        elif out.next_action == 'report':
            order_state = 'pending_approval'
            version = db.execute('SELECT COALESCE(MAX(version),0)+1 FROM report_versions WHERE order_id=?', (order['id'],)).fetchone()[0]
            content = b_adapter.render_report(context, out, version)
            db.execute('INSERT INTO report_versions(order_id,version,revision,content,sha256,created_at) VALUES(?,?,?,?,?,?)',
                       (order['id'], version, out.revision, content, hashlib.sha256(content.encode()).hexdigest(), now))
        else:
            if out.next_action == 'rework':
                db.execute('UPDATE orders SET reworks=reworks+1 WHERE id=?', (order['id'],))
                invalidate(db, order['id'], out.next_stage)
            enqueue(db, order['id'], out.next_stage, out.revision, f'next:{task["id"]}', task['correlation_id'])
        db.execute('UPDATE orders SET status=? WHERE id=?', (order_state, order['id']))
        db.execute('UPDATE tasks SET status=?,lease_until=0,row_version=row_version+1 WHERE id=?', (task_state, task['id']))
        db.execute('UPDATE stage_runs SET status=?,finished_at=? WHERE task_id=? AND fencing_token=?', (task_state, now, task['id'], task['fencing_token']))


def fail(task, exc):
    with connect() as db:
        order = guarded(db, task)
        # 仅存错误类别，避免异常信息泄露客户原文或密钥。
        permanent = isinstance(exc, ValueError)
        state = 'needs_human' if permanent or task['attempts'] >= MAX_ATTEMPTS else 'pending'
        if state == 'needs_human' and order['consultation_mode'] == 'free': state = 'failed'
        db.execute('UPDATE tasks SET status=?,error=?,lease_until=0,row_version=row_version+1 WHERE id=?', (state, type(exc).__name__, task['id']))
        db.execute("UPDATE stage_runs SET status='failed',finished_at=? WHERE task_id=? AND fencing_token=?", (time.time(), task['id'], task['fencing_token']))
        db.execute('UPDATE orders SET status=? WHERE id=?', (state if state in ('needs_human', 'failed') else 'queued', task['order_id']))
        event(db, task['order_id'], task['stage'], task['revision'], 'failed', type(exc).__name__, task['correlation_id'])


def run_once(adapter=b_adapter.run):
    task = claim()
    if not task:
        return False
    stopped = threading.Event()

    def renew():
        while not stopped.wait(LEASE_SECONDS / 3):
            try:
                heartbeat(task)
            except LeaseLost:
                return

    thread = None
    try:
        start(task)
        thread = threading.Thread(target=renew, daemon=True)
        thread.start()
        context = context_for(task)
        with connect() as db:
            live = guarded(db,task)
            previous = (context.get('previous_review') or {}).get('content',{}).get('handoff',{})
            if previous.get('case_dependencies'):
                permitted = {r['ref'] for r in library.accessible(db,live)}
                if not set(previous['case_dependencies']).issubset(permitted):
                    context['previous_review'] = None
            if library.expired_context(db,context):
                restart_without_case(db,task,live)
                return True
        if adapter is b_adapter.run and restart_legacy_order(task, context):
            return True
        finish(task, adapter(context), context)
    except LeaseLost:
        pass
    except Exception as exc:
        try:
            fail(task, exc)
        except LeaseLost:
            pass
    finally:
        stopped.set()
        if thread:
            thread.join()
    return True


if __name__ == '__main__':
    from .worker_pool import main
    main()
