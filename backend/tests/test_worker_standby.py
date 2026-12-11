import multiprocessing
import os
import time

import psutil
import pytest

from app import db, worker, worker_pool
from test_system import clients, create


def test_standby_threshold_uses_elapsed_time_of_live_stage_attempt(clients):
    alice, _, _ = clients
    create(alice)
    assert worker_pool.slow_stage() is None

    task = worker.claim()
    worker.start(task)
    now = time.time()
    with db.connect() as conn:
        conn.execute('UPDATE stage_runs SET started_at=? WHERE task_id=?', (now - 420, task['id']))

    assert worker_pool.slow_stage(now=now - 0.01) is None
    assert worker_pool.slow_stage(now=now) is not None
    # Heartbeats keep a slow stage owned without resetting its elapsed runtime.
    worker.heartbeat(task)
    assert worker_pool.slow_stage(now=now) is not None


@pytest.mark.parametrize('invalidate', [
    "UPDATE stage_runs SET finished_at=started_at+1, status='completed'",
    'UPDATE tasks SET fencing_token=fencing_token+1',
    'UPDATE tasks SET lease_until=0',
    'UPDATE orders SET revision=revision+1',
    "UPDATE orders SET status='cancelled'",
])
def test_finished_or_obsolete_attempt_cannot_trigger_standby(clients, invalidate):
    alice, _, _ = clients
    create(alice)
    worker.start(worker.claim())
    with db.connect() as conn:
        conn.execute('UPDATE stage_runs SET started_at=?', (time.time() - 421,))
        conn.execute(invalidate)
    assert worker_pool.slow_stage() is None


def run_worker_process(database, slow_order, entered, release):
    # Only the selected stage blocks; both the supervisor and the other consumer run normally.
    os.environ['DB_PATH'] = str(database)
    os.environ['MODEL_MODE'] = 'demo'
    db.DB_PATH = database
    from app import b_adapter
    original = b_adapter.run

    def adapter(context):
        if context['order']['id'] == slow_order and context['task']['stage'] == 'requirement':
            entered.set()
            deadline = time.monotonic() + 60
            while not release.exists():
                if time.monotonic() >= deadline:
                    raise RuntimeError('Test stage was never released')
                time.sleep(0.05)
        return original(context)

    run_one = worker.run_once
    worker.run_once = lambda: run_one(adapter)
    worker_pool.main()


def wait_until(check, message):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.1)
    pytest.fail(message)


def test_standby_runs_queued_order_and_duplicate_launchers_cannot_expand_pool(clients):
    alice, bob, _ = clients
    slow_order = create(alice)
    database = db.DB_PATH
    ctx = multiprocessing.get_context('spawn')
    entered = ctx.Event()
    release = database.with_name('release-test-stage')
    launchers = []
    standby_process = None

    def launch():
        proc = ctx.Process(target=run_worker_process, args=(database, slow_order, entered, release))
        proc.start()
        launchers.append(proc)
        return proc

    def order_status(order_id):
        with db.connect() as conn:
            return conn.execute('SELECT status FROM orders WHERE id=?', (order_id,)).fetchone()[0]

    try:
        primary = launch()
        assert entered.wait(15), 'Primary did not start the slow stage'
        queued_order = create(bob)
        duplicates = [launch(), launch()]
        for proc in duplicates:
            proc.join(10)
            assert not proc.is_alive(), 'Duplicate launcher kept a third worker alive'
        assert order_status(queued_order) == 'queued'
        with db.connect() as conn:
            assert {row[0] for row in conn.execute('SELECT pid FROM worker_health')} == {primary.pid}
            conn.execute('UPDATE stage_runs SET started_at=? WHERE finished_at IS NULL', (time.time() - 421,))

        wait_until(lambda: order_status(queued_order) == 'pending_approval',
                   'Standby did not finish the other customer order while primary was blocked')
        assert order_status(slow_order) == 'processing'
        with db.connect() as conn:
            pids = {row[0] for row in conn.execute('SELECT pid FROM worker_health')}
            assert primary.pid in pids and len(pids) == 2
            standby_process = psutil.Process((pids - {primary.pid}).pop())
            attempts, runs = conn.execute(
                '''SELECT t.attempts, count(s.id) FROM tasks t JOIN stage_runs s ON s.task_id=t.id
                   WHERE t.order_id=? AND t.stage='requirement' GROUP BY t.id''', (slow_order,)
            ).fetchone()
            assert (attempts, runs) == (1, 1)

        duplicate = launch()
        duplicate.join(10)
        assert not duplicate.is_alive()
        with worker_pool.slot_lock('standby') as acquired:
            assert not acquired

        # Crash the owner while the other process is idle, then recover its expired task.
        primary.terminate()
        primary.join(10)
        assert not primary.is_alive()

        def standby_released():
            with worker_pool.slot_lock('standby') as acquired:
                return acquired

        wait_until(standby_released, 'Orphaned standby kept consuming after its supervisor died')
        release.touch()
        with db.connect() as conn:
            conn.execute("UPDATE tasks SET lease_until=0 WHERE order_id=? AND status='running'", (slow_order,))
        launch()
        wait_until(lambda: order_status(slow_order) == 'pending_approval',
                   'Restarted primary did not recover the expired task')
        with db.connect() as conn:
            assert conn.execute('SELECT count(*) FROM report_versions WHERE order_id=?', (slow_order,)).fetchone()[0] == 1
    finally:
        release.touch()
        for proc in launchers:
            if proc.is_alive():
                proc.terminate()
            proc.join(5)
        if standby_process is not None and standby_process.is_running():
            try:
                standby_process.kill()
            except psutil.NoSuchProcess:
                pass
