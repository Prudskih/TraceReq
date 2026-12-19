"""Exercise prompt variants against the same source, schema and reviewer budget."""

import json
from dataclasses import replace
from pathlib import Path
from runpy import run_path

import pytest

from tracereq.domain.git import CodeFragment
from tracereq.infrastructure.opencode_prompt import (
    _DATA,
    _SCHEMA,
    OpenCodeRequestBudget,
    PromptOptions,
    prompt,
    prompt_options,
    request_body,
)

bench = run_path(str(Path(__file__).parents[1] / 'tools' / 'benchmark_analysis.py'))
PAIR = next(bench['materials']('retrieval'))[1]
CHANGE = bench['change_material']()
CODE = CodeFragment(1, 1, 'report.py', 'return serialize("x  y")')


def decode(text):
    rules, rest = text.split(_SCHEMA)
    schema, data = rest.split(_DATA)
    return rules, json.loads(schema), json.loads(data)


@pytest.mark.parametrize('source', [PAIR, CHANGE])
@pytest.mark.parametrize('candidate', [None, {'code_risks': [], 'summary': 'Ё  "title"\n'}])
def test_prompt_optimizations_are_independent_and_reversible(source, candidate):
    default = prompt(source, candidate)
    with prompt_options(PromptOptions()):
        original = prompt(source, candidate)
    rules, schema, data = decode(original)
    with prompt_options(PromptOptions(compact=True)):
        compact = prompt(source, candidate)
        assert len(compact.encode()) < len(original.encode())
        assert decode(compact) == (rules, schema, data)
    with prompt_options(PromptOptions(strip_titles=True)):
        instructions, smaller, material = decode(prompt(source, candidate))
        assert instructions == rules and material == data
        assert 'title' not in smaller
        assert smaller['required'] == schema['required']
        assert smaller['additionalProperties'] is False
        assert smaller['$defs']['CodeRiskKind']['enum'] == schema['$defs']['CodeRiskKind']['enum']
    with prompt_options(PromptOptions(conditional_git=True)):
        omitted = prompt(source, candidate)
        instructions, smaller, material = decode(omitted)
        assert 'source.code' not in instructions
        assert 'Риски по коду' not in instructions
        assert 'code' not in material['source']
        assert 'code_risks' not in omitted and 'CodeRisk' not in omitted
        assert smaller['required'] == schema['required']
        assert 'title' in smaller
        assert candidate is None or candidate['code_risks'] == []
    assert prompt(source, candidate) == default


@pytest.mark.parametrize('source', [PAIR, CHANGE])
def test_git_rules_and_fragment_content_survive_combined_optimization(source):
    request = replace(source, code=(CODE,))
    candidate = {'code_risks': [{'fragment_ids': [1]}]}
    with prompt_options(PromptOptions()):
        original = prompt(request, candidate)
    with prompt_options(PromptOptions(conditional_git=True)):
        assert prompt(request, candidate) == original
    with prompt_options(bench['VARIANTS']['combined']):
        rules, schema, material = decode(prompt(request, candidate))
        assert rules == decode(original)[0]
        assert 'CodeRiskPayload' in schema['$defs']
        assert 'code_risks' in schema['properties']
        assert material['source']['code'][0]['text'] == CODE.text
        assert material['preliminary_report'] == candidate


@pytest.mark.parametrize('source', [PAIR, CHANGE])
@pytest.mark.parametrize('options', bench['VARIANTS'].values())
def test_budget_uses_the_same_variant_as_both_passes(source, options):
    with prompt_options(options):
        body = request_body('openai', 'model', prompt(source, {}))
        budget = OpenCodeRequestBudget('openai', 'model', len(body) - 2 + 1000, 1000)
        assert budget.fits(source)
        assert not replace(budget, max_input_bytes=budget.max_input_bytes - 1).fits(source)


def test_compare_pairs_counts_retries_separately_and_checks_matching_inputs():
    def row(variant, count):
        stage = dict(method='gateway', input_tokens=count, output_tokens=1, request_bytes=30)
        return dict(
            kind='requirement',
            model='same',
            variant=variant,
            phase='retrieval',
            id=5,
            context=[5, 7],
            expected='contradiction',
            findings=[],
            total_ms=500,
            usage=dict(analyzer=stage, reviewer=stage),
        )

    original = row('original', 9)
    smaller = row('compact', 7)
    failed = dict(variant='compact', error='AnalysisUnavailable')
    compare = bench['compare_series']
    result = compare([original, failed, smaller])
    assert result['failed_attempts']['compact'] == {'AnalysisUnavailable': 1}
    summary = result['series']['retrieval']['compact']
    assert summary['saved_pct'] == 20 and summary['median_tokens'] == 16
    assert summary['missed'] == [5] and summary['recall_at_2'] == 1
    with pytest.raises(ValueError, match='Duplicate'):
        compare([original, smaller, smaller])
    with pytest.raises(ValueError, match='Different input'):
        compare([original, dict(smaller, context=[5])])
    with pytest.raises(ValueError, match='Incomplete'):
        compare([original, dict(smaller, id=6)])
    with pytest.raises(ValueError, match='one model'):
        compare([original, dict(smaller, model='other')])
