"""Bounded analytical references reconstructed from current evidence, never prose.

No client state or cached numbers are accepted. Each use rebuilds two scalar
lookups through the existing grounding, integrity and authorization checks.
The resulting state is request-local audit data, not a reusable capability.
"""
from dataclasses import dataclass
from decimal import localcontext
import re

from docket.intelligence.query import followup_table
from docket.knowledge.sources.documents import document_id_for
from docket.intelligence.tables import periods, contract
from docket.intelligence.tables.answer import render_combined, render_limitation
from docket.intelligence.tables.combine import combine_results, scalar, _unit_parts
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import parse_plan
from docket.intelligence.tables.query import TableOutcome
from docket.intelligence.tables.question import check_plan, check_result
from docket.intelligence.tables.units import fold, cell_text

_CELL = re.compile(
    rf'(?P<period>{periods._MONTH})(?:\s+(?P<year>(?:19|20)\d{{2}}))?\s+'
    r'(?P<measure>[\w ()%/.-]+?)\s+(?:in|from)\s+'
    r'(?P<file>[^\s"\'<>]+\.(?:csv|tsv|xlsx|xlsm))', re.I)
_LOOKUP = re.compile(r'\s*what\s+(?:was|is)\s+(.+?)\s*[?]?\s*', re.I)
_CELL_MEASURE_FIRST = re.compile(
    rf'(?:the\s+)?(?P<measure>[\w ()%/.-]+?)\s+for\s+(?P<period>{periods._MONTH})'
    r'(?:\s+(?P<year>(?:19|20)\d{2}))?\s+(?:in|from)\s+'
    r'(?P<file>[^\s"\'<>]+\.(?:csv|tsv|xlsx|xlsm))', re.I)
_BINARY = re.compile(r'\s*(?:what is the\s+)?(?P<kind>sum of|difference between|compare)\s+that\s+and\s+(?P<cell>.+?)\s*[?]?\s*', re.I)


@dataclass(frozen=True)
class Reference:
    kind: str
    cells: tuple[dict, dict]
    question: str


def reconstruct_request(question, history):
    """One unambiguous prior scalar request and an explicit new operand only."""
    binary = _BINARY.fullmatch(question)
    if not binary or not history:
        return None
    context = followup_table.resolve(history[-1].question, history[:-1])
    lookup = _LOOKUP.fullmatch(context or '')
    prior = (_CELL.fullmatch(lookup[1]) or _CELL_MEASURE_FIRST.fullmatch(lookup[1])) if lookup else None
    current = _CELL.fullmatch(binary['cell']) or _CELL_MEASURE_FIRST.fullmatch(binary['cell'])
    if not prior or not current:
        return None
    # A measure is one heading, not a second intent, instruction or operation.
    if any(re.search(r'\b(and|or|sum|total|average|instead|not|except|ignore)\b', m['measure'], re.I)
           for m in (prior, current)):
        return None
    expanded = re.sub(r'\bthat\b', prior[0], question, count=1, flags=re.I)
    return Reference({'sum of':'sum', 'difference between':'difference', 'compare':'compare'}[binary['kind'].lower()],
                     (prior.groupdict(), current.groupdict()), expanded)


def execute(reference, engine, allowed, eligible, *, temporal=False, physical=False):
    """Rebuild trusted state from verified scalar execution and combine by code."""
    try:
        records = engine.records(allowed)
        results, states = [], []
        for cell in reference.cells:
            matches = []
            for version, record in records.items():
                if fold(record['identity']['file_name']) != fold(cell['file']):
                    continue
                for table in record['tables']:
                    columns = [c for c in table['columns'] if fold(c['name']) == fold(cell['measure'])]
                    if len(columns) != 1:
                        continue
                    filters = []
                    for column in table['columns']:
                        if fold(column['name']) not in ('month', 'period', 'reporting period'):
                            continue  # a company named May is not a reporting period
                        labels = {cell_text(c).strip() for row in table['rows'] for c in row['cells']
                                  if c['column_id'] == column['id']}
                        labels = [v for v in labels if periods.is_month(v) and
                                  periods._NUMBER[v.casefold().rstrip('.')] == periods._NUMBER[cell['period'].casefold().rstrip('.')]]
                        filters += [(column['name'], v) for v in labels]
                    if len(filters) == 1:
                        matches.append((version, record, table, columns[0], filters[0]))
            if len(matches) != 1:
                raise Refusal('ambiguous_table', 'the conversational operand does not resolve to one source table and measure')
            version, record, table, column, (label, value) = matches[0]
            plan = parse_plan(dict(operation='lookup', table=table['id'], columns=[column['name']],
                                   filters=[dict(column=label, op='eq', value=value)]))
            # Check each operand against its OWN request, so a sibling's year or
            # measure cannot accidentally satisfy the first operand's constraint.
            request = f"What was {cell['period']} {cell['year'] or ''} {cell['measure']} in {cell['file']}?"
            check_plan(plan, request, record, table, period_binding=True, temporal_normalization=temporal)
            result = engine.execute(plan, allowed, figures=True)
            check_result(result, request, record, table)
            number, unit = scalar(result)
            if result.verification != 'verified' or not result.evidence_complete or not number.is_finite():
                raise Refusal('unverified_data', 'a conversational operand needs complete verified source evidence')
            years = periods.period_years(record, table, [value])
            if len(years) != 1 and cell['year']:
                raise Refusal('plan_mismatch', 'the reporting year of the conversational operand is unresolved')
            source = eligible.get(version)
            if source is None:
                raise Refusal('unauthorized', 'the conversational source is no longer authorized')
            _, scale, _ = _unit_parts(unit)
            states.append(dict(entity=[f.model_dump(exclude_none=True) for f in plan.filters],
                measure=column['name'], reporting_period=dict(label=value,
                    year=next(iter(years)) if len(years) == 1 else None,
                    source_label=record['identity']['file_name']),
                value=str(number), unit=unit, scale=str(scale or 1), operation=result.operation,
                document_id=document_id_for(source.source_id, source.path), source_id=source.source_id,
                **result.table, operands=[o.to_record() for o in result.operands],
                authorization_scope=dict(allowed_version_ids=sorted(allowed), reuse='reconstruct_only'),
                verification=result.verification))
            results.append(result)
        identities = [{(r.table['content_hash'], o.row_id, o.column_id) for o in r.operands} for r in results]
        if reference.kind == 'sum' and identities[0] & identities[1]:
            raise Refusal('unsupported', 'the requested sum would count the same source cell twice')
        with localcontext() as context:
            context.prec = 60
            combined = combine_results(reference.kind, reference.question, results, physical=physical)
        if combined.kind != reference.kind:
            raise Refusal('incompatible_units', '; '.join(combined.notes))
        current = engine.records(allowed)
        if any(r.table['evidence_version_id'] not in current for r in results):
            raise Refusal('source_changed', 'source authorization or version changed during calculation')
        record = dict(status='answered', **combined.to_record(),
                      contract=contract.record_for(contract.COMPUTED, 'source-rebuilt conversational operands', numeric=True),
                      analytical_state=dict(basis='current authorized original evidence', operands=states,
                                            operation=reference.kind, persistence='request_local'))
        evidence = list({e.chunk_id:e for r in results for e in r.evidence}.values())
        return TableOutcome('answered', record, render_combined(combined, units=True), evidence)
    except Refusal as refusal:
        return TableOutcome('limitation', dict(status='limitation', refusal=refusal.to_record()), render_limitation(refusal, None))
