"""Run one Worker per database and open its standby after a seven-minute stage."""
import errno
import multiprocessing
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

from . import db, worker

STANDBY_AFTER_SECONDS = 7 * 60
POLL_SECONDS = 1


@contextmanager
def slot_lock(role):
    """A process crash releases the OS lock. Keep its file so waiters use the same inode."""
    if role not in ('primary', 'standby'):
        raise ValueError('invalid worker role')
    database = db.DB_PATH.resolve()
    database.parent.mkdir(parents=True, exist_ok=True)
    path = database.with_name(f'{database.name}.{role}.lock')
    with path.open('a+b') as handle:
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            yield False
            return
        yield True


def slow_stage(now=None):
    with db.connect() as conn:
        now = time.time() if now is None else now
        row = conn.execute("""
            SELECT t.id AS task_id, t.order_id, t.stage, r.started_at
            FROM stage_runs r
            JOIN tasks t ON t.id = r.task_id AND t.fencing_token = r.fencing_token
            JOIN orders o ON o.id = t.order_id AND o.revision = t.revision
            WHERE r.status = 'running' AND r.finished_at IS NULL AND r.started_at <= ?
              AND t.status = 'running' AND t.lease_until > ? AND o.status = 'processing'
            ORDER BY r.started_at LIMIT 1
        """, (now - STANDBY_AFTER_SECONDS, now)).fetchone()
        return dict(row) if row else None


def forget_slot(conn, role):
    conn.execute('DELETE FROM worker_health WHERE pid IN (SELECT pid FROM worker_slots WHERE role=?)', (role,))
    conn.execute('DELETE FROM worker_slots WHERE role=?', (role,))


def forget_stopped_standby():
    with slot_lock('standby') as available:
        if available:
            with db.connect() as conn:
                forget_slot(conn, 'standby')


def consume(role):
    pid = os.getpid()
    with db.connect() as conn:
        # Replace the heartbeat from an abruptly terminated owner of this slot.
        forget_slot(conn, role)
        conn.execute('INSERT OR REPLACE INTO worker_slots(role,pid) VALUES(?,?)', (role, pid))
    try:
        while True:
            if not worker.run_once():
                time.sleep(POLL_SECONDS)
    finally:
        with db.connect() as conn:
            forget_slot(conn, role)


def standby_main():
    parent = multiprocessing.parent_process()
    if parent is None or not parent.is_alive():
        return

    def exit_with_parent():
        parent.join()
        # The main thread might be blocked inside a model request. The task lease
        # recovers unfinished work just as it does after any other Worker exit.
        os._exit(0)

    threading.Thread(target=exit_with_parent, daemon=True).start()
    with slot_lock('standby') as acquired:
        if acquired:
            consume('standby')


def monitor_standby(stop_event):
    child = None
    activated = False
    try:
        while not stop_event.wait(POLL_SECONDS):
            if child is not None:
                if child.is_alive():
                    continue
                child.join()
                child.close()
                child = None
            try:
                if not activated:
                    stage = slow_stage()
                    if not stage:
                        continue
                    activated = True
                    print(f"Standby triggered by order {stage['order_id']}, stage {stage['stage']}.", flush=True)
                # A standby from the previous primary may still be exiting.
                with slot_lock('standby') as available:
                    if not available:
                        continue
                proc = multiprocessing.get_context('spawn').Process(target=standby_main, name='zhanxun-standby')
                proc.start()
                child = proc
            except (OSError, sqlite3.OperationalError) as exc:
                print(f'Standby monitor will retry ({type(exc).__name__}).', flush=True)
                stop_event.wait(5)
    finally:
        if child is not None:
            if child.is_alive():
                child.terminate()
            child.join()
            child.close()


def main():
    with slot_lock('primary') as acquired:
        if not acquired:
            raise SystemExit('A consultation Worker is already running for this database.')
        worker.b_adapter.studio.model_from_env()
        db.init_db()
        forget_stopped_standby()
        print(f"Consultation worker started; mode={os.getenv('MODEL_MODE', 'mimo')}, "
              f"memory limit={worker.MEMORY_LIMIT_MB} MB", flush=True)
        stop = threading.Event()
        monitor = threading.Thread(target=monitor_standby, args=(stop,), daemon=True)
        monitor.start()
        try:
            consume('primary')
        except KeyboardInterrupt:
            print('Worker stopped; unfinished leases will be recovered.', flush=True)
        finally:
            stop.set()
            monitor.join()
            forget_stopped_standby()
