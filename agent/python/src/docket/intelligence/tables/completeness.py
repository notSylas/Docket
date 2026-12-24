"""Source-backed checks for explicitly named numeric columns, without model interpretation."""
import re
from docket.intelligence.tables.units import cell_text, parse_amount

def _phrase(text):
    return ' '.join(re.findall(r'[a-z0-9]+',text.casefold()))

# A model or variant code ("HX-400", "K-05", "M16"): it names one of several things a table compares, not a measure.
_IDENTIFIER = re.compile(r"^[A-Za-z]{1,4}-?\d{1,5}[A-Za-z]{0,2}$")
_PERIODISH = re.compile(r"^(?:q[1-4]|h[12]|fy\d{2,4}|ytd)$", re.I)


def _lead(name):
    return _phrase(re.sub(r'\([^)]*\)', '', str(name).split(' / ')[0]))


def _identifier_column(name):
    base = re.sub(r'\([^)]*\)', '', str(name)).strip()
    return bool(_IDENTIFIER.match(base)) and not _PERIODISH.match(base)


_GENERIC = frozenset({'cost', 'costs', 'total', 'amount', 'value', 'combined', 'the', 'and', 'of', 'in', 'a'})


def _content(name):
    return {w for w in _phrase(re.sub(r'\([^)]*\)', '', str(name))).split() if w not in _GENERIC}


# A combined column is a SUM of its measures only when it joins them additively. These words make a column something else
# (a difference, a ratio, a share, one measure net of another), and it then answers for none of the measures it names.
_NON_ADDITIVE = frozenset({'minus', 'less', 'excluding', 'excl', 'except', 'without', 'net', 'ratio', 'per', 'vs', 'versus', 'over',
                           'share', 'percent', 'percentage', 'pct', 'rate', 'margin', 'change', 'difference', 'diff', 'growth',
                           'before', 'after', 'against', 'relative', 'to', 'from', 'by', 'x', 'times', 'divided'})


def _additive(name):
    raw = str(name)
    if re.search(r'[/%\u00f7\u00d7*]|\s-\s|\s\u2013\s', raw):
        return False
    return not (set(_phrase(re.sub(r'\([^)]*\)', ' ', raw)).split()) & _NON_ADDITIVE)


def _covered_by_combined_column(column, table, version, operands, asked=''):
    """A column that combines the measures ("Energy and maintenance") that was read answers for each measure it names, but only
    when the QUESTION names all of them: a question about energy alone is not answered by energy plus maintenance. The combined
    column must join its measures additively (not a difference, ratio or share) and each of them must be a measure of this table.

    The operand column must carry the content words of this column and of at least one other measure column of the same table;
    a column that names only this one measure, or only unrelated words, covers nothing."""
    mine = _content(re.sub(r'\([^)]*\)', '', column['name']))
    if not mine:
        return False
    asked_words = set(asked.split())
    for v, o in operands:
        if v != version or o.get('column') == column['name']:
            continue
        words = _content(o.get('column', ''))
        siblings = [_content(c['name']) for c in table['columns'] if c['id'] != column['id'] and c['name'] != o.get('column')]
        siblings = [s for s in siblings if s]
        if (mine <= words and any(s <= words and not s <= mine for s in siblings) and len(words) > len(mine)
                and _additive(o.get('column', '')) and words <= asked_words):
            return True
    return False


def missing_measures(question, records, part_records, groups):
    # Document identity is not a requested measure (Cost in Revenue-2025.csv).
    for record in records.values():
        name = record.get('identity', {}).get('file_name')
        if name:
            question = re.sub(re.escape(name), ' ', question, flags=re.I)
    asked=' '+_phrase(question)+' '
    operands=[(p.get('table',{}).get('evidence_version_id'),o) for p in part_records for o in p.get('operands',[])]
    gaps=[]
    # Tables the answer actually read (when the records say which): another table of the same document that happens to hold a
    # column the question's words match (a variant code, or the continuation of the table that was read) is not a measure
    # that was asked for and left out.
    used_tables={p.get('table',{}).get('table_id') for p in part_records} - {None}
    used_leads={_lead(c['name']) for v in {v for v,_ in operands} for t in records.get(v,{}).get('tables',[])
                if t.get('id') in used_tables for c in t['columns']}
    # Only the source groups the request actually identified, not unrelated library columns.
    for group in groups:
        for version in group:
            for table in records.get(version,{}).get('tables',[]):
                other = bool(used_tables) and table.get('id') not in used_tables
                for column in table['columns']:
                    if other and (_lead(column['name']) in used_leads or _identifier_column(column['name'])):
                        continue
                    base=re.sub(r'\([^)]*\)','',column['name']).strip()
                    column_asked = asked
                    if _phrase(base) in ('year', 'month', 'quarter', 'day'):
                        for p in part_records:
                            if p.get('table', {}).get('evidence_version_id') != version:
                                continue
                            for f in p.get('filters', []):
                                if _phrase(f.get('column', '')) == _phrase(base) and f.get('op') == 'eq':
                                    value = _phrase(str(f.get('value', '')))
                                    if value.isdigit():
                                        column_asked = re.sub(
                                            rf'\b(?:in|for|during|where) (?:the )?{re.escape(_phrase(base))} (?:is )?{value}\b',
                                            ' ', column_asked)
                    if not base or ' '+_phrase(base)+' ' not in column_asked:
                        continue
                    if not any(c.get('value_type') != 'boolean' and parse_amount(cell_text(c)) is not None
                               for row in table['rows'] for c in row['cells'] if c['column_id']==column['id']):
                        continue
                    if not any(v in group and o.get('column')==column['name'] for v,o in operands):
                        if _covered_by_combined_column(column, table, version, operands, asked):
                            continue
                        gaps.append(column['name'])
    return sorted(set(gaps))
