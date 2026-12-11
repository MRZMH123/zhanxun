"""A worker bridge. A owns authorization, leases, staleness and approval."""
import os
from datetime import datetime, timezone

from . import library
from .protocol import StageOutput
from .b_engine import studio, workflow


def _b_stage(stage):
    return 'intake' if stage == 'requirement' else stage


def _a_stage(stage):
    return 'requirement' if stage == 'intake' else stage


def _brief(context):
    order = context['order']
    # A stores the original serialized order form at revision 1. Rebuild that
    # input from business fields, omitting names, scenario flags and user IDs.
    return {
        'customer_message': order['goal'],
        'consultation_mode': order.get('consultation_mode', 'legacy'),
        'budget_cny': order['budget'],
        'team_skills': order['ability'],
        'deadline': order['timeline'],
        'customer_answers': [r['content'] for r in context['requirements'] if r['revision'] > 1],
        'human_feedback': order['review_comment'],
    }


def _research_sources(context, brief):
    """Run B's keyword index on only this order and A's approved source rows.

    The temporary index has no cross-order lifetime. Later nodes read the exact
    evidence set embedded by the research handoff, even after a collection.
    """
    db = studio.db_connect(':memory:')
    tenant = str(context['order']['user_id'])
    try:
        for row in context['evidence']:
            captured = datetime.fromtimestamp(row['captured_at'], timezone.utc).isoformat()
            studio.ingest_snapshot(db, {
                'repository': row['repository'], 'ref': row['ref'], 'commit': row['commit_sha'],
                'captured_at': captured, 'license': row['license'],
                'files': [{'path': row['path'], 'content': row['content'][:100000]}],
            })
        summary = '\n'.join([brief['customer_message'], f"预算：{brief['budget_cny']} 元",
                             f"团队技能：{brief['team_skills']}", f"期限：{brief['deadline']}",
                             *brief['customer_answers']])
        studio.add_private_note(db, tenant, '本单客户需求摘要', summary[:100000])
        query = ' '.join([brief['customer_message'], brief['team_skills'], *brief['customer_answers']])
        return studio.retrieve(db, tenant, query[:5000])
    finally:
        db.close()


