import pytest

from app import db
from app.main import hasher
from app.seed import initialize_server


def test_server_provisions_only_the_first_boss(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'server.db')
    monkeypatch.delenv('ZHANXUN_BOSS_PASSWORD', raising=False)
    with pytest.raises(SystemExit, match='ZHANXUN_BOSS_PASSWORD'):
        initialize_server()

    monkeypatch.setenv('ZHANXUN_BOSS_PASSWORD', 'initial-test-only')
    initialize_server()
    monkeypatch.setenv('ZHANXUN_BOSS_PASSWORD', 'different-test-only')
    initialize_server()

    with db.connect() as conn:
        users = conn.execute('SELECT username,role,password FROM users').fetchall()
    assert [(u['username'], u['role']) for u in users] == [('boss', 'boss')]
    assert hasher.verify(users[0]['password'], 'initial-test-only')
