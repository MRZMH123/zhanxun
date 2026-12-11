import os

from .db import connect, init_db
from .main import hasher


def seed():
    """Create fixed local fixtures for the automated tests and temporary integration demo."""
    init_db()
    with connect() as db:
        for username, role in [('boss', 'boss'), ('alice', 'customer'), ('bob', 'customer')]:
            db.execute('INSERT OR IGNORE INTO users(username,password,role) VALUES(?,?,?)',
                       (username, hasher.hash('Demo12345!'), role))
    print('Demo accounts: boss / alice / bob; password: Demo12345!')


def initialize_server():
    """Provision the first administrator on a fresh server, preserving existing accounts."""
    init_db()
    password = os.environ.pop('ZHANXUN_BOSS_PASSWORD', None)
    with connect() as db:
        if db.execute("SELECT 1 FROM users WHERE role='boss' AND blocked=0").fetchone():
            return
        if not password or not 8 <= len(password) <= 128 or password == 'Demo12345!':
            raise SystemExit('Set ZHANXUN_BOSS_PASSWORD to a private 8–128 character password for the first server start.')
        if db.execute("SELECT 1 FROM users WHERE username='boss'").fetchone():
            raise SystemExit('The existing boss account requires local administrator recovery.')
        db.execute("INSERT INTO users(username,password,role) VALUES(?,?,'boss')", ('boss', hasher.hash(password)))


if __name__ == '__main__':
    initialize_server()
