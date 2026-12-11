"""Versioned report archives, consent and stage-specific evidence selection."""
import gzip
import hashlib
import json
import re
import sqlite3
import time
import uuid

from .db import encode

FIELDS = ('业务场景', '团队能力', '预算区间', '部署条件', '硬约束', '候选技术栈', '选择或排除原因', '验证情况')

ELIGIBLE = """SELECT r.id FROM report_versions r JOIN orders o ON o.id=r.order_id
WHERE ((o.consultation_mode='free' AND EXISTS (
 SELECT 1 FROM events e WHERE e.order_id=o.id AND e.revision=r.revision AND e.kind='auto_delivered'
 AND e.result='report_v'||r.version))
 OR (o.consultation_mode!='free' AND EXISTS (
 SELECT 1 FROM review_records v WHERE v.report_id=r.id AND v.decision='approve' AND v.sha256=r.sha256)))
 AND NOT EXISTS (SELECT 1 FROM report_archive a WHERE a.report_id=r.id)"""


def discover_archives(db):
    db.execute('INSERT OR IGNORE INTO archive_queue(report_id) ' + ELIGIBLE)


def compact(value, limit=700):
    return (value if isinstance(value, str) else encode(value))[:limit]


def budget_range(amount):
    for lo,hi in ((0,500),(500,2000),(2000,10000)):
        if amount<=hi: return f'{lo}–{hi} 元'
    return '一万元以上'


def archive(db, report_id):
    r = db.execute("""SELECT r.*,o.goal,o.ability,o.budget,o.consultation_mode FROM report_versions r
                      JOIN orders o ON o.id=r.order_id WHERE r.id=?""", (report_id,)).fetchone()
    body = r['content'].encode()
    if hashlib.sha256(body).hexdigest() != r['sha256']:
        raise ValueError('报告摘要校验失败')
    stages = {}
    for row in db.execute("""SELECT stage,result FROM stage_results WHERE order_id=? AND revision=?
                          AND created_at<=? ORDER BY id""", (r['order_id'], r['revision'], r['created_at'])):
        stages[row['stage']] = json.loads(row['result']).get('content', {}).get('handoff', {}).get('payload', {})
    intake = stages.get('requirement', {})
    arch = stages.get('architecture', {})
    research = stages.get('research', {})
    candidates = [c['name'] for c in research.get('candidates', []) if isinstance(c, dict) and c.get('name')]
    budget_band = budget_range(r['budget'])
    summary = dict(zip(FIELDS, [compact(r['goal']), r['ability'], budget_band,
        compact(arch.get('recommendation', {}).get('conditions') or '待核实'),
        compact(intake.get('hard_constraints', [])), compact(candidates or '未记录'),
        compact(arch.get('recommendation', {}).get('reason') or '通用对比，未作定制选型'), '咨询建议，未记录客户项目实测']))
    permission = db.execute('SELECT enabled FROM report_sharing WHERE report_id=?',(report_id,)).fetchone()
    feedback = db.execute('SELECT scope FROM feedback WHERE report_id=? ORDER BY id DESC LIMIT 1',(report_id,)).fetchone()
    db.execute('INSERT INTO report_archive VALUES(?,?,?,?,?,?)',
               (report_id, gzip.compress(body, mtime=0), r['sha256'], r['consultation_mode']!='free',
                permission[0] if permission else bool(feedback and feedback[0]=='anonymized_share'), time.time()))
    add_document(db, report_id, False, summary)
    db.execute('DELETE FROM archive_queue WHERE report_id=?',(report_id,))


def add_document(db, report_id, shared, summary):
    db.execute('UPDATE case_documents SET active=0 WHERE report_id=? AND shared=?',(report_id,shared))
    db.execute('INSERT INTO case_documents(ref,report_id,shared,summary) VALUES(?,?,?,?)',
               ('case-'+uuid.uuid4().hex, report_id, shared, encode(summary)))


def process_queue(db, limit=10):
    for row in db.execute('SELECT report_id FROM archive_queue WHERE retry_at<=? ORDER BY report_id LIMIT ?',
                          (time.time(),limit)).fetchall():
        rid = row[0]
        db.execute('SAVEPOINT archive_one')
        try:
            archive(db,rid)
        except (ValueError, KeyError, TypeError, AttributeError, sqlite3.DatabaseError) as exc:
            db.execute('ROLLBACK TO archive_one')
            db.execute('UPDATE archive_queue SET error=?,retry_at=? WHERE report_id=?',
                       (type(exc).__name__,time.time()+300,rid))
        finally:
            db.execute('RELEASE archive_one')


def consent(db, rid, enabled):
    db.execute('INSERT OR REPLACE INTO report_sharing VALUES(?,?)',(rid,enabled))
    db.execute('UPDATE report_archive SET consent=? WHERE report_id=?',(enabled,rid))
    if not enabled:
        db.execute('UPDATE case_documents SET active=0 WHERE report_id=? AND shared=1',(rid,))


