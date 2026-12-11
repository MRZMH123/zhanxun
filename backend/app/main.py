import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager
from datetime import datetime, time as day_time, timedelta, timezone
from pathlib import Path
from typing import Literal

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import library
from .db import connect, encode, enqueue, event, init_db, invalidate
from .trusted_clock import clock, quota_period, TrustedTimeUnavailable

hasher = PasswordHasher()
PREFIX = '/api/v1'
QR_ORDER_AMOUNT_CENTS = 300
ORDER_WITH_CHECKOUT = '''
    SELECT o.*, CASE WHEN q.order_id IS NOT NULL THEN 'qr_acknowledged' END AS payment_flow,
           q.method AS payment_method, q.amount_cents AS qr_amount_cents
    FROM orders o LEFT JOIN qr_checkouts q ON q.order_id=o.id'''


@asynccontextmanager
async def lifespan(app):
    init_db()
    yield


app = FastAPI(title='栈讯 · 咨询工作台', lifespan=lifespan)


@app.exception_handler(StarletteHTTPException)
async def http_error(request, exc):
    return JSONResponse({'error': {'code': exc.status_code, 'message': str(exc.detail)}}, status_code=exc.status_code)


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    return JSONResponse({'error': {'code': 422, 'message': '字段格式错误',
                                  'fields': ['.'.join(map(str, e['loc'])) for e in exc.errors()]}}, status_code=422)


@app.exception_handler(Exception)
async def unexpected_error(request, exc):
    return JSONResponse({'error': {'code': 500, 'message': '服务器错误，请重试或联系管理员'}}, status_code=500)


@app.middleware('http')
async def same_origin(request: Request, call_next):
    # Cookie 认证的写请求拒绝跨站来源；Vite 代理保留原 Host。
    origin = request.headers.get('origin')
    if request.method not in ('GET', 'HEAD', 'OPTIONS') and origin:
        if origin.rstrip('/') != f'{request.url.scheme}://{request.headers.get("host")}':
            return JSONResponse({'error': {'code': 403, 'message': '禁止跨站请求'}}, status_code=403)
    return await call_next(request)


def session_cookie(request: Request):
    slot = request.headers.get('X-Session-Slot')
    if slot is None and request.method == 'GET' and request.url.path.endswith('/download'):
        slot = request.query_params.get('slot')
    if slot is None:
        return 'session'  # Existing API clients use the original cookie.
    if not re.fullmatch(r'[a-f0-9]{32}', slot):
        raise HTTPException(400, '无效的登录会话标识')
    return 'session_' + slot


def current_user(request: Request):
    token = request.cookies.get(session_cookie(request), '')
    with connect() as db:
        row = db.execute('SELECT u.id,u.username,u.role,u.blocked FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires>?',
                         (hashlib.sha256(token.encode()).hexdigest(), time.time())).fetchone()
    if not row or row['blocked']:
        raise HTTPException(401, '请先登录')
    return dict(row)


def boss(user=Depends(current_user)):
    if user['role'] != 'boss':
        raise HTTPException(403, '仅老板可操作')
    return user


def owned(db, order_id, user):
    row = db.execute(ORDER_WITH_CHECKOUT + ' WHERE o.id=?', (order_id,)).fetchone()
    if not row or (user['role'] != 'boss' and row['user_id'] != user['id']):
        raise HTTPException(404, '订单不存在')
    return dict(row)


def idempotent(db, user, key, action, payload, operation):
    fingerprint = hashlib.sha256(encode([action, payload]).encode()).hexdigest()
    existing = db.execute('SELECT * FROM requests WHERE user_id=? AND key=?', (user['id'], key)).fetchone()
    if existing:
        if existing['fingerprint'] != fingerprint:
            raise HTTPException(409, '幂等键已用于不同请求')
        return json.loads(existing['response'])
    response = operation()
    db.execute('INSERT INTO requests VALUES(?,?,?,?)', (user['id'], key, fingerprint, encode(response)))
    return response


def request_key(idempotency_key: str = Header(min_length=8, max_length=120)):
    return idempotency_key


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=40, pattern=r'^[a-zA-Z0-9_-]+$')
    password: str = Field(min_length=8, max_length=128)


class NewOrder(BaseModel):
    customer: str = Field(min_length=1, max_length=100)
    goal: str = Field(min_length=1, max_length=4000)
    budget: float = Field(ge=0, le=1e9, allow_inf_nan=False)
    ability: str = Field(min_length=1, max_length=200)
    timeline: str = Field(min_length=1, max_length=100)
    scenario: Literal['normal', 'question', 'rework_once', 'over_limit', 'demo'] = 'demo'
    consultation_mode: Literal['free', 'paid'] = 'free'
    payment_method: Literal['wechat', 'alipay'] | None = None
    payment_flow: Literal['qr_acknowledged'] | None = None


class Supplement(BaseModel):
    content: str = Field(min_length=1, max_length=4000)


class ConstraintConfirmation(BaseModel):
    revision: int = Field(ge=1)
    constraints: list[str] = Field(max_length=30)


class PinOrder(BaseModel):
    pinned: bool


class QuotaCredit(BaseModel):
    count: Literal[1, 2, 3]


class SupportMessage(BaseModel):
    content: str = Field(min_length=1, max_length=100)


class SupportRead(BaseModel):
    through_id: int = Field(ge=1)


class Review(BaseModel):
    version: int = Field(ge=1)
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    decision: Literal['approve', 'reject']
    comment: str = Field(default='', max_length=4000)


