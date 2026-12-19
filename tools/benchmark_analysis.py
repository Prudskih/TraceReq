"""Сравнение отбора и проверенных ответов на синтетических парах."""

import argparse
import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from statistics import median
from unittest.mock import patch

from tracereq.application.analysis_context import AnalysisContextPolicy, AnalysisContextSelector
from tracereq.application.analysis_pipeline import (
    ReviewedChangeAnalyzer,
    ReviewedRequirementAnalyzer,
)
from tracereq.application.analysis_timing import AnalysisTiming, analysis_stage
from tracereq.domain.analysis import (
    AnalysisContextScope,
    AnalysisInput,
    AnalysisResultRejected,
    AnalysisSource,
    AnalysisUnavailable,
    RequirementFacts,
)
from tracereq.domain.change_analysis import (
    ChangeAnalysisInput,
    ChangeJiraContext,
    ChangeJiraIssue,
    ChangeRevision,
)
from tracereq.domain.git import CodeFragment
from tracereq.infrastructure import opencode_prompt
from tracereq.infrastructure.opencode_analysis import (
    OpenCodeAnalysisConfig,
    OpenCodeRequirementAnalyzer,
)
from tracereq.infrastructure.opencode_changes import OpenCodeChangeAnalyzer
from tracereq.infrastructure.opencode_prompt import PromptOptions, prompt_options
from tracereq.settings import Settings

DATA = json.loads(Path(__file__).with_name('analysis_pairs.json').read_text(encoding='utf8'))
PHASES = ('baseline', 'retrieval', 'instructions')


PAIR_RULES = """
Сопоставь target по очереди с каждой редакцией context. Совпадение слов,
идентификатор и связь сами по себе не доказывают дублирование или конфликт.
Сопоставь действие, объект, роль, условия, единицы, границы и исключения.
duplicate означает одно и то же обязательство. В explanation укажи общее правило.
Например, «оператор ждёт не более минуты» и «ожидание оператора до 60 секунд».
contradiction требует одновременной применимости двух несовместимых правил.
Опиши общий случай и почему выполнить оба правила невозможно. Например,
одна роль при одном событии обязана одновременно показать и скрыть одно поле.
Разные лимиты для гостя и администратора совместимы. Более строгое ограничение
может удовлетворять обоим правилам. Не помечай совместимые варианты как конфликт.
При неопределённости укажи insufficient_data для consistency и объясни пробел.
Для каждой связи укажи ID другой редакции и цитаты только из этой пары.
Цитируй дословно фрагменты, подтверждающие условия и вывод, без сокращений.
Не переноси в ответ примеры из инструкций.
"""
PAIR_REVIEW = """
Независимо проверь каждую пару, включая пропущенные в preliminary_report.
Проверь роль, область действия и каждую цитату. Попробуй выполнить оба правила
в одном случае. Если это возможно, убери contradiction. Для duplicate проверь
эквивалентность в обе стороны. Отбрось выводы, не подтверждённые обеими цитатами.
"""


def instructions(phase):
    """Only the experiment opts in to stricter rules. Production prompts remain unchanged."""
    if phase != 'instructions':
        return nullcontext()
    return patch.multiple(
        opencode_prompt,
        ANALYSIS_INSTRUCTIONS=opencode_prompt.ANALYSIS_INSTRUCTIONS + PAIR_RULES,
        _REVIEW=opencode_prompt._REVIEW + PAIR_REVIEW,
    )


def materials(phase, only=None):
    candidates = [AnalysisSource(1, p['id'], p['id'], *p['candidate']) for p in DATA['pairs']]
    selector = AnalysisContextSelector(
        AnalysisContextPolicy(
            DATA['k'], DATA['max_source_bytes'], tuple(tuple(g) for g in DATA['glossary'])
        )
    )
    for pair in DATA['pairs']:
        if only and pair['id'] not in only:
            continue
        key = 100 + pair['id']
        target = AnalysisSource(1, key, key, *pair['target'])
        if phase == 'baseline':
            previous = DATA['baseline']
            ids = previous['rankings'][pair['id'] - 1]
            selected = tuple(candidates[i - 1] for i in ids)
            scope = AnalysisContextScope(
                len(candidates),
                previous['matches'][pair['id'] - 1],
                len(ids),
                DATA['k'],
                DATA['max_source_bytes'],
                'links_and_lexical_overlap',
            )
        else:
            selected, scope = selector.select(target, candidates)
        yield (
            pair,
            AnalysisInput(target, selected, RequirementFacts(True, True, False, False), scope),
        )


def measure(phase):
    rankings = []
    relevant = hits = 0
    for pair, request in materials(phase):
        ids = [s.requirement_id for s in request.context]
        rankings.append(ids)
        if pair['expected'] != 'compatible':
            relevant += 1
            hits += pair['id'] in ids
    return dict(rankings=rankings, relevant=relevant, hits=hits, recall_at_2=hits / relevant)


