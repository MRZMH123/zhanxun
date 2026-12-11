import gzip
import hashlib
import json
import time

import httpx
from app import collector, db, library, worker
from test_system import clients, create, post, drain, approve, report


def test_archive_version_eligibility_and_free_gate(clients):
    alice, _, boss = clients
    oid=create(alice);drain()
    assert post(boss,'/orders/%d/review'%oid,dict(version=1,sha256=report(boss,oid)['sha256'],decision='reject',comment='补充验证')).status_code==200
    drain()
    assert boss.get('/api/v1/admin/library').json()['cases']==[]
    approve(boss,oid)
    free=post(alice,'/orders',dict(customer='陶艺社',goal='管理窑次',budget=100,ability='表格',timeline='一周',consultation_mode='free')).json()['id']
    drain()
    db.init_db()
    cases=boss.get('/api/v1/admin/library').json()['cases']
    assert {(c['order_id'],c['version'],c['useful']) for c in cases}=={(oid,2,1),(free,1,0)}
    rid=next(c['report_id'] for c in cases if c['order_id']==free)
    with db.connect() as conn:
        archived=conn.execute('SELECT * FROM report_archive WHERE report_id=?',(rid,)).fetchone()
        assert hashlib.sha256(gzip.decompress(archived['body_gz'])).hexdigest()==archived['sha256']
    assert alice.get(f'/api/v1/admin/library/cases/{rid}/original').status_code==403
    assert boss.get(f'/api/v1/admin/library/cases/{rid}/original').json()['content']==report(boss,free)['content']
    assert post(alice,f'/admin/library/cases/{rid}',dict(useful=True)).status_code==403
    assert post(boss,f'/admin/library/cases/{rid}',dict(useful=True)).status_code==200
    searches=boss.get(f'/api/v1/admin/library/orders/{free}').json()
    assert [row['stage'] for row in searches]==['requirement','research']


def test_archive_failure_is_retried_without_blocking_delivery(clients):
    alice,_,boss=clients
    oid=create(alice);drain()
    with db.connect() as c:
        c.execute("""CREATE TRIGGER archive_failure BEFORE INSERT ON report_archive
                     BEGIN SELECT RAISE(ABORT,'simulated failure'); END""")
    assert approve(boss,oid).status_code==200
    assert alice.get(f'/api/v1/orders/{oid}/download').status_code==200
    with db.connect() as c:
        rid=c.execute('SELECT report_id FROM archive_queue WHERE error!=\'\'').fetchone()[0]
        c.execute('DROP TRIGGER archive_failure')
        c.execute('UPDATE archive_queue SET retry_at=0')
        library.process_queue(c)
        assert c.execute('SELECT COUNT(*) FROM report_archive WHERE report_id=?',(rid,)).fetchone()[0]==1
        assert c.execute('SELECT COUNT(*) FROM archive_queue').fetchone()[0]==0


def test_consent_and_withdrawal_restart_inflight_work(clients):
    alice,bob,boss=clients
    oid=create(alice);drain();approve(boss,oid)
    rid=report(alice,oid)['id']
    safe={k:'表格登记' for k in library.FIELDS}
    endpoint=f'/admin/library/cases/{rid}'
    assert post(boss,endpoint,dict(useful=True,public_summary=safe)).status_code==422
    assert post(alice,f'/orders/{oid}/feedback',dict(rating=4,scope='anonymized_share',comment='')).status_code==200
    unsafe=dict(safe,业务场景='测试客户 联系电话 ' + '13' + '0' * 9)
    assert post(boss,endpoint,dict(useful=True,public_summary=unsafe)).status_code==422
    assert post(boss,endpoint,dict(useful=True,public_summary=safe)).status_code==200
    other=post(bob,'/orders',dict(customer='新店',goal='表格登记',budget=300,ability='不会编程',timeline='五天',consultation_mode='paid',scenario='normal')).json()['id']
    assert worker.run_once()
    t=worker.claim();worker.start(t)
    ctx=worker.context_for(t)
    assert len(ctx['library_hits'])==1 and ctx['library_hits'][0]['source']['shared']
    assert '测试客户' not in json.dumps(ctx['library_hits'],ensure_ascii=False)
    out=worker.b_adapter.run(ctx)
    assert post(bob,f'/orders/{oid}/reports/{rid}/withdraw',{}).status_code==404
    assert post(alice,f'/orders/{oid}/reports/{rid}/withdraw',{}).status_code==200
    worker.finish(t,out,ctx);drain()
    traces=boss.get(f'/api/v1/admin/library/orders/{other}').json()
    assert [t['stage'] for t in traces[-4:]]==list(db.STAGES)
    assert all(not t['hits'] for t in traces[-4:])
    assert bob.get(f'/api/v1/orders/{other}').json()['status']=='pending_approval'