class Feedback(BaseModel):
    report_id: int | None = Field(default=None,ge=1)
    rating: int = Field(ge=1, le=5)
    scope: Literal['private', 'anonymized_share']
    comment: str = Field(default='', max_length=4000)


@app.post(PREFIX + '/auth/register')
def register(body: Credentials):
    password = hasher.hash(body.password)
    with connect() as db:
        try:
            db.execute("INSERT INTO users(username,password,role) VALUES(?,?,'customer')", (body.username, password))
        except sqlite3.IntegrityError:
            raise HTTPException(409, '用户名已存在')
    return {'ok': True}


@app.post(PREFIX + '/auth/login')
def login(body: Credentials, request: Request, response: Response):
    cookie = session_cookie(request)
    with connect() as db:
        row = db.execute('SELECT * FROM users WHERE username=?', (body.username,)).fetchone()
    try:
        if not row or not hasher.verify(row['password'], body.password):
            raise HTTPException(401, '用户名或密码错误')
    except VerificationError:
        raise HTTPException(401, '用户名或密码错误')
    if row['blocked']:
        raise HTTPException(403, '此账户已停用，请联系管理员')
    token = secrets.token_urlsafe(32)
    with connect() as db:
        db.execute('DELETE FROM sessions WHERE expires<=?', (time.time(),))
        db.execute('INSERT INTO sessions VALUES(?,?,?)', (hashlib.sha256(token.encode()).hexdigest(), row['id'], time.time() + 86400))
    response.set_cookie(cookie, token, httponly=True, samesite='strict', max_age=86400,
                        secure=os.getenv('COOKIE_SECURE') == '1', path='/')
    return {'id': row['id'], 'username': row['username'], 'role': row['role']}


@app.post(PREFIX + '/auth/logout')
def logout(request: Request, response: Response):
    with connect() as db:
        db.execute('DELETE FROM sessions WHERE token=?', (hashlib.sha256(request.cookies.get(session_cookie(request), '').encode()).hexdigest(),))
    response.delete_cookie(session_cookie(request), path='/')
    return {'ok': True}


@app.get(PREFIX + '/auth/me')
def me(user=Depends(current_user)):
    return user


def daily_quota(db, user_id, now=None):
    timestamp = clock.now() if now is None else now
    period = quota_period(timestamp)
    used = db.execute("SELECT COUNT(*) FROM orders WHERE user_id=? AND consultation_mode='free' AND created_at>=? AND created_at<?",
                      (user_id, period['start'], period['end'])).fetchone()[0]
    credits = db.execute('SELECT COALESCE(SUM(count),0) FROM quota_credits WHERE user_id=? AND day_start=?', (user_id, period['start'])).fetchone()[0]
    used = max(0, used - credits)
    return {'limit': 3, 'used': used, 'remaining': max(0, 3-used), 'timezone': 'Asia/Shanghai',
            'resets_at': period['resets_at'], 'seconds_until_reset': period['seconds_until_reset']}


def trusted_now():
    try:
        return clock.now()
    except TrustedTimeUnavailable:
        raise HTTPException(503, '北京时间校准暂不可用，请稍后再试')


@app.get(PREFIX + '/quota')
def quota(user=Depends(current_user)):
    if user['role'] != 'customer': raise HTTPException(403, '仅客户可以查询免费额度')
    now = trusted_now()
    with connect() as db:
        return daily_quota(db, user['id'], now)


@app.post(PREFIX + '/orders')
def create_order(body: NewOrder, user=Depends(current_user), key=Depends(request_key)):
    if user['role'] != 'customer':
        raise HTTPException(403, '请使用客户账号建单')
    qr_checkout = body.payment_flow == 'qr_acknowledged'
    if qr_checkout and (body.consultation_mode != 'paid' or not body.payment_method):
        raise HTTPException(422, '扫码确认需要选择收费咨询和扫码方式')
    if body.consultation_mode == 'free':
        trusted_now()  # Calibrate before acquiring the database write lock.
    with connect() as db:
        def create():
            now = trusted_now() if body.consultation_mode == 'free' else time.time()
            if body.consultation_mode == 'free' and daily_quota(db, user['id'], now)['remaining'] == 0:
                raise HTTPException(429, '今日免费咨询次数已用完，北京时间0点重置')
            oid = db.execute('''INSERT INTO orders(user_id,customer,goal,budget,ability,timeline,scenario,created_at,consultation_mode,is_simulated)
                                VALUES(?,?,?,?,?,?,?,?,?,?)''',
                             (user['id'], body.customer, body.goal, body.budget, body.ability, body.timeline, body.scenario, now, body.consultation_mode, int(not qr_checkout))).lastrowid
            db.execute('INSERT INTO requirements(order_id,revision,content) VALUES(?,1,?)', (oid, body.model_dump_json(exclude={'payment_flow'})))
            enqueue(db, oid, 'requirement', 1, f'initial:{oid}')
            event(db, oid, 'requirement', 1, 'created', 'qr_checkout' if qr_checkout else 'simulated')
            if qr_checkout:
                db.execute('INSERT INTO qr_checkouts(order_id,method,amount_cents) VALUES(?,?,?)',
                           (oid, body.payment_method, QR_ORDER_AMOUNT_CENTS))
                event(db, oid, 'requirement', 1, 'qr_acknowledged', body.payment_method)
            elif body.consultation_mode == 'paid' and body.payment_method:
                event(db, oid, 'requirement', 1, 'simulated_payment', body.payment_method)
            return {'id': oid}
        return idempotent(db, user, key, 'create_order', body.model_dump(exclude_none=True), create)