class ScenarioDemo(workflow.DemoStructuredModel):
    """Offline role outputs. Scenario switches are exclusive to demo mode."""

    def __init__(self, order):
        self.scenario = order['scenario']
        self.intake_revision = order['revision']
        self.reworks = order['reworks']

    def generate(self, stage, context):
        payload, usage = super().generate(stage, context)
        brief = context['input']
        if stage == 'intake':
            ask = self.scenario in ('question', 'demo') and self.intake_revision == 1 and 'confirmed_constraints' not in brief
            payload.update(
                project_summary=brief['customer_message'],
                confirmed_requirements=[
                    {'field': name, 'value': brief[name], 'basis': 'customer_statement'}
                    for name in ('budget_cny', 'team_skills', 'deadline')
                ] + [{'field': 'supplement', 'value': answer, 'basis': 'customer_statement'}
                     for answer in brief['customer_answers']],
                questions=[{'id': 'Q1', 'question': '请补充必须实现的功能、验收标准，以及预算是否为硬约束。',
                            'blocking': True}] if ask else [],
                unknowns=['实际资源费用、部署条件与技术可行性待核实'],
                ready_for_research=not ask,
            )
        elif stage == 'research':
            descriptions = [
                ('单体服务与本地数据库', '先评估最小实现的开发与维护成本。', '部署及并发上限待验证。'),
                ('独立 API 与托管数据库', '评估团队所需的外部依赖和运维工作量。', '供应商成本与数据边界待核实。'),
            ]
            for item, (name, fit, risk) in zip(payload['candidates'], descriptions):
                item.update(name=name, potential_fit=[fit], risks=[risk],
                            evidence_refs=[], verification_needed=['用客户确认的场景测试。'])
            payload['open_questions'] = ['示例候选尚未经过资料支持或项目实测。']
        elif stage == 'architecture':
            payload['recommendation'].update(reason='作为最小实现先行评估，预算和工期待核实。')
            payload['alternative'].update(reason='对比服务拆分带来的部署和维护成本。')
            payload['implementation_steps'] = ['确认验收条件', '准备最小样例', '测量并比较两种候选']
            payload['validation_plan'].update(goal='检验候选能否满足客户的验收条件',
                inputs='客户授权的脱敏样本', steps=['固定样本和版本', '分别试运行并记录结果'])
            if brief['consultation_mode'] == 'paid':
                payload['recommendation'].update(
                    reason=f"你给的周期是{brief['deadline']}。先用一个程序跑通“{brief['customer_message']}”里最要紧的一步，能早点发现需求哪里说得不够清楚。"
                           "比如先让一名同事填一条样例，关掉程序再打开，看看刚才的记录还在不在。这样可以先查出保存问题，再花时间做界面。",
                    conditions=['先供小团队试用，能指定一人负责备份和恢复。'])
                payload['alternative'].update(
                    reason="如果几个人要从不同地点同时工作，可以评估把数据放在同一个托管库里。"
                           "比如两位同事同时改一条记录，分别保存后再打开，看看后一次修改有没有盖掉前一次。托管服务方便集中访问，冲突仍要由程序处理。",
                    conditions=[f"先把月费和备份费列出来，再与 {brief['budget_cny']} 元预算比较。"])
                payload['implementation_steps'] = ['挑一个最常用的操作，写下起点和期望结果。',
                    '用三条虚构记录做小样，先跑通单人操作，再请两个人同时试。', '记下出错的步骤和维护费用，再决定是否使用托管服务。']
                payload['validation_plan'].update(goal='检查记录能否保存、找回，多人修改时会不会丢失内容。',
                    inputs='三条虚构记录、两位测试者', steps=['保存记录后重启程序，按原编号找回并核对。',
                    '两人同时打开一条记录，各改一个字段再保存，检查改动或冲突提示。'],
                    acceptance='三条记录都能找回；同时修改时保留双方改动，或明确提示冲突。')
        elif stage == 'review':
            rework = self.scenario == 'over_limit' or (
                self.scenario in ('demo', 'rework_once') and self.reworks == 0)
            if rework:
                payload['revision_requests'] = [{'id': 'R1', 'target_stage': 'architecture',
                    'action': '明确两种方案的取舍、测试输入和未验证项。', 'blocking': True}]
            else:
                payload.update(decision='ready_for_human_review', revision_requests=[],
                    checks=[{'name': '演示工作单齐备', 'result': 'pass',
                             'finding': '四阶段演示可提交老板查看，实际可行性待核实。'}])
        return payload, usage


def _checked_handoffs(context):
    result = []
    for row in context['upstream']:
        handoff = row['result']['content'].get('handoff')
        if not handoff:
            raise studio.InvalidInput('旧工作单缺少 B 结构化结果，请从需求阶段重新运行')
        if handoff['stage'] != _b_stage(row['stage']) or handoff['revision'] != row['task_id']:
            raise studio.InvalidInput('upstream handoff identity mismatch')
        result.append(handoff)
    return result


