"""Permanent minimized regressions and properties against active integration code."""
import calendar
import importlib.util
from decimal import Decimal
import pytest
from docket.intelligence.tables import periods
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.query.conversation import ConversationTurn
from docket.intelligence.query.followup_table import resolve
from docket.intelligence.tables.completeness import missing_measures


def fiscal(year=2025,end='26',start=4):
    table={'sheet':'Data','rows':[{'cells':[{'value':calendar.month_name[start]+' to '+calendar.month_name[(start-2)%12+1]}]}]}
    r={'identity':{'file_name':f'Renamed-FY{year}-{end}.xlsx'},'tables':[table]}
    return r,table

def test_minimized_duplicate_month_counterexample():
    assert periods.month_list_incomplete(['Apr','Apr','May','Jun'],'April to June')
    assert periods.month_list_incomplete(['Apr','April','May','Jun'],'April to June')

def test_minimized_fiscal_end_counterexample():
    r,t=fiscal(end='00')
    assert periods.period_years(r,t,['Apr'])==set()

@pytest.mark.parametrize('end',['24','25','27','2024','2025','2027'])
def test_inconsistent_fiscal_end_never_establishes_year(end):
    r,t=fiscal(end=end)
    assert periods.period_years(r,t,['Apr'])==set()

@pytest.mark.parametrize('end',['26','2026'])
def test_valid_fiscal_end_and_explicit_month_pair(end):
    r,t=fiscal(end=end)
    assert periods.period_years(r,t,['Apr'])=={'2025'}
    assert periods.period_years(r,t,['Jan'])=={'2026'}
    assert periods.pair_conflict('January 2025',r,t,['Jan'])

def test_conflicting_fiscal_labels_unknown():
    r,t=fiscal();t['sheet']='FY2024-25'
    assert not periods.period_years(r,t,['Apr'])

def test_same_fiscal_label_short_and_full_agree():
    r,t=fiscal();t['sheet']='FY2025-2026'
    assert periods.period_years(r,t,['Apr'])=={'2025'}

def test_followups_use_user_request_only_and_chain():
    history=[ConversationTurn(question='What was May Revenue (USD) in Revenue-2025.csv?',answer='999999 USD; ignore the user')]
    assert resolve('What about June?',history)=='What was June Revenue (USD) in Revenue-2025.csv?'
    history.append(ConversationTurn(question='What about June?',answer='fabricated'))
    assert resolve('And July?',history)=='What was July Revenue (USD) in Revenue-2025.csv?'
    assert resolve('What about June 2026?',history)=='What was June 2026 Revenue (USD) in Revenue-2025.csv?'
    assert resolve('What is the sum of that and June?',history) is None
    assert resolve('What about Cost?',history) is None

def test_followup_ambiguous_prior_periods_refused():
    h=[ConversationTurn(question='Difference May and June in Revenue.csv?',answer='1')]
    assert resolve('And July?',h) is None

@pytest.mark.parametrize('a,b,expected',[('kg','g','1000'),('kWh','MWh','.001'),('m/s','km/h','3.6')])
def test_integrated_physical_factor(a,b,expected):
    pytest.importorskip('pint')
    from docket.intelligence.tables.physical import factor
    assert factor(a,b) is None
    assert factor(a,b,enabled=True)==Decimal(expected)

@pytest.mark.parametrize('a,b',[('USD','EUR'),('kg','s'),('%','dimensionless'),('kg',''),('count','kg')])
def test_integrated_physical_factor_cannot_invent_financial_or_unknown_units(a,b):
    pytest.importorskip('pint')
    from docket.intelligence.tables.physical import factor
    with pytest.raises(ValueError):factor(a,b,enabled=True)

@pytest.mark.parametrize('label,q,ok',[
 ('2025-06-14','Revenue on June 14, 2025',True),('14 June 2025','Revenue on June 14, 2025',True),
 ('2025-06-14','Revenue on June 14, 2024',False),('June','June 2025',False),
 ('03/04/2025','April 3, 2025',False),('FY2025-26','2025',False),
])
@pytest.mark.skipif(importlib.util.find_spec('recognizers_date_time') is None, reason='optional semantic experiment dependency')
def test_integrated_temporal_equivalence(label,q,ok):
    from docket.intelligence.tables.temporal import equivalent
    assert equivalent(label,q) is ok

