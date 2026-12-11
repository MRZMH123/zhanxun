import json
import urllib.error

import pytest

from app import db, worker
from app.b_engine import studio, workflow


def test_transient_failure_reaches_worker_and_stops_after_four_attempts(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'retry.db')
    db.init_db()
    with db.connect() as conn:
        conn.execute("INSERT INTO users(id, username, password, role) VALUES(1, 'retry', '', 'customer')")
        conn.execute("INSERT INTO orders(id,user_id,customer,goal,budget,ability,timeline,scenario,created_at) VALUES(1,1,'c','g',1,'a','t','normal',0)")
        db.enqueue(conn, 1, 'requirement', 1, 'retry-test')

    calls = []
    def unavailable(request, timeout):
        calls.append(1)
        raise urllib.error.HTTPError(request.full_url, 429, 'rate limited', {}, None)
    monkeypatch.setattr(studio.urllib.request, 'urlopen', unavailable)
    model = workflow.StructuredModel(studio.CompatibleModel('https://example.test/chat', 'secret', 'model', attempts=1))

    def execute(context):
        return workflow.execute_stage('1', 'intake', {}, [], [], model)

    for attempt in range(4):
        assert worker.run_once(execute)
        with db.connect() as conn:
            row = conn.execute('SELECT status, attempts, error FROM tasks').fetchone()
            assert row['attempts'] == attempt + 1
            assert row['status'] == ('needs_human' if attempt == 3 else 'pending')
            assert row['error'] == 'TransientModelError'
    assert len(calls) == 4


def test_structured_request_asks_provider_for_json(monkeypatch):
    from io import BytesIO

    def respond(request, timeout):
        assert json.loads(request.data)['response_format'] == {'type': 'json_object'}
        return BytesIO(b'{"choices":[{"message":{"content":"{}"}}]}')

    monkeypatch.setattr(studio.urllib.request, 'urlopen', respond)
    model = studio.CompatibleModel('https://example.test/chat', 'test', 'model')
    assert model.generate('方案架构师', {'template': {}})['text'] == '{}'


def test_authentication_failure_is_not_retryable(monkeypatch):
    calls = []
    def unauthorized(request, timeout):
        calls.append(1)
        raise urllib.error.HTTPError(request.full_url, 401, 'invalid key', {}, None)
    monkeypatch.setattr(studio.urllib.request, 'urlopen', unauthorized)
    model = studio.CompatibleModel('https://example.test/chat', 'secret', 'model')
    with pytest.raises(studio.ModelError):
        model.generate('需求顾问', {})
    assert len(calls) == 1


def test_free_intake_uses_configured_mimo(monkeypatch):
    from app import b_adapter

    monkeypatch.delenv('MODEL_MODE', raising=False)
    monkeypatch.setenv('MIMO_API_KEY', 'unit-test-only')
    calls = []

    def generate(model, role, payload):
        calls.append((role, model.model))
        result = dict(workflow.EXAMPLES['intake'], questions=[], ready_for_research=True)
        return {'text': json.dumps(result), 'usage': {'input_tokens': 12, 'output_tokens': 8}}

    monkeypatch.setattr(studio.CompatibleModel, 'generate', generate)
    order = dict(id=1, revision=1, consultation_mode='free', goal='比较本地笔记工具',
                 review_comment='', budget=500, ability='Python', timeline='一周')
    out = b_adapter.run(dict(order=order, task={'stage': 'requirement', 'id': 1, 'revision': 1},
                             upstream=[], requirements=[]))
    assert calls == [('需求顾问', studio.DEFAULT_MIMO_MODEL)]
    assert out.next_stage == 'research'
    assert out.content['handoff']['usage']['output_tokens'] == 8


def test_mimo_probe_uses_server_settings_and_checks_worker_response_format(tmp_path, monkeypatch, capsys):
    from io import BytesIO
    from app import check_mimo

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('MIMO_API_KEY', 'test-server-secret')
    monkeypatch.setenv('MIMO_ENDPOINT', 'https://provider.example.test/v1/chat/completions')
    monkeypatch.setenv('MIMO_MODEL', 'configured-model')
    monkeypatch.setenv('MODEL_MODE', 'mimo')
    client = studio.model_from_env()

    def respond(request, timeout):
        assert request.full_url == client.endpoint
        assert request.get_header('Authorization') == 'Bearer test-server-secret'
        payload = json.loads(request.data)
        assert payload['model'] == client.model == 'configured-model'
        assert payload['response_format'] == {'type': 'json_object'}
        return BytesIO(json.dumps({'choices': [{'message': {'content': '{"ok":true}'}}]}).encode())

    monkeypatch.setattr(studio.urllib.request, 'urlopen', respond)
    assert check_mimo.main() == 0
    assert capsys.readouterr().out.strip() == 'MiMo connection OK: configured-model'

    # The explicit connectivity check still tests the provider when preparing a demo installation.
    monkeypatch.setenv('MODEL_MODE', 'demo')
    assert check_mimo.main() == 0
    assert 'Worker MODEL_MODE=demo' in capsys.readouterr().out

    monkeypatch.delenv('MIMO_API_KEY')
    assert check_mimo.main() == 1
    assert 'Set MIMO_API_KEY' in capsys.readouterr().err


def test_mimo_probe_fails_when_provider_cannot_return_structured_output(monkeypatch, capsys):
    from app import check_mimo

    monkeypatch.setenv('MIMO_API_KEY', 'test-server-secret')
    monkeypatch.setattr(studio.CompatibleModel, 'generate', lambda *args: {'text': 'OK'})
    assert check_mimo.main() == 1
    assert 'expected a JSON object' in capsys.readouterr().err
