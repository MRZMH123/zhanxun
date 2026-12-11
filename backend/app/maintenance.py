"""固定 GitHub 白名单采集、SQLite 一致性备份、恢复到新文件。"""
import argparse
import base64
import sqlite3
import time
from pathlib import Path

import httpx

from . import db

REPOSITORY, REF, FILE = 'pallets/flask', '3.1.0', 'README.md'


def collect():
    db.init_db()
    with db.connect() as conn:
        last = conn.execute('SELECT MAX(captured_at) FROM knowledge_snapshots WHERE repository=?', (REPOSITORY,)).fetchone()[0]
    if last and time.time() - last < 60:
        return {'status': 'cached', 'repository': REPOSITORY}
    # 固定公开仓库与路径；每次最多 3 个串行请求，无后台无限重试。
    with httpx.Client(base_url=f'https://api.github.com/repos/{REPOSITORY}/', timeout=20,
                      headers={'Accept': 'application/vnd.github+json', 'User-Agent': 'Zhanxun-A-demo'}) as client:
        def get(path, **params):
            response = client.get(path, params=params)
            response.raise_for_status()
            return response.json()
        commit = get(f'commits/{REF}')['sha']
        license_data = get('license', ref=commit)
        license_id = license_data['license']['spdx_id']
        if license_id != 'BSD-3-Clause':
            raise ValueError('许可证不在允许名单中')
        content = base64.b64decode(get(f'contents/{FILE}', ref=commit)['content']).decode()
        license_text = base64.b64decode(license_data['content']).decode()
    with db.connect() as conn:
        conn.execute('INSERT OR IGNORE INTO knowledge_snapshots(repository,ref,commit_sha,path,captured_at,license,content) VALUES(?,?,?,?,?,?,?)',
                     (REPOSITORY, REF, commit, FILE, time.time(), license_id, content + '\n\n--- LICENSE ---\n' + license_text))
    return {'status': 'captured', 'repository': REPOSITORY, 'commit': commit}


def copy_database(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if not source.is_file() or destination.exists() or source == destination:
        raise ValueError('源文件必须存在，目标文件必须是新文件；不能覆盖运行中的数据库')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(source.as_uri() + '?mode=ro', uri=True) as src:
        with sqlite3.connect(destination) as dst:
            src.backup(dst)
            if dst.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('数据库完整性检查失败')
    return str(destination)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['collect', 'backup', 'restore'])
    parser.add_argument('--source')
    parser.add_argument('--output')
    args = parser.parse_args()
    if args.action == 'collect':
        try:
            print(collect())
        except Exception as exc:
            print(f'采集失败 ({type(exc).__name__})，保留上次成功快照。')
            raise SystemExit(1)
    else:
        if not args.output or (args.action == 'restore' and not args.source):
            parser.error('需要 --output；restore 还需要 --source')
        print(copy_database(args.source or db.DB_PATH, args.output))