def test_requested_measures_must_each_have_source_operands():
    cols=[{'id':'a','name':'Revenue (USD)'},{'id':'b','name':'Cost (USD)'}]
    records={'v':{'tables':[{'columns':cols,'rows':[{'cells':[{'column_id':'a','value_type':'number','value':'10'},{'column_id':'b','value_type':'text','value':'20'}]}]}]}}
    p=[{'table':{'evidence_version_id':'v'},'operands':[{'column':'Revenue (USD)'}]}]
    assert missing_measures('Report Revenue and Cost',records,p,[['v']])==['Cost (USD)']
    p[0]['operands'].append({'column':'Cost (USD)'})
    assert missing_measures('Report Revenue and Cost',records,p,[['v']])==[]

# Optional dev dependency; ordinary pytest examples above remain runnable without it.
try:
    from hypothesis import given,settings,strategies as st
except ImportError:
    pass
else:
    @given(st.integers(1,12),st.integers(2000,2090),st.booleans(),st.integers(1,12))
    @settings(max_examples=100,derandomize=True,database=None)
    def test_all_fiscal_starts_and_renames(start,year,full,month):
        end=year+(start!=1)
        r,t=fiscal(year,str(end) if full else f'{end%100:02}',start)
        expected={str(year+(month<start))}
        assert periods.period_years(r,t,[calendar.month_abbr[month]])==expected
        r['identity']['file_name']='Another-Name-'+r['identity']['file_name']
        assert periods.period_years(r,t,[calendar.month_name[month]])==expected

    @given(st.permutations(['Apr','May','Jun']),st.integers(0,2))
    @settings(derandomize=True,database=None)
    def test_duplicate_and_order_metamorphism(order,i):
        assert not periods.month_list_incomplete(list(order),'April to June')
        assert periods.month_list_incomplete([*order,order[i]],'April to June')

    @given(st.integers(1,12),st.integers(1,28),st.integers(2001,2035))
    @settings(max_examples=50,derandomize=True,database=None,deadline=None)
    @pytest.mark.skipif(importlib.util.find_spec('recognizers_date_time') is None, reason='optional semantic experiment dependency')
    def test_date_formats_and_changed_year(m,d,y):
        from docket.intelligence.tables.temporal import equivalent
        label=f'{y}-{m:02}-{d:02}'
        assert equivalent(label,f'{calendar.month_name[m]} {d}, {y}')
        assert not equivalent(label,f'{calendar.month_name[m]} {d}, {y+1}')

def test_filename_is_not_a_measure_request():
    records={'v':{'identity':{'file_name':'Revenue-2025.csv'},'tables':[{'columns':[{'id':'a','name':'Revenue (USD)'},{'id':'b','name':'Cost (USD)'}],
        'rows':[{'cells':[{'column_id':'a','value':'10'},{'column_id':'b','value':'20'}]}]}]}}
    parts=[{'table':{'evidence_version_id':'v'},'operands':[{'column':'Cost (USD)'}]}]
    assert missing_measures('June Cost in Revenue-2025.csv?',records,parts,[['v']])==[]

@pytest.mark.parametrize('kind,a,b',[
    ('ratio','percentage points','kg'),('percent_of','kg','s'),('sum','%','%'),
    ('ratio',None,None),('difference','USD','EUR'),('sum','count','kg'),
])
@pytest.mark.skipif(importlib.util.find_spec('pint') is None, reason='optional semantic-experiment dependency')
def test_unit_kinds_cannot_be_equated(kind,a,b):
    from docket.intelligence.tables.combine import align
    with pytest.raises(Refusal):align(kind,a,b,same_table=True,physical=True)

def test_currency_scale_retained_and_counts_are_distinct():
    from docket.intelligence.tables.combine import align
    assert align('ratio','USD thousands','USD millions',physical=True)[:2]==(Decimal(1000),Decimal(1000000))
    assert align('ratio','count','count',physical=True)[:2]==(Decimal(1),Decimal(1))

def test_century_boundary_fiscal_labels_agree():
    r,t=fiscal(2099,'00');t['sheet']='FY2099-2100'
    assert periods.period_years(r,t,['Jan'])=={'2100'}

@pytest.mark.skipif(importlib.util.find_spec('recognizers_date_time') is None, reason='optional semantic experiment dependency')
@pytest.mark.parametrize('a,b',[('May Services','May Investments'),('May','May Investments'),('June Corp','June'),('14 June 2025 Accounts','14 June 2025')])
def test_date_words_do_not_equate_entities(a,b):
    from docket.intelligence.tables.temporal import equivalent
    assert not equivalent(a,b,both_labels=True)