@app.get(PREFIX + '/orders')
def list_orders(user=Depends(current_user)):
    with connect() as db:
        orders = [dict(r) for r in db.execute(ORDER_WITH_CHECKOUT + ' WHERE o.user_id=? OR ? ORDER BY o.pinned DESC, o.id DESC',
                                              (user['id'], user['role'] == 'boss'))]
        for order in orders:
            last_review = db.execute('''SELECT rr.decision FROM review_records rr
                JOIN report_versions r ON r.id=rr.report_id
                WHERE r.order_id=? AND r.revision=? ORDER BY rr.id DESC LIMIT 1''',
                                     (order['id'], order['revision'])).fetchone()
            notice = None
            if order['consultation_mode'] == 'free' and order['status'] == 'approved':
                report = db.execute('SELECT * FROM report_versions WHERE order_id=? ORDER BY version DESC LIMIT 1', (order['id'],)).fetchone()
                if report and deliverable(db, order, dict(report)):
                    notice = 'approved'
            elif last_review and last_review['decision'] == 'reject':
                notice = 'improving'
            elif last_review and last_review['decision'] == 'approve':
                report = db.execute('SELECT * FROM report_versions WHERE order_id=? ORDER BY version DESC LIMIT 1', (order['id'],)).fetchone()
                if report and deliverable(db, order, dict(report)):
                    notice = 'approved'
            order['customer_notice'] = notice
            if user['role'] != 'boss':
                order['review_comment'] = ''
        return orders


def requests_constraints(status, questions):
    return status == 'awaiting_input' and any(
        '确认硬约束' in q or '预算是否为硬约束' in q for q in questions)


@app.get(PREFIX + '/orders/{order_id}')
def order_detail(order_id: int, user=Depends(current_user)):
    with connect() as db:
        order = owned(db, order_id, user)
        if user['role'] != 'boss':
            order['review_comment'] = ''
        order['questions'] = json.loads(order['questions'])
        row = db.execute('SELECT constraints_json FROM confirmed_constraints WHERE order_id=? AND revision=?',
                         (order_id, order['revision'])).fetchone()
        order['confirmed_constraints'] = json.loads(row[0]) if row else None
        order['requests_constraints'] = row is None and requests_constraints(order['status'], order['questions'])
        order['tasks'] = [dict(r) for r in db.execute('SELECT id,stage,revision,status,attempts,error FROM tasks WHERE order_id=? ORDER BY id', (order_id,))]
        order['requirements'] = [dict(r) for r in db.execute('SELECT revision,content FROM requirements WHERE order_id=? ORDER BY revision', (order_id,))]
        return order


@app.post(PREFIX + '/orders/{order_id}/pin')
def pin_order(order_id: int, body: PinOrder, user=Depends(current_user), key=Depends(request_key)):
    if user['role'] != 'customer': raise HTTPException(403, '仅客户可操作自己的订单')
    with connect() as db:
        owned(db, order_id, user)
        def update():
            db.execute('UPDATE orders SET pinned=? WHERE id=? AND user_id=?', (int(body.pinned), order_id, user['id']))
            return {'pinned': body.pinned}
        return idempotent(db, user, key, f'pin:{order_id}', body.model_dump(), update)


@app.post(PREFIX + '/orders/{order_id}/cancel')
def cancel_order(order_id: int, user=Depends(current_user), key=Depends(request_key)):
    if user['role'] != 'customer': raise HTTPException(403, '仅客户可操作自己的订单')
    with connect() as db:
        order = owned(db, order_id, user)
        def cancel():
            if order['status'] in ('approved', 'delivered', 'cancelled'):
                raise HTTPException(409, '已交付或已撤销的订单不能撤销')
            db.execute("UPDATE tasks SET status='failed',error='cancelled',lease_until=0,row_version=row_version+1 WHERE order_id=? AND status IN ('pending','leased','running','needs_human')", (order_id,))
            db.execute("UPDATE stage_runs SET status='cancelled',finished_at=? WHERE finished_at IS NULL AND task_id IN (SELECT id FROM tasks WHERE order_id=?)", (time.time(), order_id))
            db.execute("UPDATE orders SET status='cancelled',questions='[]' WHERE id=?", (order_id,))
            event(db, order_id, 'requirement', order['revision'], 'cancelled')
            return {'status': 'cancelled'}
        return idempotent(db, user, key, f'cancel:{order_id}', {}, cancel)


@app.post(PREFIX + '/orders/{order_id}/retry-free')
def retry_free_order(order_id: int, user=Depends(current_user), key=Depends(request_key)):
    if user['role'] != 'customer': raise HTTPException(403, '仅客户可重试自己的咨询')
    with connect() as db:
        order = owned(db, order_id, user)
        def retry():
            if order['consultation_mode'] != 'free' or order['status'] != 'failed':
                raise HTTPException(409, '只有生成失败的免费咨询可以重试')
            task = db.execute("SELECT * FROM tasks WHERE order_id=? AND revision=? AND status='failed' ORDER BY id DESC LIMIT 1", (order_id, order['revision'])).fetchone()
            if not task: raise HTTPException(409, '找不到可重试的任务')
            db.execute("UPDATE orders SET status='queued' WHERE id=?", (order_id,))
            enqueue(db, order_id, task['stage'], order['revision'], f'free_retry:{task["id"]}', task['correlation_id'])
            event(db, order_id, task['stage'], order['revision'], 'free_retry')
            return {'status': 'queued'}
        return idempotent(db, user, key, f'free_retry:{order_id}', {}, retry)