def test_each_agent_receives_ranked_hits_and_report_only_prints_used_sources(clients,monkeypatch):
    from app import b_adapter
    alice,_,boss = clients
    oid=create(alice)
    with db.connect() as conn:
        for i in range(7):
            conn.execute("INSERT INTO knowledge_snapshots(repository,ref,commit_sha,path,captured_at,license,content) VALUES(?,?,?,?,?,?,?)",
                         (f'fixtures/repo{i}','v1','a'*40,'README.md',1,'MIT','运行任务 A，适合初学者'))
    original=b_adapter.ScenarioDemo.generate
    calls=[]
    def generate(self,stage,context):
        docs=[d for d in context['evidence'] if d['id'].startswith('gh-')]
        assert len(docs)==5
        payload,usage=original(self,stage,context)
        payload['used_source_ids']=[docs[0]['id']]
        calls.append(stage)
        return payload,usage
    monkeypatch.setattr(b_adapter.ScenarioDemo,'generate',generate)
    drain()
    assert calls==['intake','research','architecture','review']
    records=boss.get(f'/api/v1/admin/library/orders/{oid}').json()
    assert all(len(row['hits'])==5 and row['citations']==[row['hits'][0]] for row in records)
    content=report(boss,oid)['content']
    assert '[gh-1]' in content and '[gh-2]' not in content


def test_pre_library_research_uses_new_scoped_references_on_resume(clients):
    alice,_,_=clients
    oid=create(alice)
    assert worker.run_once() and worker.run_once()
    with db.connect() as conn:
        row=conn.execute("SELECT id,result FROM stage_results WHERE order_id=? AND stage='research'",(oid,)).fetchone()
        result=json.loads(row['result'])
        handoff=result['content']['handoff']
        handoff.pop('cited_sources',None)
        handoff['payload']['sources']=[{'id':1,'title':'旧会话资料'}]
        conn.execute('UPDATE stage_results SET result=? WHERE id=?',(db.encode(result),row['id']))
    drain()
    detail=alice.get(f'/api/v1/orders/{oid}').json()
    assert detail['status']=='pending_approval' and detail['revision']==1
    event_list=alice.get(f'/api/v1/orders/{oid}/events').json()
    assert sum(e['kind']=='legacy_reference_restart' for e in event_list)==1


def test_scheduler_freeze_failure_and_rate_limit(tmp_path,monkeypatch):
    monkeypatch.setattr(db,'DB_PATH',tmp_path/'collector.db');db.init_db()
    now=[time.time()];monkeypatch.setattr(collector.time,'time',lambda:now[0])
    fail=[False];quota=[False];sha=['a'*40]
    def serve(req):
        p=req.url.path
        if p.endswith('/search/repositories'):
            if quota[0]:return httpx.Response(429,headers={'Retry-After':'120'})
            return httpx.Response(200,json={'items':[dict(full_name='org/new',description='db',license={'spdx_id':'MIT'},pushed_at='date')]})
        if p.endswith('/releases/latest'):return httpx.Response(404)
        if '/commits/' in p:return httpx.Response(200,json={'sha':sha[0]})
        if p.endswith('/license'):return httpx.Response(200,json={'license':{'spdx_id':'MIT'}})
        if '/git/trees/' in p:return httpx.Response(200,json={'tree':[dict(type='blob',size=80,path='package.json',sha='f'*40)]})
        if '/git/blobs/' in p:
            if fail[0]:return httpx.Response(502)
            import base64
            return httpx.Response(200,json={'content':base64.b64encode(b'{"dependencies":{"vue":"3"}}').decode()})
        return httpx.Response(200,json={'default_branch':'main','private':False})
    with httpx.Client(base_url='https://api.github.com/',transport=httpx.MockTransport(serve)) as api:
        assert collector.run_due(api)
        assert not collector.run_due(api)
        with db.connect() as c:
            assert c.execute("select approved from github_sources where repo='org/new'").fetchone()[0]==0
            assert 'vue' in c.execute('select facts from snapshot_facts').fetchone()[0]
            c.execute("insert into users(id,username,password,role) values(1,'a','x','customer')")
            c.execute("insert into orders(id,user_id,customer,goal,budget,ability,timeline,scenario,created_at) values(1,1,'a','b',1,'c','d','normal',0)")
            assert db.evidence_for(c,1,1)[0]['commit_sha']==sha[0]
        now[0]+=collector.INTERVAL
        assert collector.run_due(api)
        with db.connect() as c: assert c.execute('select count(*) from knowledge_snapshots').fetchone()[0]==1
        sha[0]='b'*40;fail[0]=True;now[0]+=collector.INTERVAL
        assert collector.run_due(api)
        with db.connect() as c: assert c.execute("select head from github_sources where approved=1").fetchone()[0]=='a'*40
        fail[0]=False;quota[0]=True;now[0]+=collector.INTERVAL;assert collector.run_due(api)
        now[0]+=119;assert not collector.run_due(api)
        now[0]+=2;quota[0]=False;assert collector.run_due(api)
        with db.connect() as c:
            assert db.evidence_for(c,1,1)[0]['commit_sha']=='a'*40
            assert db.evidence_for(c,1,2)[0]['commit_sha']=='b'*40
            c.execute("update github_schedule set due=0, owner='other',expires=?",(now[0]+100,))
        assert not collector.run_due(api)
        now[0]+=101;assert collector.run_due(api)