def review_case(db, rid, useful, public):
    row = db.execute("""SELECT a.*,o.customer FROM report_archive a JOIN report_versions r ON r.id=a.report_id
                        JOIN orders o ON o.id=r.order_id WHERE a.report_id=?""",(rid,)).fetchone()
    if not row:
        raise ValueError('案例不存在')
    if public is not None:
        if not useful or not row['consent']:
            raise ValueError('共享需要客户授权和参考价值审核')
        if set(public)!=set(FIELDS) or any(not isinstance(v,str) or not v.strip() or len(v)>700 for v in public.values()):
            raise ValueError('请完整填写八项脱敏摘要，每项最多700字')
        content=' '.join(public.values())
        if row['customer'] in content or re.search(r'[\w.+-]+@[\w.-]+|1[3-9]\d{9}|(?:订单\s*[#＃]?|[#＃])\s*\d|微信[号：:]|human_feedback|老板意见|内部审核意见', content,re.I):
            raise ValueError('摘要包含客户标识、联系方式或内部意见')
        add_document(db,rid,True,public)
    db.execute('UPDATE report_archive SET useful=? WHERE report_id=?',(useful,rid))
    if not useful:
        db.execute('UPDATE case_documents SET active=0 WHERE report_id=? AND shared=1',(rid,))


def accessible(db, order):
    return db.execute("""SELECT d.ref,d.summary,d.shared,r.version FROM case_documents d
        JOIN report_archive a ON a.report_id=d.report_id JOIN report_versions r ON r.id=a.report_id
        JOIN orders o ON o.id=r.order_id WHERE a.useful=1 AND d.active=1 AND o.id!=?
        AND ((d.shared=0 AND o.user_id=?) OR (d.shared=1 AND a.consent=1 AND o.user_id!=?))""",
        (order['id'],order['user_id'],order['user_id'])).fetchall()


def terms(value):
    # Latin technology names and Chinese bigrams work without external tokenizers.
    text = value.lower()
    words = set(re.findall(r'[a-z0-9][a-z0-9_.+#-]+',text))
    for run in re.findall(r'[\u3400-\u9fff]+',text):
        words.update(run[i:i+2] for i in range(len(run)-1))
    return words


def references(payload):
    ids = set()
    def visit(obj):
        if isinstance(obj, dict):
            for k,v in obj.items():
                if k in ('evidence_refs','used_source_ids') and isinstance(v,list):
                    ids.update(map(str,v))
                elif k != 'sources':
                    visit(v)
        elif isinstance(obj,list):
            for v in obj: visit(v)
    visit(payload)
    return ids


def search(db, order, task, snapshots, upstream, requirements, constraints):
    available = accessible(db,order)
    key = (order['id'],order['revision'])
    db.execute('INSERT OR IGNORE INTO library_scope VALUES(?,?,?)',(*key,encode([r['ref'] for r in available])))
    pinned = set(json.loads(db.execute('SELECT case_ids FROM library_scope WHERE order_id=? AND revision=?',key).fetchone()[0]))
    stage = task['stage']
    query = terms(' '.join([order['goal'],order['ability'],*(constraints or []),*[r['content'] for r in requirements[1:]]]))
    skills = terms(order['ability'])
    focus = set()
    cited = set()
    for row in upstream:
        payload=row['result'].get('content',{}).get('handoff',{}).get('payload',{})
        focus.update(terms(' '.join(c.get('name','') for c in payload.get('candidates',[]))))
        cited |= references(payload)
    docs=[]
    for r in snapshots:
        path=r['path']; repo=r['repository']
        docs.append({'id':f"gh-{r['id']}",'title':repo+' / '+path+' '+(r.get('topic') or ''),
            'excerpt':((r.get('facts') or '')+'\n'+r['content'])[:1800],
            'source':{'type':'repository_snapshot','repository':repo,'commit':r['commit_sha'],'ref':r['ref'],
                      'path':path,'license':r['license'],'kind':r.get('kind') or '固定快照','captured_at':r['captured_at']}})
    for r in available:
        if r['ref'] in pinned:
            summary=json.loads(r['summary'])
            docs.append({'id':r['ref'],'title':summary['业务场景'][:120], 'excerpt':compact(summary,1800),
                         'source':{'type':'case_summary','version':r['version'],'shared':bool(r['shared'])}})
    stage_terms=terms({'requirement':'业务场景 团队能力 预算','research':'候选技术栈 架构框架',
                       'architecture':'部署 安装 维护 成本 dependencies','review':'验证 限制 风险 limitations'}[stage])
    ranked=[]
    for doc in docs:
        title=terms(doc['title']); words=terms(doc['excerpt'])|title
        score=len(query&words)+2*len(query&title)+3*len(focus&title)
        if stage=='review' and doc['id'] in cited: score+=100
        if score:
            fit = min(3,len(skills&words))
            if doc['source']['type']=='case_summary' and budget_range(order['budget']) in doc['excerpt']:
                fit += 3
            ranked.append((score+fit+min(3,len(stage_terms&words)),doc))
    hits=[doc for _,doc in sorted(ranked,key=lambda x:(-x[0],x[1]['id']))[:5]]
    db.execute('INSERT OR REPLACE INTO library_searches VALUES(?,?,?,?,?,?,?,?)',
        (task['id'], task['attempts'], *key, stage, encode([d['id'] for d in hits]),'[]',time.time()))
    return hits


def expired_context(db, context):
    # If an earlier result was informed by withdrawn text, do not send even
    # its paraphrases to the next model call. Restart from clean inputs.
    refs={x['id'] for x in context.get('library_hits',[]) if x['id'].startswith('case-')}
    previous=(context.get('previous_review') or {}).get('content',{}).get('handoff',{})
    refs.update(previous.get('case_dependencies',[]))
    for row in context['upstream']:
        refs.update(row['result']['content'].get('handoff',{}).get('case_dependencies',[]))
    if not refs: return False
    return not refs.issubset({r['ref'] for r in accessible(db,context['order'])})

