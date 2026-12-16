"""Сравнение отбора и проверенных ответов на синтетических парах."""

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import asdict
from pathlib import Path
from statistics import median
from time import monotonic
from unittest.mock import patch

from tracereq.application.analysis_context import AnalysisContextPolicy, AnalysisContextSelector
from tracereq.application.analysis_pipeline import ReviewedRequirementAnalyzer
from tracereq.domain.analysis import (
    AnalysisContextScope,
    AnalysisInput,
    AnalysisResultRejected,
    AnalysisSource,
    AnalysisUnavailable,
    RequirementFacts,
)
from tracereq.infrastructure import opencode_prompt
from tracereq.infrastructure.opencode_analysis import (
    OpenCodeAnalysisConfig,
    OpenCodeRequirementAnalyzer,
)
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


def materials(phase):
    candidates = [AnalysisSource(1, p['id'], p['id'], *p['candidate']) for p in DATA['pairs']]
    selector = AnalysisContextSelector(
        AnalysisContextPolicy(
            DATA['k'], DATA['max_source_bytes'], tuple(tuple(g) for g in DATA['glossary'])
        )
    )
    for pair in DATA['pairs']:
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


def live(config, phase, stream, only=None):
    def run(case):
        pair, request = case
        key = pair['id']
        start = monotonic()
        gateway = OpenCodeRequirementAnalyzer(config)
        analyzer = ReviewedRequirementAnalyzer(gateway, gateway)
        record = {
            'id': key,
            'phase': phase,
            'model': config.model,
            'expected': pair['expected'],
            'context': [s.requirement_id for s in request.context],
        }
        try:
            report = analyzer.analyze(request)
            record['findings'] = [asdict(f) for f in report.relations]
        except (AnalysisResultRejected, AnalysisUnavailable) as exc:
            record['error'] = str(exc)
        record['seconds'] = round(monotonic() - start, 2)
        return record

    cases = [(p, r) for p, r in materials(phase) if not only or p['id'] in only]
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
    for record in records:
        key = record['id']
        expected = record['expected']
        if 'error' in record:
            errors.append(key)
            continue
        times.append(record['seconds'])
        labels = set()
        for finding in record['findings']:
            quotes += len(finding['quotes'])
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
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        '--live', choices=PHASES, help='Run one phase with the configured OpenCode (up to 24 calls)'
    )
    mode.add_argument('--summarize', type=Path, help='Read JSONL output of one phase')
    parser.add_argument('--only', type=int, nargs='+', choices=range(1, len(DATA['pairs']) + 1))
    args = parser.parse_args()
    if args.summarize:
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
        live(config, args.live, sys.stdout, args.only)
    else:
        print(json.dumps({phase: measure(phase) for phase in PHASES[:2]}))


if __name__ == '__main__':
    main()