def run(context):
    """Execute one fenced task; no scheduling or database writes happen here."""
    order, task = context['order'], context['task']
    stage = _b_stage(task['stage'])
    upstream = _checked_handoffs(context)
    mode = os.environ.get('MODEL_MODE', 'mimo')
    brief = _brief(context)
    if mode == 'demo' and order.get('consultation_mode') == 'free' and stage == 'intake':
        handoff = workflow.envelope(str(order['id']), 'intake', 'completed', task['id'], [], {
            'project_summary': order['goal'], 'confirmed_requirements': [], 'assumptions': [],
            'unknowns': [], 'hard_constraints': [], 'questions': [], 'ready_for_research': True}, next_action='research')
        handoff['mode'] = mode
        return StageOutput(order_id=order['id'], stage=task['stage'], revision=task['revision'],
                           input_refs=[], content={'handoff': handoff}, status='completed',
                           next_action='continue', next_stage='research', questions=[])
    if mode == 'mimo' and order.get('consultation_mode') != 'free' and stage == 'intake':
        constraints = context.get('confirmed_constraints')
        if constraints is None:
            question = '请确认硬约束；如果没有，请明确选择无硬约束。'
            handoff = workflow.envelope(str(order['id']), 'intake', 'needs_customer_input', task['id'], [],
                                        {'questions': [{'question': question, 'blocking': True}]},
                                        next_action='ask_customer')
            handoff['mode'] = mode
            return StageOutput(order_id=order['id'], stage=task['stage'], revision=task['revision'],
                               input_refs=[], content={'handoff': handoff}, status='awaiting_input',
                               next_action='ask', next_stage=None, questions=[question])
    if context.get('confirmed_constraints') is not None:
        brief['confirmed_constraints'] = context['confirmed_constraints']
    model = ScenarioDemo(order) if mode == 'demo' else workflow.StructuredModel(studio.model_from_env())
    previous = (context.get('previous_review') or {}).get('content', {}).get('handoff', {})
    brief['revision_feedback'] = previous.get('payload', {}).get('revision_requests', [])

    evidence = []
    if 'library_hits' in context:
        evidence = list(context['library_hits'])
        evidence.append({'id':'order-input','title':'本单需求','excerpt':brief['customer_message'][:1200],
                         'source':{'type':'customer_statement'}})
    elif stage == 'research':
        evidence = _research_sources(context, brief)
    elif stage in ('architecture', 'review'):
        evidence = next(h['payload']['sources'] for h in upstream if h['stage'] == 'research')
    result = workflow.execute_stage(str(order['id']), stage, brief, upstream, evidence, model,
                                    revision=task['id'])
    # The B-side revision is unique across reruns of the same requirements.
    # The A-side revision remains the requirements generation used by fencing.
    if 'library_hits' in context:
        used = library.references(result.get('payload',{}))
        hits = context['library_hits']
        result['cited_ids'] = [row['id'] for row in hits if row['id'] in used]
        result['cited_sources'] = [{k:row[k] for k in ('id','title','source')} for row in evidence if row['id'] in used]
        dependencies = {row['id'] for row in hits if row['id'].startswith('case-')}
        for parent in [*upstream,previous]:
            dependencies.update(parent.get('case_dependencies',[]))
        result['case_dependencies'] = sorted(dependencies)
    result['mode'] = mode
    if mode == 'mimo':
        result['model'] = os.getenv('MIMO_MODEL', studio.DEFAULT_MIMO_MODEL)
    if stage == 'review' and order.get('consultation_mode') == 'paid' and not result['issues']:
        architecture = next(h['payload'] for h in upstream if h['stage'] == 'architecture')
        checks = sorted([c['candidate_id'], c['constraint'], c['result']]
                        for c in architecture['constraint_checks'] if c['result'] != 'pass')
        # A repeated review of the same requirements and evidence cannot verify a site visit or a quote.
        if checks:
            basis = {'checks': checks, 'sources': sorted(str(row['id']) for row in evidence),
                     'human_feedback': brief['human_feedback']}
            result['review_basis'] = basis
            repeated = previous.get('status') == 'needs_revision' and previous.get('review_basis') == basis
            if (repeated or architecture.get('no_recommendation') or
                    result['payload'].get('decision') == 'insufficient_information' or order['reworks'] >= 3):
                result.update(status='completed', next_action='human_review')
    action, status, target = 'human', 'needs_human', None
    questions = []
    if result['status'] == 'completed':
        if stage == 'review':
            action, status = 'report', 'completed'
        else:
            action, status, target = 'continue', 'completed', _a_stage(result['next_action'])
    elif result['status'] == 'needs_customer_input':
        questions = [q['question'] for q in result['payload']['questions']]
        if questions:
            action, status = 'ask', 'awaiting_input'
    elif result['status'] == 'needs_revision':
        requests = result['payload']['revision_requests']
        earliest = min((r['target_stage'] for r in requests), key=studio.STAGES.index)
        action, status, target = 'rework', 'rework', _a_stage(earliest)
    return StageOutput(order_id=order['id'], stage=task['stage'], revision=task['revision'],
        input_refs=[r['id'] for r in context['upstream']], content={'handoff': result},
        status=status, next_action=action, next_stage=target, questions=questions)