def revise_order(db, order, content):
    order_id = order['id']
    revision = order['revision'] + 1
    db.execute("UPDATE orders SET revision=?,status='queued',questions='[]',reworks=0,review_comment='' WHERE id=?", (revision, order_id))
    db.execute('INSERT INTO requirements(order_id,revision,content) VALUES(?,?,?)', (order_id, revision, content))
    db.execute("UPDATE tasks SET status='failed',error='superseded',row_version=row_version+1 WHERE order_id=? AND status IN ('pending','leased','running','needs_human')", (order_id,))
    db.execute("""UPDATE stage_runs SET status='superseded',finished_at=?
                  WHERE finished_at IS NULL AND task_id IN
                  (SELECT id FROM tasks WHERE order_id=? AND error='superseded')""", (time.time(), order_id))
    invalidate(db, order_id, 'requirement')
    enqueue(db, order_id, 'requirement', revision, f'revision:{order_id}:{revision}')
    return revision


@app.post(PREFIX + '/orders/{order_id}/requirements')
def supplement(order_id: int, body: Supplement, user=Depends(current_user), key=Depends(request_key)):
    with connect() as db:
        order = owned(db, order_id, user)
        def update():
            if order['status'] == 'cancelled':
                raise HTTPException(409, '已撤销的订单不能继续处理')
            revision = revise_order(db, order, body.content)
            db.execute('''INSERT INTO confirmed_constraints SELECT order_id, ?, constraints_json
                          FROM confirmed_constraints WHERE order_id=? AND revision=?''',
                       (revision, order_id, order['revision']))
            event(db, order_id, 'requirement', revision, 'supplemented')
            return {'revision': revision}
        return idempotent(db, user, key, f'supplement:{order_id}', body.model_dump(), update)


@app.post(PREFIX + '/orders/{order_id}/constraints')
def confirm_constraints(order_id: int, body: ConstraintConfirmation, user=Depends(current_user), key=Depends(request_key)):
    if user['role'] != 'customer':
        raise HTTPException(403, '仅客户可确认硬约束')
    values = [value.strip() for value in body.constraints]
    if len(values) == 1 and values[0].rstrip('。') in ('无', '无硬约束', '没有硬约束'):
        values = []
    if any(not value or len(value) > 500 for value in values) or len(set(values)) != len(values):
        raise HTTPException(422, '硬约束不能为空、重复或超过500字')
    with connect() as db:
        order = owned(db, order_id, user)
        def confirm():
            if order['revision'] != body.revision or order['status'] == 'cancelled':
                raise HTTPException(409, '订单版本或状态已变更，请刷新')
            exists = db.execute('SELECT constraints_json FROM confirmed_constraints WHERE order_id=? AND revision=?',
                                (order_id, body.revision)).fetchone()
            if exists:
                if json.loads(exists[0]) == values:
                    return {'ok': True, 'revision': body.revision}
                note = '更改硬约束：' + ('；'.join(values) or '无硬约束')
                revision = revise_order(db, order, note)
                db.execute('INSERT INTO confirmed_constraints VALUES(?,?,?)', (order_id, revision, encode(values)))
                event(db, order_id, 'requirement', revision, 'constraints_changed')
                return {'ok': True, 'revision': revision}
            if not requests_constraints(order['status'], json.loads(order['questions'])):
                raise HTTPException(409, '当前订单未请求确认硬约束')
            db.execute('INSERT INTO confirmed_constraints VALUES(?,?,?)', (order_id, body.revision, encode(values)))
            db.execute("UPDATE orders SET status='queued',questions='[]' WHERE id=?", (order_id,))
            enqueue(db, order_id, 'requirement', body.revision, f'constraints:{order_id}:{body.revision}')
            event(db, order_id, 'requirement', body.revision, 'constraints_confirmed')
            return {'ok': True, 'revision': body.revision}
        return idempotent(db, user, key, f'constraints:{order_id}', body.model_dump(), confirm)


@app.get(PREFIX + '/orders/{order_id}/events')
def events(order_id: int, user=Depends(current_user)):
    with connect() as db:
        owned(db, order_id, user)
        return [dict(r) for r in db.execute('SELECT * FROM events WHERE order_id=? ORDER BY id', (order_id,))]


@app.get(PREFIX + '/support/unread')
def support_unread(user=Depends(current_user)):
    if user['role'] != 'customer': raise HTTPException(403, '仅客户可查看未读消息')
    with connect() as db:
        return {'orders': [r['order_id'] for r in db.execute("SELECT DISTINCT m.order_id FROM support_messages m JOIN orders o ON o.id=m.order_id WHERE o.user_id=? AND m.sender_role='boss' AND m.read_at IS NULL", (user['id'],))]}


@app.get(PREFIX + '/support/tickets')
def support_tickets(user=Depends(boss)):
    with connect() as db:
        return [dict(r) for r in db.execute("""SELECT o.id AS order_id,o.user_id,o.customer,o.goal,
            (SELECT COUNT(*) FROM support_messages u WHERE u.order_id=o.id AND u.sender_role='customer' AND u.read_at IS NULL) AS unread_count,
            m.content AS last_message,m.created_at AS last_at
            FROM orders o JOIN support_messages m ON m.id=(SELECT MAX(id) FROM support_messages WHERE order_id=o.id)
            ORDER BY m.id DESC""")]


@app.get(PREFIX + '/orders/{order_id}/support')
def support_history(order_id: int, user=Depends(current_user)):
    with connect() as db:
        owned(db, order_id, user)
        messages = [dict(r) for r in db.execute('SELECT id,sender_role AS sender,content,created_at FROM support_messages WHERE order_id=? ORDER BY id', (order_id,))]
        other = 'boss' if user['role'] == 'customer' else 'customer'
        unread = db.execute('SELECT COUNT(*) FROM support_messages WHERE order_id=? AND sender_role=? AND read_at IS NULL', (order_id, other)).fetchone()[0]
        return {'order_id': order_id, 'messages': messages, 'unread_count': unread}


