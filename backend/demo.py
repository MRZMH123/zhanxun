"""真实启动 API 与独立 Worker，通过 HTTP 跑完整闭环；结束后关闭自己的进程。"""
import hashlib
import os
import json
import socket
import sqlite3
from contextlib import closing
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent


def run():
    processes = []
    with tempfile.TemporaryDirectory(prefix='zhanxun-demo-') as temp:
        env = dict(os.environ, DB_PATH=str(Path(temp) / 'demo.db'), MODEL_MODE='demo', PYTHONIOENCODING='utf-8')
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        subprocess.run([sys.executable, '-c', 'from app.seed import seed; seed()'], cwd=ROOT, env=env, check=True)
        try:
            with open(Path(temp) / 'process.log', 'w', encoding='utf-8') as log:
                for command in [ ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', str(port)], ['-m', 'app.worker'] ]:
                    processes.append(subprocess.Popen([sys.executable, *command], cwd=ROOT, env=env, stdout=log, stderr=log))
                base = f'http://127.0.0.1:{port}/api/v1'
                with httpx.Client(base_url=base, timeout=10, trust_env=False) as alice, httpx.Client(base_url=base, timeout=10, trust_env=False) as boss:
                    for _ in range(100):
                        if any(p.poll() is not None for p in processes):
                            raise RuntimeError('API 或 Worker 启动失败')
                        try:
                            if alice.get('/auth/me').status_code == 401:
                                break
                        except httpx.ConnectError:
                            pass
                        time.sleep(.1)
                    def post(client, path, body):
                        response = client.post(path, json=body, headers={'Idempotency-Key': uuid.uuid4().hex})
                        response.raise_for_status()
                        return response.json()
                    def wait_status(oid, expected):
                        for _ in range(100):
                            order = alice.get(f'/orders/{oid}').json()
                            if order['status'] == expected:
                                return order
                            time.sleep(.2)
                        raise AssertionError(f'等待 {expected} 超时: {order}')
                    for client, name in [(alice, 'alice'), (boss, 'boss')]:
                        post(client, '/auth/login', {'username': name, 'password': 'Demo12345!'})
                    oid = post(alice, '/orders', dict(customer='HTTP 演示客户', goal='为三人 Python 团队设计站内知识查询服务', budget=5000, ability='Python', timeline='两周', scenario='demo', consultation_mode='paid'))['id']
                    wait_status(oid, 'awaiting_input')
                    print('PASS: create -> worker -> question')
                    post(alice, f'/orders/{oid}/requirements', {'content': '登录、审批、下载均需可运行，预算上限 5000 元。'})
                    order = wait_status(oid, 'pending_approval')
                    assert order['reworks'] == 1
                    with closing(sqlite3.connect(env['DB_PATH'])) as conn:
                        handoffs = [json.loads(row[0])['content']['handoff'] for row in conn.execute(
                            'SELECT result FROM stage_results WHERE order_id=? AND stale=0 ORDER BY id', (oid,))]
                    assert [h['stage'] for h in handoffs] == ['intake', 'research', 'architecture', 'review']
                    print('PASS: all four B handoffs persisted via A Worker')
                    print('PASS: supplement -> rework once -> report')
                    report = boss.get(f'/orders/{oid}/reports').json()[0]
                    post(boss, f'/orders/{oid}/review', dict(version=report['version'], sha256=report['sha256'], decision='approve'))
                    download = alice.get(f'/orders/{oid}/download')
                    download.raise_for_status()
                    assert hashlib.sha256(download.content).hexdigest() == report['sha256']
                    post(alice, f'/orders/{oid}/feedback', {'rating': 5, 'scope': 'private', 'comment': '完整运行成功'})
                    health = boss.get('/admin/monitor').json()['workers']
                    assert health and not health[0]['paused']
                    print(f'Worker measured RSS: {health[0]["memory_mb"]:.1f} MB')
                    target = ROOT.parent / 'data/demo-report.md'
                    target.parent.mkdir(exist_ok=True)
                    target.write_bytes(download.content)
                    print(f'PASS: approve -> download (SHA-256 matched) -> feedback\nReport: {target}')
        finally:
            for process in processes:
                process.terminate()
            for process in processes:
                process.wait(timeout=10)


if __name__ == '__main__':
    run()
