from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

Stage = Literal['requirement', 'research', 'architecture', 'review']


class StageOutput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    schema_version: Literal['1.0'] = '1.0'
    order_id: int
    stage: Stage
    revision: int
    input_refs: list[int]
    status: Literal['completed', 'awaiting_input', 'rework', 'needs_human']
    next_stage: Stage | None
    next_action: Literal['continue', 'ask', 'rework', 'report', 'human']
    content: dict
    questions: list[str] = Field(default_factory=list)

    @model_validator(mode='after')
    def validate_transition(self):
        # Validate the requested transition before a worker applies it to the queue.
        following = {'requirement': 'research', 'research': 'architecture', 'architecture': 'review'}
        statuses = {'continue': 'completed', 'ask': 'awaiting_input', 'rework': 'rework',
                    'report': 'completed', 'human': 'needs_human'}
        if self.status != statuses[self.next_action]:
            raise ValueError('action/status mismatch')
        if self.next_action == 'continue':
            if self.stage not in following or self.next_stage != following[self.stage]:
                raise ValueError('invalid forward transition')
        elif self.next_action == 'rework':
            if self.stage != 'review' or self.next_stage not in following:
                raise ValueError('invalid rework target')
        elif self.next_stage is not None:
            raise ValueError('paused or terminal result cannot enqueue a next stage')
        if self.next_action == 'ask' and (self.stage != 'requirement' or not any(q.strip() for q in self.questions)):
            raise ValueError('intake questions required')
        if self.next_action == 'report' and self.stage != 'review':
            raise ValueError('report must come from review')
        return self


def mock_run(context):
    """Legacy A contract fixture for regression tests; production worker uses B."""
    order, task = context['order'], context['task']
    stage, scenario = task['stage'], order['scenario']
    result = dict(order_id=order['id'], stage=stage, revision=task['revision'],
                  input_refs=[r['id'] for r in context['upstream']], status='completed',
                  next_action='continue', next_stage=None, content={})
    if stage == 'requirement':
        if order['revision'] == 1 and scenario in ('question', 'demo'):
            result.update(status='awaiting_input', next_action='ask',
                          questions=['请补充必须实现的功能、验收标准和预算是否为硬约束。'])
        else:
            result.update(next_stage='research', content={'summary': context['requirements']})
    elif stage == 'research':
        result.update(next_stage='architecture', content={
            'evidence': context['evidence'], 'note': 'Mock：仅使用 A 提供的公开快照；未联网检索或验证技术结论。'})
    elif stage == 'architecture':
        result.update(next_stage='review', content={
            'recommended': '方案 A：单体服务 + SQLite，适合本地演示。',
            'alternative': '方案 B：API + PostgreSQL + 队列，扩展成本待评估。',
            'constraints': '预算、工期和容量均待实际验证。', 'validation': '按 README 完整运行并测试。'})
    else:
        if scenario == 'over_limit' or (scenario in ('rework_once', 'demo') and order['reworks'] == 0):
            result.update(status='rework', next_action='rework', next_stage='architecture',
                          content={'reason': 'Mock 审核：补充方案对比和验证计划。'})
        else:
            result.update(next_action='report', content={
                'summary': 'Mock 质检通过，等待老板人工审核。', 'boss_comment': order['review_comment']})
    return StageOutput.model_validate(result)