def source_lines(handoffs):
    cited = {}
    for h in handoffs:
        if 'cited_sources' in h:
            for doc in h['cited_sources']: cited[doc['id']] = doc
        else:
            used = library.references(h['payload'])
            for doc in h['payload'].get('sources',[]):
                if str(doc['id']) in used: cited[doc['id']] = doc
    lines = []
    for key,doc in cited.items():
        src=doc['source']
        if src['type']=='repository_snapshot':
            lines.append(f"- [{key}] https://github.com/{src['repository']}/blob/{src['commit']}/{src['path']} · {src['ref']} · {src['license']}。仓库文件声明，具体适配性需验证。")
        elif src['type']=='case_summary':
            lines.append(f"- [{key}] {'已审核匿名经验' if src['shared'] else '本客户历史案例'} · 报告 v{src['version']}。历史建议不能证明本项目已实测。")
        else:
            lines.append(f"- [{key}] 本单客户陈述，未经独立验证。")
    if not any(d['source']['type'] in ('repository_snapshot','case_summary') for d in cited.values()):
        lines.append('本次没有引用可支持结论的仓库资料，方案仍需验证。')
    return lines


def render_free_report(context, out, version):
    research = out.content['handoff']['payload']
    mode = out.content['handoff'].get('mode')
    lines = [f"# 栈讯免费资讯 · 订单 {context['order']['id']} · v{version}", '',
             '> 通用参考，技术结论尚需核实。' + (' 演示模式，未调用模型。' if mode == 'demo' else ''),
             '', '## 通用方案比较']
    for candidate in research['candidates']:
        lines.extend(['### ' + candidate['name'],
                      '- 特点：' + '；'.join(map(str, candidate['potential_fit'])),
                      '- 局限：' + '；'.join(map(str, candidate['risks'])),
                      '- 通用验证：' + '；'.join(map(str, candidate['verification_needed']))])
    lines.extend(['', '## 资料来源'])
    lines.extend(source_lines([*_checked_handoffs(context),out.content['handoff']]))
    lines.extend(['', '以上为通用示例，尚未针对该项目进行实测。'])
    return '\n'.join(lines) + '\n'