@app.post(PREFIX + '/orders/{order_id}/support')
def support_send(order_id: int, body: SupportMessage, user=Depends(current_user), key=Depends(request_key)):
    content = body.content.strip()
    if not content: raise HTTPException(422, '消息不能为空')
    with connect() as db:
        order = owned(db, order_id, user)
        def send():
            if user['role'] == 'boss' and not db.execute('SELECT 1 FROM support_messages WHERE order_id=?', (order_id,)).fetchone():
                raise HTTPException(409, '客户尚未发起客服工单')
            message_id = db.execute('INSERT INTO support_messages(order_id,sender_id,sender_role,content,created_at) VALUES(?,?,?,?,?)',
                                    (order_id,user['id'],user['role'],content,time.time())).lastrowid
            return {'id': message_id}
        return idempotent(db, user, key, f'support_send:{order_id}', body.model_dump(), send)


@app.post(PREFIX + '/orders/{order_id}/support/read')
def support_read(order_id: int, body: SupportRead, user=Depends(current_user), key=Depends(request_key)):
    with connect() as db:
        owned(db, order_id, user)
        def mark():
            other = 'boss' if user['role'] == 'customer' else 'customer'
            db.execute('UPDATE support_messages SET read_at=? WHERE order_id=? AND sender_role=? AND read_at IS NULL AND id<=?',
                       (time.time(), order_id, other, body.through_id))
            return {'ok': True}
        return idempotent(db, user, key, f'support_read:{order_id}', body.model_dump(), mark)


@app.get(PREFIX + '/admin/orders/{order_id}/handoffs')
def order_handoffs(order_id: int, user=Depends(boss)):
    """Boss-only work sheets, including superseded results for comparing revisions."""
    with connect() as db:
        owned(db, order_id, user)
        rows = db.execute("""SELECT id,stage,revision,stale,result FROM stage_results
                             WHERE order_id=? ORDER BY id""", (order_id,))
        return [{'id': r['id'], 'stage': r['stage'], 'requirement_revision': r['revision'],
                 'stale': bool(r['stale']), 'handoff': json.loads(r['result'])['content'].get('handoff')}
                for r in rows]


def rejection_target(db, order):
    # A-only installations may still have pre-integration mock results. A new
    # report must be based on B-native intake and research for this revision.
    rows = db.execute("""SELECT stage,result FROM stage_results WHERE order_id=? AND revision=?
                         AND stale=0 AND stage IN ('requirement','research')""",
                      (order['id'], order['revision']))
    expected = {'requirement': 'intake', 'research': 'research'}
    reusable = set()
    for row in rows:
        handoff = json.loads(row['result'])['content'].get('handoff') or {}
        if (handoff.get('stage') == expected[row['stage']] and handoff.get('status') == 'completed'
                and handoff.get('schema_version') == '0.1'):
            reusable.add(row['stage'])
    return 'architecture' if reusable == set(expected) else 'requirement'


def latest_report(db, order):
    row = db.execute('SELECT * FROM report_versions WHERE order_id=? ORDER BY version DESC LIMIT 1', (order['id'],)).fetchone()
    if not row:
        raise HTTPException(404, '尚未生成报告')
    return dict(row)


def deliverable(db, order, report):
    if order['consultation_mode'] == 'free':
        return (order['status'] == 'approved' and report['revision'] == order['revision']
                and hashlib.sha256(report['content'].encode()).hexdigest() == report['sha256'])
    review = db.execute('SELECT * FROM review_records WHERE report_id=? ORDER BY id DESC LIMIT 1', (report['id'],)).fetchone()
    return (order['status'] == 'approved' and report['revision'] == order['revision'] and review
            and review['decision'] == 'approve' and review['sha256'] == report['sha256']
            and hashlib.sha256(report['content'].encode()).hexdigest() == report['sha256'])


@app.get(PREFIX + '/orders/{order_id}/reports')
def reports(order_id: int, user=Depends(current_user)):
    with connect() as db:
        order = owned(db, order_id, user)
        rows = [dict(r) for r in db.execute('SELECT * FROM report_versions WHERE order_id=? ORDER BY version DESC', (order_id,))]
        for i, row in enumerate(rows):
            archived = db.execute('SELECT consent FROM report_archive WHERE report_id=?',(row['id'],)).fetchone()
            row['shared_consent'] = bool(archived and archived[0])
            row['archived'] = bool(archived)
            row['downloadable'] = bool(i == 0 and deliverable(db, order, row))
            if user['role'] != 'boss' and not row['downloadable']:
                row.pop('content')
        return rows


@app.post(PREFIX + '/orders/{order_id}/review')
def review_report(order_id: int, body: Review, user=Depends(boss), key=Depends(request_key)):
    with connect() as db:
        order = owned(db, order_id, user)
        def review():
            report = latest_report(db, order)
            if (order['status'] != 'pending_approval' or report['revision'] != order['revision']
                    or report['version'] != body.version or report['sha256'] != body.sha256
                    or hashlib.sha256(report['content'].encode()).hexdigest() != body.sha256):
                raise HTTPException(409, '报告状态、版本或摘要已变更，请刷新')
            if body.decision == 'reject' and not body.comment.strip():
                raise HTTPException(422, '驳回必须填写意见')
            db.execute('INSERT INTO review_records(report_id,boss_id,decision,sha256,comment,created_at) VALUES(?,?,?,?,?,?)',
                       (report['id'], user['id'], body.decision, body.sha256, body.comment, time.time()))
            state = 'approved' if body.decision == 'approve' else 'queued'
            db.execute('UPDATE orders SET status=?,review_comment=? WHERE id=?', (state, body.comment, order_id))
            if body.decision == 'approve':
                db.execute('INSERT OR IGNORE INTO archive_queue(report_id) VALUES(?)',(report['id'],))
                library.process_queue(db)
            if body.decision == 'reject':
                target_stage = rejection_target(db, order)
                invalidate(db, order_id, target_stage)
                enqueue(db, order_id, target_stage, order['revision'], f'reject:{report["id"]}')
            event(db, order_id, 'review', order['revision'], body.decision, f'report_v{body.version}')
            return {'status': state}
        return idempotent(db, user, key, f'review:{order_id}', body.model_dump(), review)


