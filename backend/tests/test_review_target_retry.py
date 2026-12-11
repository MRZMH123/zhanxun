import json
import copy

from app.b_engine import workflow


def test_invalid_json_gets_one_repair_call():
    class FakeModel:
        def __init__(self): self.calls = 0
        def generate(self, role, prompt):
            self.calls += 1
            text = 'not json' if self.calls == 1 else json.dumps(workflow.EXAMPLES['research'])
            return {'text': text, 'usage': {'input_tokens': 2, 'output_tokens': 3, 'cost': None}}
    fake = FakeModel()
    result, usage = workflow.StructuredModel(fake).generate('research', {})
    assert len(result['candidates']) == 2
    assert fake.calls == 2 and usage['input_tokens'] == 4


def test_invalid_review_target_gets_one_corrective_call():
    class FakeModel:
        def __init__(self):
            self.calls = []
        def generate(self, role, prompt):
            self.calls.append(prompt)
            payload = copy.deepcopy(workflow.EXAMPLES['review'])
            payload['revision_requests'][0]['target_stage'] = '需求顾问' if len(self.calls) == 1 else 'intake'
            return {'text': json.dumps(payload, ensure_ascii=False), 'usage': {'input_tokens': 5, 'output_tokens': 6, 'cost': None}}
    fake = FakeModel()
    output, usage = workflow.StructuredModel(fake).generate('review', {})
    assert len(fake.calls) == 2
    assert output['revision_requests'][0]['target_stage'] == 'intake'
    assert usage['input_tokens'] == 10
    assert usage['output_tokens'] == 12


def test_unresolved_target_is_not_guessed():
    class FakeModel:
        def generate(self, role, prompt):
            payload = copy.deepcopy(workflow.EXAMPLES['review'])
            payload['revision_requests'][0]['target_stage'] = '其他部门'
            return {'text': json.dumps(payload, ensure_ascii=False), 'usage': {'input_tokens': 1, 'output_tokens': 1, 'cost': None}}
    output, _ = workflow.StructuredModel(FakeModel()).generate('review', {})
    import pytest
    with pytest.raises(workflow.InvalidInput):
        workflow.validate_payload('review', output, [], {})