def render_report(context, out, version):
    """Render the immutable draft that A hashes, approves and later serves."""
    upstream = {h['stage']: h for h in _checked_handoffs(context)}
    review = out.content['handoff']
    research = upstream['research']['payload']
    architecture = upstream['architecture']['payload']
    order = context['order']
    modes = {h['mode'] for h in (*upstream.values(), review)}
    mode_note = ('演示工作单包含离线规则样例，技术建议尚未实测。' if 'demo' in modes else
                 'MiMo 根据订单资料生成，技术结论与引用需人工复核。')
    if order.get('consultation_mode') == 'free':
        lines = [f"# 栈讯免费资讯 · 订单 {order['id']} · v{version}", '',
                 f'> {mode_note} 本报告为通用参考，不代表项目定制结论。', '',
                 '## 通用方案比较']
        for candidate in research['candidates']:
            lines += ['### ' + candidate['name'],
                      '- 特点：' + '；'.join(map(str, candidate['potential_fit'])),
                      '- 局限：' + '；'.join(map(str, candidate['risks'])),
                      '- 可参考的通用验证：' + '；'.join(map(str, candidate['verification_needed']))]
        lines += ['', '## 资料来源']
        public = [s for s in research['sources'] if s.get('source', {}).get('type') == 'repository_snapshot']
        for source in public:
            origin = source['source']
            lines.append(f"- [{source['id']}] {origin['repository']}@{origin['commit']} / {origin['path']} · {origin['license']}（文件声明）")
        if not public: lines.append('未检索到匹配的公开资料，相关信息待核实。')
        lines += ['', '以上为通用示例，尚未针对该项目进行实测。']
        return '\n'.join(lines) + '\n'
    lines = [f"# 栈讯技术咨询报告 · 订单 {order['id']} · v{version}",
             f"> {mode_note}" + (' ¥3 模拟付费模式，没有实际收款。' if order.get('consultation_mode') == 'paid' else ''),
             '## 你想做什么', upstream['intake']['payload']['project_summary'],
             f"可用预算 {order['budget']:g} 元，预计用时{order['timeline']}，团队熟悉{order['ability']}。"]
    if context['requirements'][1:]:
        lines += ['客户补充'] + ['- ' + r['content'] for r in context['requirements'][1:]]
    lines += ['## 怎么选']
    candidates = {c['candidate_id']: c for c in research['candidates']}
    excluded = {c['candidate_id'] for c in architecture['constraint_checks'] if c['result'] == 'fail'}
    if architecture.get('no_recommendation'):
        lines.append('当前无法推荐：所有候选方案均有明确违反的硬约束。')
    for key, label in [('recommendation', '建议先评估'), ('alternative', '备选')]:
        selection = architecture[key]
        candidate = candidates[selection['candidate_id']]
        if candidate['candidate_id'] in excluded:
            lines.append(f"### 已排除 · {candidate['name']}")
            lines.extend('- ' + c['constraint'] + '：' + str(c.get('reason', '未满足要求'))
                         for c in architecture['constraint_checks']
                         if c['candidate_id'] == candidate['candidate_id'] and c['result'] == 'fail')
            continue
        lines += [f"### {label} · {candidate['name']}", str(selection.get('reason', '理由待核实'))]
        for field, title in [('potential_fit', '适用条件'), ('risks', '风险'),
                             ('verification_needed', '待验证'), ('evidence_refs', '引用编号')]:
            if candidate[field]:
                lines.append(f"- {title}：" + '；'.join(map(str, candidate[field])))
        if selection.get('conditions'):
            lines.append('- 成立条件：' + '；'.join(map(str, selection['conditions'])))
    lines += ['## 硬约束与核实条件']
    labels = {'pass': '有依据支持', 'fail': '未通过', 'unknown': '待核实'}
    if any(c['result'] == 'unknown' for c in architecture['constraint_checks']):
        lines.append('试用建议以以下条件为前提。核实前不承诺达标；若不满足，请排除该候选并核对备选方案。')
    for check in architecture['constraint_checks']:
        lines.append(f"- {check['candidate_id']} / {check['constraint']}：{labels[check['result']]}。"
                     + str(check.get('reason', '')))
    if not architecture['constraint_checks']:
        lines.append('客户确认没有硬约束。' if context.get('confirmed_constraints') == [] else '工作单未列出已核实的硬约束。')
    for item in architecture.get('project_considerations', []):
        lines.append(f"- 项目条件：{item.get('constraint', '待核实')}（{item.get('candidate_id', '候选方案')}）。"
                     + str(item.get('reason') or item.get('note') or '需在试用时核实。'))
    if not architecture.get('no_recommendation'):
        lines += ['## 先做哪几步'] + [f"{n}. {step}" for n, step in enumerate(architecture['implementation_steps'], 1)]
    plan = architecture['validation_plan']
    lines += ['## 验证计划', str(plan.get('goal', '待确定')),
              '输入：' + str(plan.get('inputs', '待确认')),
              *['- ' + str(s) for s in plan.get('steps', [])],
              '验收标准：' + str(plan.get('acceptance', '待客户确认')), '执行状态：未执行。',
              '成本：' + str(architecture['cost'].get('reason', '待核实'))]
    lines += ['## 资料来源']
    lines.extend(source_lines([*upstream.values(),review]))
    lines += ['## 审核记录']
    for check in review['payload']['checks']:
        lines.append(f"- {check['name']}：{check['finding']}")
    if review['payload'].get('decision') == 'revise':
        lines.extend('- 待处理：' + request['action'] for request in review['payload']['revision_requests'])
    lines += ['- ' + str(risk) for risk in review['payload']['residual_risks']]
    return '\n'.join(line.rstrip() for block in lines for line in block.splitlines() if line.strip()) + '\n'