@app.get(PREFIX + '/orders/{order_id}/download')
def download(order_id: int, user=Depends(current_user)):
    with connect() as db:
        order = owned(db, order_id, user)
        report = latest_report(db, order)
        if not deliverable(db, order, report):
            raise HTTPException(409, '当前报告尚未通过版本和摘要审批校验')
        event(db, order_id, 'review', order['revision'], 'download', f'report_v{report["version"]}')
        return Response(report['content'].encode(), media_type='text/markdown; charset=utf-8', headers={
            'Content-Disposition': f'attachment; filename="order-{order_id}-v{report["version"]}.md"',
            'X-Content-SHA256': report['sha256'], 'Cache-Control': 'no-store'})


@app.post(PREFIX + '/orders/{order_id}/feedback')
def feedback(order_id: int, body: Feedback, user=Depends(current_user), key=Depends(request_key)):
    with connect() as db:
        order = owned(db, order_id, user)
        if user['role'] != 'customer':
            raise HTTPException(403, '仅客户可反馈')
        def save():
            report = latest_report(db, order)
            if body.report_id is not None and body.report_id != report['id']:
                raise HTTPException(409,'报告版本已变更，请重新确认授权范围')
            if not deliverable(db, order, report):
                raise HTTPException(409, '报告未交付')
            db.execute('INSERT INTO feedback(order_id,user_id,report_id,rating,scope,comment,created_at) VALUES(?,?,?,?,?,?,?)',
                       (order_id, user['id'], report['id'], body.rating, body.scope, body.comment, time.time()))
            library.consent(db, report['id'], body.scope == 'anonymized_share')
            event(db, order_id, 'review', order['revision'], 'feedback', body.scope)
            return {'ok': True}
        return idempotent(db, user, key, f'feedback:{order_id}', body.model_dump(), save)


@app.get(PREFIX + '/admin/tasks')
def human_tasks(user=Depends(boss)):
    with connect() as db:
        tasks = [dict(r) for r in db.execute("""SELECT t.*,
            json_extract(s.result, '$.content.handoff.issues[0].message') AS validation_error,
            json_extract(s.result, '$.next_action') AS last_action
            FROM tasks t LEFT JOIN stage_results s ON s.task_id=t.id
            WHERE t.status='needs_human' ORDER BY t.id""")]
        for task in tasks:
            task['unresolved_checks'] = []
            if task['stage'] == 'review':
                architecture = db.execute('''SELECT result FROM stage_results
                    WHERE order_id=? AND revision=? AND stage='architecture' AND stale=0
                    ORDER BY id DESC LIMIT 1''', (task['order_id'], task['revision'])).fetchone()
                if architecture:
                    payload = json.loads(architecture['result']).get('content', {}).get('handoff', {}).get('payload', {})
                    task['unresolved_checks'] = [check for check in payload.get('constraint_checks', [])
                                                 if check.get('result') in ('fail', 'unknown')]
        return tasks


@app.post(PREFIX + '/admin/support/{order_id}/block')
def block_customer(order_id: int, user=Depends(boss), key=Depends(request_key)):
    with connect() as db:
        order = owned(db, order_id, user)
        def block():
            db.execute('UPDATE users SET blocked=1 WHERE id=? AND role=?', (order['user_id'], 'customer'))
            db.execute('DELETE FROM sessions WHERE user_id=?', (order['user_id'],))
            db.execute("UPDATE tasks SET status='failed',error='account_blocked',lease_until=0,row_version=row_version+1 WHERE order_id IN (SELECT id FROM orders WHERE user_id=?) AND status IN ('pending','leased','running','needs_human')", (order['user_id'],))
            db.execute("UPDATE stage_runs SET status='cancelled',finished_at=? WHERE finished_at IS NULL AND task_id IN (SELECT id FROM tasks WHERE error='account_blocked' AND order_id IN (SELECT id FROM orders WHERE user_id=?))", (time.time(), order['user_id']))
            db.execute("UPDATE orders SET status='cancelled',questions='[]' WHERE user_id=? AND status NOT IN ('approved','cancelled')", (order['user_id'],))
            event(db, order_id, 'requirement', order['revision'], 'account_blocked')
            return {'blocked': True}
        return idempotent(db, user, key, f'support_block:{order_id}', {}, block)


@app.post(PREFIX + '/admin/support/{order_id}/credit')
def credit_free_quota(order_id: int, body: QuotaCredit, user=Depends(boss), key=Depends(request_key)):
    trusted_now()
    with connect() as db:
        order = owned(db, order_id, user)
        def credit():
            now = trusted_now()
            period = quota_period(now)
            quota = daily_quota(db, order['user_id'], now)
            if body.count > quota['used']:
                raise HTTPException(409, '回调次数不能超过该用户今天已使用且尚未回调的免费次数')
            db.execute('INSERT INTO quota_credits(user_id,order_id,boss_id,count,day_start,created_at) VALUES(?,?,?,?,?,?)',
                       (order['user_id'], order_id, user['id'], body.count, period['start'], now))
            event(db, order_id, 'requirement', order['revision'], 'quota_credited', str(body.count))
            return {'credited': body.count, 'remaining': quota['remaining'] + body.count, 'resets_at': period['resets_at']}
        return idempotent(db, user, key, f'support_credit:{order_id}', body.model_dump(), credit)