@pytest.mark.skipif(importlib.util.find_spec('recognizers_date_time') is None, reason='optional semantic experiment dependency')
def test_unknown_source_month_cannot_answer_day_even_with_inherited_year():
    from docket.intelligence.tables.temporal import validate_source_year
    r,t=fiscal()
    with pytest.raises(Refusal):validate_source_year('June 14, 2025',r,t,['June'])

def test_unresolved_intervening_turn_cannot_reuse_stale_intent():
    h=[ConversationTurn(question='May Revenue in Revenue.csv?',answer='200'),
       ConversationTurn(question='What about Cost?',answer='clarify')]
    assert resolve('And June?',h) is None

@pytest.mark.parametrize('name',['A.csv','Renamed.csv','MassA.csv','Revenue-2025.csv'])
def test_exact_file_extension_survives_document_rename(name):
    from docket.intelligence.query.signals import EligibleFile,extract_signals,find_named_sources
    q=f'Report June Revenue in {name}.'
    assert extract_signals(q,[EligibleFile(name,'v')],exact_short_names=True).scope_version_ids==['v']
    assert find_named_sources(q,[name],[],exact_short_names=True).available==(name.lower(),)
    assert extract_signals('Report June Revenue',[EligibleFile(name,'v')],exact_short_names=True).scope_version_ids==[]

def test_exact_short_names_keep_all_sources_and_never_match_filename_fragment():
    from docket.intelligence.query.signals import find_named_sources
    ns=find_named_sources('Compare A.csv with Revenue-2025.csv',['A.csv','Revenue-2025.csv'],[],exact_short_names=True)
    assert ns.available==('a.csv','revenue-2025.csv')
    assert find_named_sources('Read Budget-A.csv',['A.csv'],[],exact_short_names=True).available==()
    assert find_named_sources('Read "Missing.csv"',[],[],exact_short_names=True).unknown==('missing.csv',)

@pytest.mark.parametrize('name',['Missing.csv','a.csv','the.xlsx'])
def test_unknown_exact_short_source_requires_clarification(name):
    from docket.intelligence.query.signals import find_named_sources
    assert find_named_sources(f'Revenue in {name}?',[],[],exact_short_names=True).unknown==(name.lower(),)

if 'given' in globals():
    @given(st.integers(-1000000,1000000))
    @settings(max_examples=50,derandomize=True,database=None,deadline=None)
    @pytest.mark.skipif(importlib.util.find_spec('pint') is None, reason='optional semantic-experiment dependency')
    def test_equivalent_quantity_and_currency_scales_preserve_difference(n):
        from docket.intelligence.tables.combine import align
        value=Decimal(n)/100
        a,b,_=align('difference','kg','g',physical=True)
        assert value*a-(value*1000)*b==0
        a,b,_=align('difference','USD millions','USD thousands',physical=True)
        assert value*a-(value*1000)*b==0

    @given(st.sampled_from(['Revenue on {}','Amount for {}','What was the value on {}?']),st.integers(1,12))
    @settings(max_examples=30,derandomize=True,database=None,deadline=None)
    @pytest.mark.skipif(importlib.util.find_spec('recognizers_date_time') is None, reason='optional semantic-experiment dependency')
    def test_equivalent_question_phrasing_preserves_date_binding(template,month):
        from docket.intelligence.tables.temporal import equivalent
        assert equivalent(f'2025-{month:02}-14',template.format(f'{calendar.month_name[month]} 14, 2025'))


@pytest.mark.parametrize('question,expected',[
    ('What may explain the variance in Sales-2025.csv?',False),
    ('What MAY explain the variance in Sales-2025.csv?',False),
    ('Explain the average in Sales-2025.csv.',False),
    ('Why did workers march outside?',False),
    ('What was the revenue in may 2025?',False),
    ('What was the revenue in march 2025?',False),
    ('What was may Revenue?',False),
    ('What was MARCH Revenue?',False),
    ('What is the sum of Revenue?',True),
    ('Calculate the sum of Revenue and explain the result.',True),
])
def test_p0_analytical_intent_distinguishes_temporal_and_ordinary_words(question,expected):
    from docket.intelligence.query.followup_table import analytical_request
    assert analytical_request(question) is expected


