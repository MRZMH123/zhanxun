"""B's pure decision layer; A owns durable storage, leases, auth and approvals.

One instance is an order-scoped Context Hub snapshot. All state changes are
returned to A for atomic persistence under A's current lease generation.
"""
import copy
import hashlib
import json
from datetime import datetime, timezone

from .studio import InvalidInput, STAGES, required
from .workflow import execute_stage

MAX_REVIEW_REVISIONS = 3


def _now():
    return datetime.now(timezone.utc).isoformat()


def _digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(data).hexdigest()


def new_context(order_id):
    required(order_id, 'order_id', 128)
    return {'context_version': '1.0', 'order_id': order_id, 'state': 'ready', 'next_stage': 'intake',
            'review_revisions': 0, 'handoffs': {}, 'history': [], 'events': [], 'review_gate': None}


def _event(ctx, action, stage=None, revision=None, detail=None):
    # Deliberately excludes prompts, customer text, credentials and raw model output.
    ctx['events'].append({'time': _now(), 'action': action, 'stage': stage, 'revision': revision, 'detail': detail})


def advance(context, stage_input, evidence, model):
    """Execute one node. Does not modify input; caller atomically persists return value.

    evidence must be tenant-authorized by A before calling. Resume an intake or
    recoverable failed stage by calling again with its updated input. Never call
    while gate/human-help state is pending; A applies its own retry policy.
    """
    ctx = copy.deepcopy(context)
    if ctx.get('state') not in ('ready', 'needs_customer_input'):
        raise InvalidInput('context cannot advance in state ' + str(ctx.get('state')))
    stage = ctx.get('next_stage')
    if stage not in STAGES: raise InvalidInput('invalid next stage')
    if not isinstance(stage_input, dict) or not isinstance(evidence, list): raise InvalidInput('invalid input')
    current = ctx['handoffs'].get(stage)
    prior_revisions = [h['revision'] for h in ctx['history'] if h.get('stage') == stage]
    if current: prior_revisions.append(current['revision'])
    revision = max(prior_revisions, default=0) + 1
    upstream = [ctx['handoffs'][s] for s in STAGES[:STAGES.index(stage)]]
    stage_input = copy.deepcopy(stage_input)
    reviews = [h for h in ctx['history'] if h.get('stage') == 'review' and h.get('status') == 'needs_revision']
    if reviews:
        stage_input['revision_feedback'] = reviews[-1]['payload'].get('revision_requests', [])
    outcome = execute_stage(ctx['order_id'], stage, stage_input, upstream, evidence, model, revision)
    if current: ctx['history'].append(current)
    ctx['handoffs'][stage] = outcome
    _event(ctx, 'stage_result', stage, revision, outcome['status'])
    status = outcome['status']
    if status == 'needs_customer_input':
        ctx['state'] = status
        return ctx
    if status in ('failed', 'needs_human_help'):
        ctx['state'] = 'needs_human_help'
        return ctx
    if stage == 'review' and status == 'needs_revision':
        if ctx['review_revisions'] >= MAX_REVIEW_REVISIONS:
            ctx['state'] = 'needs_human_help'
            _event(ctx, 'review_limit_reached', stage, revision, str(MAX_REVIEW_REVISIONS))
            return ctx
        target = outcome['payload']['revision_requests'][0]['target_stage']
        # Multiple targets are handled by restarting at the earliest one.
        targets = [r['target_stage'] for r in outcome['payload']['revision_requests']]
        target = min(targets, key=STAGES.index)
        ctx['review_revisions'] += 1
        for name in STAGES[STAGES.index(target):]:
            if name in ctx['handoffs']:
                old = ctx['handoffs'].pop(name)
                ctx['history'].append(old)
                _event(ctx, 'marked_stale', name, old['revision'], 'review_revision')
        ctx['state'], ctx['next_stage'] = 'ready', target
        return ctx
    if status != 'completed':
        ctx['state'] = 'needs_human_help'
        return ctx
    if stage != 'review':
        ctx['state'], ctx['next_stage'] = 'ready', STAGES[STAGES.index(stage) + 1]
    else:
        # This is an immutable review candidate, not an approval or a delivery.
        bundle = {'order_id': ctx['order_id'], 'handoffs': ctx['handoffs']}
        ctx['review_gate'] = {'status': 'awaiting_human_review', 'candidate_sha256': _digest(bundle),
                              'review_revision': revision,
                              'input_refs': [{'stage': s, 'revision': ctx['handoffs'][s]['revision']} for s in STAGES]}
        ctx['state'], ctx['next_stage'] = 'awaiting_human_review', None
        _event(ctx, 'human_gate_requested', stage, revision, ctx['review_gate']['candidate_sha256'])
    return ctx


def retry_after_human(context):
    """Resume the same node only after A authenticates and records human action."""
    ctx = copy.deepcopy(context)
    if ctx.get('state') != 'needs_human_help': raise InvalidInput('context does not need human help')
    # Re-entering after exhausting review revisions must be an explicit A policy,
    # not a way to silently reset the cap.
    if ctx.get('review_revisions', 0) >= MAX_REVIEW_REVISIONS:
        raise InvalidInput('review limit reached; create an explicit new human-directed run')
    ctx['state'] = 'ready'
    _event(ctx, 'human_resume_requested', ctx['next_stage'])
    return ctx