@app.post(PREFIX + '/admin/support/{order_id}/refund')
def simulate_refund(order_id: int, user=Depends(boss), key=Depends(request_key)):
    with connect() as db:
        order = owned(db, order_id, user)
        def refund():
            if order['consultation_mode'] != 'paid' or not order['is_simulated']:
                raise HTTPException(409, '当前只能为模拟付费订单登记模拟退款')
            if db.execute('SELECT 1 FROM simulated_refunds WHERE order_id=?', (order_id,)).fetchone():
                raise HTTPException(409, '该订单已登记模拟退款')
            db.execute("INSERT INTO simulated_refunds(order_id,boss_id,amount_cents,status,created_at) VALUES(?,?,300,'simulated',?)", (order_id, user['id'], time.time()))
            event(db, order_id, 'requirement', order['revision'], 'simulated_refund', '300')
            return {'status': 'simulated', 'amount_cents': 300, 'message': '已登记模拟退款，未发生真实资金回退'}
        return idempotent(db, user, key, f'support_refund:{order_id}', {}, refund)


@app.post(PREFIX + '/admin/tasks/{task_id}/retry')
def retry_task(task_id: int, body: Supplement, user=Depends(boss), key=Depends(request_key)):
    with connect() as db:
        def retry():
            task = db.execute("SELECT * FROM tasks WHERE id=? AND status='needs_human'", (task_id,)).fetchone()
            if not task:
                raise HTTPException(409, '任务不在人工队列')
            order = owned(db, task['order_id'], user)
            if task['revision'] != order['revision']:
                raise HTTPException(409, '旧需求任务不能重试')
            db.execute("UPDATE tasks SET status='failed',error='manual_retry',row_version=row_version+1 WHERE id=?", (task_id,))
            db.execute("UPDATE orders SET status='queued',review_comment=? WHERE id=?", (body.content, order['id']))
            enqueue(db, order['id'], task['stage'], task['revision'], f'manual:{task_id}')
            event(db, order['id'], task['stage'], task['revision'], 'manual_retry')
            return {'ok': True}
        return idempotent(db, user, key, f'retry:{task_id}', body.model_dump(), retry)


@app.get(PREFIX + '/admin/monitor')
def monitor(user=Depends(boss)):
    from .worker import MEMORY_LIMIT_MB, memory_mb
    with connect() as db:
        return {'api_memory_mb': round(memory_mb(), 2), 'worker_limit_mb': MEMORY_LIMIT_MB,
                'workers': [dict(r) for r in db.execute('SELECT * FROM worker_health WHERE seen_at>?', (time.time() - 45,))],
                'tasks': {r['status']: r['n'] for r in db.execute('SELECT status,COUNT(*) n FROM tasks GROUP BY status')},
                'expired_leases': db.execute("SELECT COUNT(*) FROM tasks WHERE status IN ('leased','running') AND lease_until<=?", (time.time(),)).fetchone()[0],
                'last_event_at': db.execute('SELECT MAX(created_at) FROM events').fetchone()[0],
                'knowledge': [dict(r) for r in db.execute('SELECT repository,ref,commit_sha,path,captured_at,license FROM knowledge_snapshots ORDER BY id DESC LIMIT 1')]}


@app.get(PREFIX + '/admin/dashboard')
def dashboard(user=Depends(boss)):
    """Count recorded order activity and expose public snapshot metadata only."""
    tz = timezone(timedelta(hours=8))
    today = datetime.now(tz).date()
    start = datetime.combine(today, day_time.min, tzinfo=tz).timestamp()
    end = datetime.combine(today + timedelta(days=1), day_time.min, tzinfo=tz).timestamp()
    with connect() as db:
        stats = db.execute('''SELECT COUNT(DISTINCT user_id) AS customers,
                                     COUNT(*) AS orders,
                                     COALESCE(SUM(CASE WHEN is_simulated=1 THEN 1 ELSE 0 END),0) AS simulated_orders,
                                     COUNT(q.order_id) AS qr_orders, COALESCE(SUM(q.amount_cents),0) AS qr_amount_cents
                              FROM orders o LEFT JOIN qr_checkouts q ON q.order_id=o.id
                              WHERE o.created_at>=? AND o.created_at<?''', (start, end)).fetchone()
        snapshots = [dict(row) for row in db.execute('''SELECT repository,ref,commit_sha,path,captured_at,license
                                                        FROM knowledge_snapshots ORDER BY captured_at DESC, id DESC LIMIT 50''')]
        rows = db.execute('SELECT result FROM stage_results').fetchall()
    counts = {'input_tokens': 0, 'output_tokens': 0}
    recorded_calls = missing_usage = 0
    for row in rows:
        try:
            handoff = json.loads(row['result']).get('content', {}).get('handoff', {})
            usage = handoff.get('usage') or {}
            incoming, outgoing = usage.get('input_tokens'), usage.get('output_tokens')
            if (isinstance(incoming, int) and not isinstance(incoming, bool) and incoming >= 0
                    and isinstance(outgoing, int) and not isinstance(outgoing, bool) and outgoing >= 0):
                counts['input_tokens'] += incoming
                counts['output_tokens'] += outgoing
                recorded_calls += 1
            else:
                missing_usage += 1
        except (TypeError, ValueError, AttributeError):
            missing_usage += 1
    # No model-call ledger exists for failed attempts or overwritten calls.
    return {'today': {'timezone': 'Asia/Shanghai', 'date': today.isoformat(), 'start_unix': start,
                      'customers': stats['customers'], 'orders': stats['orders'],
                      'simulated_orders': stats['simulated_orders'], 'qr_orders': stats['qr_orders'],
                      'qr_amount_cents': stats['qr_amount_cents'], 'real_payments': None, 'visits': None},
            'tokens': {'input_tokens': counts['input_tokens'] if recorded_calls else None,
                       'output_tokens': counts['output_tokens'] if recorded_calls else None,
                       'recorded_calls': recorded_calls, 'missing_usage': missing_usage, 'complete': False},
            'knowledge': snapshots}


