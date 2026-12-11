"""Independent 12-hour GitHub discovery and approved-source collector."""
import base64
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import PurePosixPath
import re
import sqlite3
import time
import uuid
from urllib.parse import quote

import httpx

from . import db, library
from .github_facts import describe

INTERVAL = 12 * 3600
LEASE = 180
TOPICS = {'web-framework':'Web 框架','database':'数据库与检索','workflow':'工作流与任务队列','devops':'部署与运维'}
MANIFESTS = {'package.json','pyproject.toml','requirements.txt','cargo.toml','go.mod','pom.xml','composer.json',
             'build.gradle','dockerfile','compose.yaml','docker-compose.yml'}
LICENSES = {'MIT','Apache-2.0','BSD-3-Clause','BSD-2-Clause','ISC','MPL-2.0'}
REPO = re.compile(r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$')


class RateLimited(Exception):
    def __init__(self, until): self.until = until


class LeaseExpired(Exception):
    pass


def rate_deadline(headers):
    now=time.time()
    retry=headers.get('Retry-After')
    if retry:
        try: return now+max(1,float(retry))
        except ValueError:
            try: return max(now+1,parsedate_to_datetime(retry).timestamp())
            except (ValueError,TypeError): pass
    return max(now+60,float(headers.get('X-RateLimit-Reset') or 0)+1)


def get(client,path,**params):
    res=client.get(path,params=params)
    if res.status_code==429 or (res.status_code==403 and
        (res.headers.get('X-RateLimit-Remaining')=='0' or 'Retry-After' in res.headers or 'rate limit' in res.text.lower())):
        raise RateLimited(rate_deadline(res.headers))
    res.raise_for_status()
    return res.json()


def discover(client,topic):
    since=(datetime.now(timezone.utc)-timedelta(days=7)).date().isoformat()
    items={}
    for field,sort in [('created','stars'),('pushed','updated')]:
        page=get(client,'search/repositories',q=f'topic:{topic} {field}:>={since} fork:false archived:false is:public',
                 sort=sort,order='desc',per_page=8)
        items.update((row['full_name'],row) for row in page['items'])
    return [(x['full_name'],TOPICS[topic],str(x.get('description') or '')[:500],
             (x.get('license') or {}).get('spdx_id') or '未知',x['pushed_at'])
            for x in items.values() if REPO.fullmatch(x['full_name']) and not x.get('private') and not x.get('archived')]


def capture(client,repo,old_head,renew):
    if not REPO.fullmatch(repo): raise ValueError('无效的仓库名')
    prefix='repos/'+repo+'/'
    def read(path,**params):
        renew()
        return get(client,prefix+path,**params)
    meta=get(client,'repos/'+repo)
    if meta.get('private') or meta.get('archived'): raise ValueError('来源已转为私有或已归档')
    try:
        ref=read('releases/latest')['tag_name']; kind='正式 Release'
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code!=404: raise
        ref=meta['default_branch'];kind='开发快照'
    commit=read('commits/'+quote(ref,safe=''))['sha']
    if not re.fullmatch(r'[0-9a-f]{40,64}',commit): raise ValueError('提交标识无效')
    if commit==old_head: return ref,kind,commit,None
    license_id=(read('license',ref=commit).get('license') or {}).get('spdx_id')
    if license_id not in LICENSES: raise ValueError('许可证未知或未在允许名单中')
    tree=read('git/trees/'+commit,recursive='1')
    def priority(path):
        p=PurePosixPath(path.lower())
        if len(p.parts)==1 and p.name.startswith('readme'): return 0
        if ('architecture' in p.name or '架构' in p.name) and p.suffix in ('.md','.rst','.txt'): return 1
        if p.name in MANIFESTS: return 2+len(p.parts)
        return 100
    paths=sorted((f for f in tree['tree'] if f['type']=='blob' and f.get('size',0)<=250000 and priority(f['path'])<100),
                 key=lambda f:(priority(f['path']),f['path']))
    rows=[]
    for f in paths[:8]:
        blob=read('git/blobs/'+f['sha'])
        content=base64.b64decode(blob['content']).decode('utf-8',errors='replace')
        rows.append((repo,ref,commit,f['path'],time.time(),license_id,content[:48000]))
    if not rows: raise ValueError('未找到可采集的说明或依赖清单')
    return ref,kind,commit,rows


def run_due(client,now=None):
    now=time.time() if now is None else now
    owner=uuid.uuid4().hex
    with db.connect() as conn:
        changed=conn.execute('UPDATE github_schedule SET owner=?,expires=? WHERE id=1 AND due<=? AND expires<=?',
                             (owner,now+LEASE,now,now)).rowcount
        if not changed:return False
        conn.execute("UPDATE github_runs SET status='上轮中断',finished=? WHERE finished IS NULL",(now,))
        rid=conn.execute("INSERT INTO github_runs(started,status) VALUES(?,'运行中')",(now,)).lastrowid
        sources=conn.execute('SELECT repo,head,topic FROM github_sources WHERE approved=1 ORDER BY repo').fetchall()
        previous=conn.execute("SELECT results FROM github_runs WHERE id<? AND status='限流' ORDER BY id DESC LIMIT 1",(rid,)).fetchone()
        last_status=conn.execute('SELECT status FROM github_runs WHERE id<? ORDER BY id DESC LIMIT 1',(rid,)).fetchone()
    done=set()
    if previous and last_status and last_status[0]=='限流':
        done={r['source'] for r in json.loads(previous[0]) if r['status'] in ('成功','已完成')}
    results=[]
    def guard(conn):
        if not conn.execute('UPDATE github_schedule SET expires=? WHERE owner=? AND expires>?',
                            (time.time()+LEASE,owner,time.time())).rowcount:
            raise LeaseExpired()
    def renew():
        with db.connect() as conn:guard(conn)
    status='完成';due=now+INTERVAL
    try:
        jobs=[('github:'+r['repo'],r) for r in sources]+[('topic:'+t,t) for t in TOPICS]
        for name,item in jobs:
            if name in done:
                results.append(dict(source=name,status='已完成'));continue
            renew()
            try:
                if name.startswith('topic:'):
                    found=discover(client,item)
                    with db.connect() as conn:
                        guard(conn)
                        conn.executemany("""INSERT INTO github_sources(repo,topic,description,license,updated_at)
                            VALUES(?,?,?,?,?) ON CONFLICT(repo) DO UPDATE SET description=excluded.description,
                            license=excluded.license,updated_at=excluded.updated_at""",found)
                    detail=f'发现或更新 {len(found)} 个候选'
                else:
                    ref,kind,commit,rows=capture(client,item['repo'],item['head'],renew)
                    with db.connect() as conn:
                        guard(conn)
                        if rows:conn.executemany('INSERT OR IGNORE INTO knowledge_snapshots(repository,ref,commit_sha,path,captured_at,license,content) VALUES(?,?,?,?,?,?,?)',rows)
                        for repo,_,sha,path,_,_,body in rows or []:
                            conn.execute('''INSERT OR IGNORE INTO snapshot_facts SELECT id,?,?,? FROM knowledge_snapshots
                                WHERE repository=? AND commit_sha=? AND path=?''',
                                (item['topic'],kind,db.encode(describe(path,body)),repo,sha,path))
                        conn.execute('UPDATE github_sources SET head=?,ref=?,kind=? WHERE repo=?',(commit,ref,kind,item['repo']))
                    detail=f'{kind} {ref} · '+(f'采集 {len(rows)} 个文件' if rows else '提交未变化')
                results.append(dict(source=name,status='成功',detail=detail))
            except RateLimited as exc:
                due=exc.until;status='限流';results.append(dict(source=name,status=status,detail='等待 GitHub 配额恢复'));break
            except (httpx.HTTPError,KeyError,ValueError) as exc:
                msg=f'HTTP {exc.response.status_code}' if isinstance(exc,httpx.HTTPStatusError) else (str(exc) if type(exc) is ValueError else type(exc).__name__)
                results.append(dict(source=name,status='失败',detail=msg[:160]));status='部分失败'
            with db.connect() as conn:
                guard(conn)
                conn.execute('UPDATE github_runs SET results=? WHERE id=?',(db.encode(results),rid))
    except LeaseExpired:
        return False
    with db.connect() as conn:
        guard(conn)
        conn.execute('UPDATE github_runs SET finished=?,status=?,results=? WHERE id=?',(time.time(),status,db.encode(results),rid))
        conn.execute('UPDATE github_schedule SET owner=NULL,expires=0,due=? WHERE id=1',(due,))
    return True


def main():
    db.init_db()
    headers={'Accept':'application/vnd.github+json','User-Agent':'Zhanxun-knowledge'}
    if os.getenv('GITHUB_TOKEN'): headers['Authorization']='Bearer '+os.environ['GITHUB_TOKEN']
    with httpx.Client(base_url='https://api.github.com/',headers=headers,timeout=15) as client:
        while True:
            try:
                with db.connect() as conn: library.process_queue(conn)
                run_due(client)
            except (LeaseExpired, sqlite3.OperationalError, OSError) as exc:
                print(type(exc).__name__,flush=True)
            time.sleep(20)


if __name__=='__main__':
    main()