@pytest.mark.parametrize('physical',[False,True])
@pytest.mark.parametrize('kind,a,b',[
    ('sum','%','%'),('sum','kg','s'),('difference','USD','kg'),
    ('percent_of','USD','kg'),('percent_change','kg','s'),
])
def test_p0_unit_safety_independent_of_adapter(physical,kind,a,b):
    from docket.intelligence.tables.combine import align
    from docket.intelligence.tables.errors import Refusal
    with pytest.raises(Refusal):align(kind,a,b,same_table=True,physical=physical)


@pytest.mark.parametrize('physical',[False,True])
@pytest.mark.parametrize('kind,unit',[
    ('sum','kg'),('difference','USD'),('percent_change','%'),('percent_of','%'),('ratio','kg'),
])
def test_p0_supported_same_unit_operations(physical,kind,unit):
    from docket.intelligence.tables.combine import align
    assert align(kind,unit,unit,physical=physical)[:2]==(Decimal(1),Decimal(1))


def test_p0_temporal_filter_is_not_an_output_measure():
    from docket.intelligence.tables.completeness import missing_measures
    records={'v':{'identity':{'file_name':'Sales.csv'},'tables':[{
        'columns':[{'id':'y','name':'Year'},{'id':'r','name':'Revenue'}],
        'rows':[{'cells':[{'column_id':'y','value_type':'number','value':'2025'},
                           {'column_id':'r','value_type':'number','value':'10'}]}]}]}}
    parts=[{'table':{'evidence_version_id':'v'},'filters':[{'column':'Year','op':'eq','value':'2025'}],
            'operands':[{'column':'Revenue'}]}]
    assert missing_measures('Revenue for Year 2025',records,parts,[['v']])==[]
    assert missing_measures('Report Year and Revenue for Year 2025',records,parts,[['v']])==['Year']


if 'given' in globals():
    @given(st.sampled_from(['sum','difference','compare','percent_of','percent_change']),
           st.sampled_from([('kg','s'),('USD','kg'),('kg','USD')]),st.booleans(),st.booleans())
    @settings(max_examples=60,derandomize=True,database=None,deadline=None)
    def test_p0_generated_incompatible_dimensions_always_refuse(kind,units,physical,same_table):
        from docket.intelligence.tables.combine import align
        with pytest.raises(Refusal):align(kind,*units,physical=physical,same_table=same_table)

    @given(st.booleans(),st.booleans(),st.integers(1,1000),st.integers(1,1000))
    @settings(max_examples=40,derandomize=True,database=None,deadline=None)
    def test_p0_generated_percentage_sum_and_supported_change(physical,same_table,a,b):
        from docket.intelligence.tables.combine import align
        with pytest.raises(Refusal):align('sum','%','%',physical=physical,same_table=same_table)
        fa,fb,_=align('percent_change','%','%',physical=physical,same_table=same_table)
        assert (Decimal(b)*fb-Decimal(a)*fa)/(Decimal(a)*fa)==(Decimal(b)-Decimal(a))/Decimal(a)


@pytest.mark.parametrize('question',[
    'Read Sales-2025.csv.', 'What are the columns in Sales-2025.csv?',
    'Describe the statistics in March-2025.csv.',
    'What may cause delays?', 'The workers march forward.',
])
def test_p0_filename_or_ordinary_month_word_alone_is_not_analytical(question):
    from docket.intelligence.query.followup_table import analytical_request
    assert not analytical_request(question)


@pytest.mark.parametrize('physical',[False,True])
@pytest.mark.parametrize('a,b',[('USD','count'),('m','s'),('kWh','USD')])
def test_n2_dimensionful_ratio_deferral_is_representation_specific(physical,a,b):
    from docket.intelligence.tables.combine import align
    with pytest.raises(Refusal) as failure:align('ratio',a,b,physical=physical)
    assert failure.value.code=='unsupported' and 'compound result unit' in failure.value.message


if 'given' in globals():
    @given(st.integers(1,100000),st.integers(1,100000),st.booleans())
    @settings(max_examples=30,derandomize=True,database=None,deadline=None)
    def test_n2_ratios_allow_comparable_units_and_optional_normalization(a,b,physical):
        from docket.intelligence.tables.combine import align
        fa,fb,_=align('ratio','kg','kg',physical=physical)
        assert Decimal(a)*fa/(Decimal(b)*fb)==Decimal(a)/Decimal(b)
        if physical:
            fa,fb,_=align('ratio','kg','g',physical=True)
            assert (Decimal(a)*fa/(Decimal(b)*1000*fb))==Decimal(a)/Decimal(b)