VARIANTS = {
    'original': PromptOptions(),
    'compact': PromptOptions(compact=True),
    'titles': PromptOptions(strip_titles=True),
    'git': PromptOptions(conditional_git=True),
    'combined': PromptOptions(compact=True, strip_titles=True, conditional_git=True),
}


def change_material(scenario='changes'):
    before = ChangeRevision(
        AnalysisSource(1, 10, 100, 'Отчёт', 'Экспорт CSV.'),
        'Функциональное',
        'Высокий',
        'В работе',
        (1,),
    )
    if scenario != 'changes':
        shared = ' '.join(
            f'Для подразделения {i} выгрузка включает номер заказа, сумму и дату оплаты.'
            for i in range(1, 61)
        )
        before = replace(
            before, source=replace(before.source, description=shared + ' Экспорт CSV.')
        )
    after = replace(
        before,
        source=replace(
            before.source,
            revision_id=101,
            description=before.source.description.replace('CSV.', 'JSON.'),
        ),
    )
    related = AnalysisSource(1, 20, 200, 'Загрузка', 'Читать CSV.')
    context, scope = AnalysisContextSelector(AnalysisContextPolicy()).select(
        after.source, (related,), reference=before.source
    )
    jira = ChangeJiraContext(True, (ChangeJiraIssue('SCRUM-1', 'Экспорт CSV', 'To Do'),))
    code = ()
    if scenario == 'long-code':
        code = (CodeFragment(1, 1, 'export.py', 'def export(rows):\n    return write_csv(rows)'),)
    return ChangeAnalysisInput(before, after, context, scope, jira, code)


def live(config, phase, stream, only=None, variant='original'):
    def run(key):
        timing = AnalysisTiming()
        record = dict(
            variant=variant,
            id=key,
            phase=phase,
            model=config.model,
            kind='changes' if not key else 'requirement',
        )
        with timing.collect(), analysis_stage('context'):
            if key:
                pair, request = next(materials(phase, [key]))
                record.update(
                    expected=pair['expected'], context=[s.requirement_id for s in request.context]
                )
            else:
                request = change_material(phase)
        if key:
            gateway = OpenCodeRequirementAnalyzer(config)
            analyzer = ReviewedRequirementAnalyzer(gateway, gateway)
        else:
            gateway = OpenCodeChangeAnalyzer(config)
            analyzer = ReviewedChangeAnalyzer(gateway, gateway)
        try:
            with timing.collect(), prompt_options(VARIANTS[variant]):
                report = analyzer.analyze(request)
            if key:
                record['findings'] = [
                    dict(requirement_id=f.requirement_id, kind=f.kind, quote_count=len(f.quotes))
                    for f in report.relations
                ]
            else:
                record['changes'] = len(report.changes)
                record['code_risks'] = [risk.kind for risk in report.code_risks]
                record['jira_impacts'] = len(report.jira_impacts)
                record['requirement_impacts'] = len(report.requirement_impacts)
        except (AnalysisResultRejected, AnalysisUnavailable) as exc:
            record['error'] = type(exc).__name__
        record.update(timing.snapshot())
        record['seconds'] = round(record['total_ms'] / 1000, 2)
        return record

    cases = (
        [0]
        if phase not in PHASES
        else [p['id'] for p in DATA['pairs'] if not only or p['id'] in only]
    )
    with instructions(phase), ThreadPoolExecutor(max_workers=2) as pool:
        for record in pool.map(run, cases):
            print(json.dumps(record, ensure_ascii=False), file=stream, flush=True)
            print(
                phase,
                record['id'],
                record.get('error', 'ok'),
                record['seconds'],
                file=sys.stderr,
                flush=True,
            )


def summarize(records):
    """Compare only the labelled pair. Keep other predictions visible for manual review."""
    positives = ('duplicate', 'contradiction')
    hits = {kind: [] for kind in positives}
    missed, false, extras, errors, times = [], [], [], [], []
    quotes = 0
    usage = {}
    for record in records:
        passes = record.get('usage', {})
        if 'error' not in record and 'analyzer' in passes and 'reviewer' in passes:
            methods = {item['method'] for item in passes.values()}
            method = next(iter(methods)) if len(methods) == 1 else 'mixed'
            group = usage.setdefault(record['kind'], {}).setdefault(method, [])
            group.append(sum(p['input_tokens'] + p['output_tokens'] for p in passes.values()))
        if record.get('kind') == 'changes':
            continue
        key = record['id']
        expected = record['expected']
        if 'error' in record:
            errors.append(key)
            continue
        times.append(record['seconds'] if 'seconds' in record else record['total_ms'] / 1000)
        labels = set()
        for finding in record['findings']:
            quotes += finding['quote_count'] if 'quote_count' in finding else len(finding['quotes'])
            if finding['requirement_id'] != key:
                extras.append([key, finding['requirement_id'], finding['kind']])
            elif finding['kind'] in positives:
                labels.add(finding['kind'])
        if expected in labels:
            hits[expected].append(key)
        elif expected in positives:
            missed.append(key)
        if labels - {expected}:
            false.append(key)
    return dict(
        reports=len(times),
        hits=hits,
        missed=missed,
        false_positives=false,
        other_pairs=extras,
        errors=errors,
        validated_relation_quotes=quotes,
        median_seconds=round(median(times), 2) if times else None,
        tokens_per_report={
            kind: {
                method: dict(count=len(values), total=sum(values), median=median(values))
                for method, values in groups.items()
            }
            for kind, groups in usage.items()
        },
    )


