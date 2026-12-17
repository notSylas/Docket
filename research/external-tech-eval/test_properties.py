"""Generated tests exercise production functions, not copies of their logic."""
from decimal import Decimal
import calendar
import pytest
from hypothesis import given, settings, strategies as st, find
from docket.services.tables import periods
from docket.services.tables.units import parse_amount, common_unit, Number, Unit
from docket.services.tables.plan import parse_plan
from docket.services.tables.plan_schema import plan_json_schema
from docket.services.tables.errors import Refusal
import jsonschema

settings.register_profile('research',max_examples=100,derandomize=True,database=None,deadline=None)
settings.load_profile('research')

def record(start=4,year=2025, fiscal=True):
    end=(start-2)%12+1
    table={'sheet':'Revenue','rows':[{'cells':[{'value':calendar.month_name[start]+' to '+calendar.month_name[end]}]}]}
    return {'identity':{'file_name':f'Revenue-FY{year}-{str(year+1)[-2:]}.xlsx' if fiscal else 'Revenue.xlsx'},'tables':[table]}

@given(st.integers(1,12),st.booleans())
def test_month_alias_equivalence(m,dot):
    assert periods.row_label_grounded(calendar.month_abbr[m]+('.' if dot else ''),'revenue in '+calendar.month_name[m])

@given(st.integers(1,12),st.integers(1,12).filter(lambda x:x!=0),st.integers(2000,2090))
def test_source_backed_fiscal_calendar(start,m,year):
    r=record(start,year)
    assert periods.period_years(r,r['tables'][0],[calendar.month_name[m]])=={str(year+(m<start))}

@given(st.integers(1,12))
def test_unknown_year_is_not_defaulted(m):
    r=record(fiscal=False)
    assert periods.period_years(r,r['tables'][0],[calendar.month_name[m]])==set()

@given(st.permutations(['Apr','May','Jun']))
def test_month_row_permutation(values):
    assert not periods.month_list_incomplete(list(values),'from April to June')
    assert periods.month_list_incomplete(list(values)[:-1],'from April to June')

@given(st.integers(-10000000,10000000),st.integers(0,99))
def test_decimal_parse(n,cents):
    v=Decimal(n)/100+Decimal(cents)/10000
    assert parse_amount(format(v,'f'))[0]==v

@given(st.sampled_from(['USD','GBP','EUR','INR']),st.sampled_from(['kg','kWh','m']))
def test_incompatible_dimensions(currency,measure):
    with pytest.raises(Refusal):
        common_unit([Number(Decimal(1),Unit(currency=currency)),Number(Decimal(2),Unit(measure=measure))])

@given(st.sampled_from(['sum','average','min','max','count']),st.text(min_size=1,max_size=15))
def test_schema_parser_agreement(op,column):
    p={'operation':op,'table':'T1','column':column}
    if not list(jsonschema.Draft202012Validator(plan_json_schema(1)).iter_errors(p)):
        assert parse_plan(p).operation==op

@given(st.sampled_from(['sum','average','min','max']))
def test_missing_operand_refused(op):
    with pytest.raises(Refusal): parse_plan({'operation':op,'table':'T1'})

@given(st.sampled_from(['budget','forecast']))
def test_changed_scenario_refuses(s):
    r=record();r['identity']['file_name']=s+'.xlsx'
    assert periods.scenario_conflicts('actual revenue',r,r['tables'][0])

@given(st.permutations(['Apr','May','Jun']))
def test_repeated_months_do_not_cover_missing(values):
    assert periods.month_list_incomplete([values[0],values[0],values[1]],'April to June')

@given(st.sampled_from(['USD','GBP']),st.integers(1,10**6))
def test_known_scale_changes_value(ccy,n):
    from docket.services.tables.combine import align
    a,b,_=align('sum',ccy+' thousands',ccy+' millions')
    assert Decimal(n)*b==Decimal(n)*a*1000


def test_subtotal_must_be_question_named():
    assert not periods.row_label_grounded('TOTAL (Apr-Sep)','total April to June')
    assert periods.row_label_grounded('TOTAL (Apr-Sep)','total April to September')


def test_ambiguous_column_and_column_permutation():
    from docket.services.tables.engine import _Context
    cols=[{'id':'a','name':'Revenue','header_path':['Revenue']},{'id':'b','name':'Revenue','header_path':['Revenue']}]
    for order in (cols,cols[::-1]):
        ctx=_Context('v',{}, {'columns':order},{})
        with pytest.raises(Refusal): ctx.column('Revenue')
        assert ctx.column('a')['id']=='a'
