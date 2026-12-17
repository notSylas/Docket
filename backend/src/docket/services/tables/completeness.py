"""Source-backed checks for explicitly named numeric columns, without model interpretation."""
import re
from docket.services.tables.units import cell_text, parse_amount

def _phrase(text):
    return ' '.join(re.findall(r'[a-z0-9]+',text.casefold()))

def missing_measures(question, records, part_records, groups):
    # Document identity is not a requested measure (Cost in Revenue-2025.csv).
    for record in records.values():
        name = record.get('identity', {}).get('file_name')
        if name:
            question = re.sub(re.escape(name), ' ', question, flags=re.I)
    asked=' '+_phrase(question)+' '
    operands=[(p.get('table',{}).get('evidence_version_id'),o) for p in part_records for o in p.get('operands',[])]
    gaps=[]
    # Only the source groups the request actually identified, not unrelated library columns.
    for group in groups:
        for version in group:
            for table in records.get(version,{}).get('tables',[]):
                for column in table['columns']:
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
                        gaps.append(column['name'])
    return sorted(set(gaps))