def compare_series(records):
    """Compare successful paired reports only, retaining every failed attempt separately."""
    groups = {}
    errors = {}
    models, methods = set(), set()
    for row in records:
        variant = row.get('variant', 'original')
        if 'error' in row:
            errors.setdefault(variant, Counter())[row['error']] += 1
            continue
        phase = row.get('phase', 'changes' if row['kind'] == 'changes' else 'retrieval')
        group = groups.setdefault(phase, {}).setdefault(variant, {})
        if row['id'] in group:
            raise ValueError(f'Duplicate successful report: {phase}/{variant}/{row["id"]}')
        group[row['id']] = row
        models.add(row['model'])
        for stage in ('analyzer', 'reviewer'):
            methods.add(row['usage'][stage]['method'])
    if len(models) != 1 or len(methods) != 1:
        raise ValueError('Use one model and one token counting method per comparison')

    def cost(row):
        return sum(p['input_tokens'] + p['output_tokens'] for p in row['usage'].values())

    result = {}
    for phase, variants in groups.items():
        original = variants['original']
        totals = result[phase] = {}
        for variant, cases in variants.items():
            if cases.keys() != original.keys():
                raise ValueError(f'Incomplete series: {phase}/{variant}')
            for key, case in cases.items():
                if any(case.get(k) != original[key].get(k) for k in ('expected', 'context')):
                    raise ValueError(f'Different input: {phase}/{variant}/{key}')
            rows = list(cases.values())
            total = sum(map(cost, rows))
            summary = totals[variant] = {
                'reports': len(rows),
                'tokens': total,
                'median_tokens': median(map(cost, rows)),
                'saved_pct': round(100 * (1 - total / sum(map(cost, original.values()))), 2),
                'cheaper_reports': sum(cost(row) < cost(original[k]) for k, row in cases.items()),
                'median_seconds': round(median(r['total_ms'] for r in rows) / 1000, 2),
                'passes': {
                    stage: {
                        metric: sum(r['usage'][stage][metric] for r in rows)
                        for metric in ('input_tokens', 'output_tokens', 'request_bytes')
                    }
                    for stage in ('analyzer', 'reviewer')
                },
            }
            if phase == 'retrieval':
                relevant = [r for r in rows if r['expected'] != 'compatible']
                summary['recall_at_2'] = (
                    sum(r['id'] in r['context'][:2] for r in relevant) / len(relevant)
                    if relevant
                    else None
                )
                quality = summarize(rows)
                for key in (
                    'hits',
                    'missed',
                    'false_positives',
                    'other_pairs',
                    'validated_relation_quotes',
                ):
                    summary[key] = quality[key]
            else:
                for key in ('changes', 'jira_impacts', 'requirement_impacts', 'code_risks'):
                    summary[key] = rows[0].get(key)
    return dict(model=models.pop(), method=methods.pop(), failed_attempts=errors, series=result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        '--live',
        choices=(*PHASES, 'changes', 'long', 'long-code'),
        help='Run one phase with the configured OpenCode (up to 24 calls)',
    )
    mode.add_argument('--summarize', type=Path, help='Read JSONL output of one phase')
    mode.add_argument('--compare', type=Path, nargs='+', help='Compare stage 14 JSONL files')
    parser.add_argument('--variant', choices=VARIANTS, default='original')
    parser.add_argument('--only', type=int, nargs='+', choices=range(1, len(DATA['pairs']) + 1))
    args = parser.parse_args()
    if args.live not in PHASES and args.only:
        parser.error('--only applies to labelled requirement pairs')
    if args.compare:
        records = []
        for path in args.compare:
            with path.open(encoding='utf-8-sig') as stream:
                records.extend(json.loads(line) for line in stream if line.strip())
        print(json.dumps(compare_series(records), indent=2))
    elif args.summarize:
        with args.summarize.open(encoding='utf-8-sig') as stream:
            print(json.dumps(summarize([json.loads(line) for line in stream if line.strip()])))
    elif args.live:
        settings = Settings()
        config = OpenCodeAnalysisConfig(
            base_url=settings.opencode_base_url,
            password=settings.opencode_password,
            token=settings.opencode_token,
            timeout_seconds=120,
            max_input_bytes=settings.analysis_request_max_bytes,
            max_preliminary_bytes=settings.analysis_preliminary_max_bytes,
        )
        live(config, args.live, sys.stdout, args.only, args.variant)
    else:
        print(json.dumps({phase: measure(phase) for phase in PHASES[:2]}))


if __name__ == '__main__':
    main()