class CaseReview(BaseModel):
    useful: bool
    public_summary: dict[str,str] | None = None


class SourceApproval(BaseModel):
    repo: str = Field(max_length=160)


@app.post(PREFIX + '/orders/{order_id}/reports/{rid}/withdraw')
def withdraw(order_id:int, rid:int, user=Depends(current_user)):
    if user['role'] != 'customer':
        raise HTTPException(403,'仅报告所属客户可撤回授权')
    with connect() as db:
        owned(db,order_id,user)
        if not db.execute('SELECT 1 FROM report_versions WHERE id=? AND order_id=?',(rid,order_id)).fetchone():
            raise HTTPException(404,'报告不存在')
        library.consent(db,rid,False)
        return {'ok':True}


@app.get(PREFIX + '/admin/library')
def library_overview(user=Depends(boss)):
    with connect() as db:
        cases = [dict(r) for r in db.execute("""SELECT a.report_id,a.useful,a.consent,r.order_id,r.version,
                 o.customer,o.consultation_mode,d.summary,
                 (SELECT summary FROM case_documents p WHERE p.report_id=r.id AND p.shared=1 AND active=1) AS public_summary
                 FROM report_archive a JOIN report_versions r ON r.id=a.report_id JOIN orders o ON o.id=r.order_id
                 JOIN case_documents d ON d.report_id=a.report_id AND d.shared=0 ORDER BY r.id DESC""")]
        for c in cases:
            c['summary']=json.loads(c['summary'])
            if c['public_summary']: c['public_summary']=json.loads(c['public_summary'])
        sources=[dict(s) for s in db.execute('SELECT * FROM github_sources ORDER BY approved DESC,updated_at DESC,repo')]
        for s in sources:
            s['files']=[{'path':r['path'],'facts':json.loads(r['facts'] or '{}')} for r in db.execute(
                '''SELECT k.path,f.facts FROM knowledge_snapshots k LEFT JOIN snapshot_facts f ON f.snapshot_id=k.id
                   WHERE repository=? AND commit_sha=? ORDER BY path''',(s['repo'],s['head']))]
        runs=[dict(r) for r in db.execute('SELECT * FROM github_runs ORDER BY id DESC LIMIT 30')]
        for run in runs: run['results']=json.loads(run['results'])
        schedule=dict(db.execute('SELECT due,expires FROM github_schedule').fetchone())
        return dict(cases=cases,sources=sources,runs=runs,schedule=schedule,
                    archive_queue=[dict(r) for r in db.execute('SELECT * FROM archive_queue')])


@app.get(PREFIX + '/admin/library/cases/{rid}/original')
def archived_original(rid:int, user=Depends(boss)):
    with connect() as db:
        row=db.execute('SELECT body_gz,sha256 FROM report_archive WHERE report_id=?',(rid,)).fetchone()
    if not row: raise HTTPException(404,'归档报告不存在')
    import gzip
    content=gzip.decompress(row['body_gz'])
    if hashlib.sha256(content).hexdigest()!=row['sha256']: raise HTTPException(409,'归档完整性校验失败')
    return {'content':content.decode('utf-8')}


@app.post(PREFIX + '/admin/library/cases/{rid}')
def library_case(rid:int, body:CaseReview, user=Depends(boss), key=Depends(request_key)):
    with connect() as db:
        def apply():
            try: library.review_case(db,rid,body.useful,body.public_summary)
            except ValueError as exc: raise HTTPException(422,str(exc)) from exc
            return {'ok':True}
        return idempotent(db,user,key,f'library:case:{rid}',body.model_dump(),apply)


@app.post(PREFIX + '/admin/library/sources')
def approve_source(body:SourceApproval,user=Depends(boss)):
    with connect() as db:
        if not db.execute('UPDATE github_sources SET approved=1 WHERE repo=?',(body.repo,)).rowcount:
            raise HTTPException(404,'未发现该仓库')
        return {'ok':True}


@app.get(PREFIX + '/admin/library/orders/{order_id}')
def stage_searches(order_id:int,user=Depends(boss)):
    with connect() as db:
        owned(db,order_id,user)
        records=[dict(r) for r in db.execute('SELECT * FROM library_searches WHERE order_id=? ORDER BY task_id,attempt',(order_id,))]
        for r in records:
            r['hits']=json.loads(r['hits'])
            r['citations']=json.loads(r['citations'])
        return records


# Register after API routes so the packaged dashboard and the API share an origin.
frontend_dist = Path(__file__).resolve().parents[2] / 'frontend' / 'dist'
if (frontend_dist / 'index.html').is_file():
    app.mount('/', StaticFiles(directory=frontend_dist, html=True), name='dashboard')
