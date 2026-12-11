import copy

import pytest

from app.b_engine import workflow as w
from app.b_engine.studio import InvalidInput


def test_requires_two_different_options():
    research = copy.deepcopy(w.EXAMPLES['research'])
    research['candidates'] = research['candidates'][:1]
    with pytest.raises(InvalidInput):
        w.validate_payload('research', research, [], {})
    research = copy.deepcopy(w.EXAMPLES['research'])
    upstream = {'research': {'payload': research}, 'intake': {'payload': {'hard_constraints': []}}}
    architecture = copy.deepcopy(w.EXAMPLES['architecture'])
    architecture['alternative']['candidate_id'] = architecture['recommendation']['candidate_id']
    with pytest.raises(InvalidInput):
        w.validate_payload('architecture', architecture, [], upstream)


def test_recommendation_cannot_fail_a_hard_constraint():
    research = copy.deepcopy(w.EXAMPLES['research'])
    upstream = {'research': {'payload': research}, 'intake': {'payload': {'hard_constraints': ['不外传']}}}
    architecture = copy.deepcopy(w.EXAMPLES['architecture'])
    architecture['constraint_checks'] = [{'candidate_id': 'C1', 'constraint': '不外传', 'result': 'fail'},
                                         {'candidate_id': 'C2', 'constraint': '不外传', 'result': 'unknown'}]
    with pytest.raises(InvalidInput):
        w.validate_payload('architecture', architecture, [], upstream)


def test_review_requires_renderable_checks():
    upstream = {'architecture': {'payload': {'constraint_checks': []}}}
    for checks in ([], [{'name': '完整性'}]):
        payload = copy.deepcopy(w.EXAMPLES['review'])
        payload.update(decision='ready_for_human_review', checks=checks)
        with pytest.raises(InvalidInput):
            w.validate_payload('review', payload, [], upstream)


def test_confirmed_customer_constraints_override_model():
    class Model:
        def generate(self, stage, context):
            p = copy.deepcopy(w.EXAMPLES['intake'])
            p.update(ready_for_research=True, questions=[], hard_constraints=[])
            return p, {}
    handoff = w.execute_stage('1', 'intake', {'confirmed_constraints': ['不得外传']}, [], [], Model())
    assert handoff['payload']['hard_constraints'] == ['不得外传']


def test_research_repairs_invented_source_ids():
    import json
    class FakeProvider:
        def __init__(self): self.calls = 0
        def generate(self, role, prompt):
            self.calls += 1
            result = copy.deepcopy(w.EXAMPLES['research'])
            result['candidates'][0]['evidence_refs'] = ['made-up'] if self.calls == 1 else []
            return {'text': json.dumps(result), 'usage': {'input_tokens': 10, 'output_tokens': 2, 'cost': None}}
    provider = FakeProvider()
    intake = w.envelope('1', 'intake', 'completed', 1, [], copy.deepcopy(w.EXAMPLES['intake']))
    result = w.execute_stage('1', 'research', {'consultation_mode':'free'}, [intake], [], w.StructuredModel(provider), revision=2)
    assert result['status'] == 'completed' and provider.calls == 2
    assert result['payload']['candidates'][0]['evidence_refs'] == []
    assert result['usage']['input_tokens'] == 20

def test_unconfirmed_project_conditions_do_not_block_review():
    class Model:
        def generate(self, stage, context):
            p = copy.deepcopy(w.EXAMPLES[stage])
            p['constraint_checks'] = [
                {'candidate_id': 'C1', 'constraint': '预计两周', 'result': 'unknown'},
                {'candidate_id': 'C2', 'constraint': '预计两周', 'result': 'unknown'}]
            return p, {}
    intake = w.envelope('1', 'intake', 'completed', 1, [], {'hard_constraints': []})
    research = w.envelope('1', 'research', 'completed', 2, [w.ref(intake)], w.EXAMPLES['research'])
    result = w.execute_stage('1', 'architecture', {'confirmed_constraints': []},
                             [intake, research], [], Model(), revision=3)
    assert result['status'] == 'completed'
    assert result['payload']['constraint_checks'] == []
    assert len(result['payload']['project_considerations']) == 2


@pytest.mark.parametrize('repair_succeeds', [True, False])
def test_architecture_rechecks_corrected_constraint_rows(repair_succeeds):
    import json

    class Provider:
        calls = 0

        def generate(self, role, prompt):
            self.calls += 1
            output = copy.deepcopy(prompt['template'])
            rows = output['constraint_checks']
            assert [(r['candidate_id'], r['constraint']) for r in rows] == [('C1', '仅限内网'), ('C2', '仅限内网')]
            if self.calls == 2:
                assert prompt['context']['validation_error'] == 'invalid constraint check'
            if self.calls == 1 or not repair_succeeds:
                rows[0]['result'] = '待核实'
            return {'text': json.dumps(output), 'usage': {'input_tokens': 10, 'output_tokens': 4}}

    intake = w.envelope('1', 'intake', 'completed', 1, [], {'hard_constraints': ['仅限内网']})
    research = w.envelope('1', 'research', 'completed', 2, [w.ref(intake)], w.EXAMPLES['research'])
    provider = Provider()
    result = w.execute_stage('1', 'architecture', {'confirmed_constraints': ['仅限内网']},
                             [intake, research], [], w.StructuredModel(provider), revision=3)
    assert provider.calls == 2
    if repair_succeeds:
        assert result['status'] == 'completed'
        assert result['usage']['input_tokens'] == 20
        assert result['payload']['constraint_checks'][0]['result'] == 'unknown'
    else:
        assert result['status'] == 'needs_human_help'
        assert result['issues'][0]['message'] == 'invalid constraint check'


@pytest.mark.parametrize('results, all_excluded', [(['fail', 'fail'], True), (['unknown', 'fail'], False)])
def test_paid_proposal_excludes_failed_options(results, all_excluded):
    upstream = {'research': {'payload': w.EXAMPLES['research']}, 'intake': {'payload': {'hard_constraints': ['内网']}}}
    proposal = copy.deepcopy(w.EXAMPLES['architecture'])
    proposal['constraint_checks'] = [
        {'candidate_id': cid, 'result': value, 'constraint': '内网'}
        for cid, value in zip(('C1', 'C2'), results)]
    w.validate_payload('architecture', proposal, [], upstream, paid=True)
    assert bool(proposal.get('no_recommendation')) == all_excluded
    upstream['architecture'] = {'payload': proposal}
    review = dict(w.EXAMPLES['review'], decision='ready_for_human_review')
    w.validate_payload('review', review, [], upstream, paid=True)


def test_reselection_after_repair_keeps_unknown_unverified():
    upstream = {'research': {'payload': w.EXAMPLES['research']}, 'intake': {'payload': {'hard_constraints': ['内网']}}}
    proposal = copy.deepcopy(w.EXAMPLES['architecture'])
    proposal['constraint_checks'] = [{'candidate_id': c, 'constraint': '内网', 'result': result}
                                    for c, result in [('C1', 'fail'), ('C2', 'unknown')]]
    result = w.validate_stage_output('architecture', proposal, {'consultation_mode': 'paid'}, [], upstream, after_repair=True)
    assert result['recommendation']['candidate_id'] == 'C2'
    assert result['constraint_checks'][1]['result'] == 'unknown'
