"""Integrated checks with real structured evidence and a scripted planner."""
from tests.unit._plain import plain
import json,re
import importlib.util
from decimal import Decimal
import pytest
from test_table_query import fx, _write
from test_table_engine import lib, _csv, _table
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.query import TableQuery
from docket.intelligence.tables.combine import combine_results
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import parse_plan
from docket.intelligence.tables.question import check_plan
from docket.intelligence.query.conversation import ConversationTurn
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.query.scope import QueryScope
from docket.knowledge.sources.purge import SourcePurgeService

pytestmark=pytest.mark.skipif(importlib.util.find_spec('pint') is None or importlib.util.find_spec('recognizers_date_time') is None, reason='optional semantic-experiment dependencies')

FLAGS=dict(unified_engine_enabled=True,semantic_recovery_enabled=True,temporal_normalization_enabled=True,
           physical_units_enabled=True,table_period_binding=True,planner_typed_schema=True,table_combine=True)

@pytest.fixture
def enabled(fx):
    _write(fx.env.folder/'Revenue-2025.csv',[['Month','Revenue (USD)','Cost (USD)'],['May','200.20','60.20'],['June','300.30','90.30']])
    _write(fx.env.folder/'Energy-2025.csv',[['Month','Energy (kWh)'],['June','18']])
    fx.versions=fx.ingest()
    class Planner:
        def __init__(self):self.plan=None;self.calls=[]
        def generate(self,**kw):
            self.calls.append(kw)
            return json.dumps(self.plan(kw['prompt']) if callable(self.plan) else self.plan)
        def embed(self,text):return fx.gw.embed(text)
        def embed_batch(self,texts):return fx.gw.embed_batch(texts)
    gw=Planner();svc=fx.service(**FLAGS);svc._gateway=gw
    return fx,svc,gw

def lookup(table,column,month='June'):
    return dict(operation='lookup',table=table,filters=[{'column':'Month','op':'eq','value':month}],columns=[column])

def aliases(prompt):
    return {name:re.search(r'(T\d+)[^\n]*'+re.escape(name),prompt)[1] for name in ['Revenue-2025.csv','Energy-2025.csv']}

def report_plan(p):
    return dict(operation='combine',combine='report',parts=[lookup(aliases(p)['Revenue-2025.csv'],'Revenue (USD)'),lookup(aliases(p)['Energy-2025.csv'],'Energy (kWh)')])

def test_complete_named_report_uses_all_tables_despite_no_retrieval_hits(enabled,monkeypatch):
    fx,svc,gw=enabled;gw.plan=report_plan
    monkeypatch.setattr(svc,'_hybrid',lambda *a,**kw:[])
    r=svc.ask('Report June Revenue (USD) from Revenue-2025.csv and June Energy (kWh) from Energy-2025.csv.',mode=QueryMode.FAST)
    assert not r.abstained and '300.30' in r.answer and '18' in r.answer
    assert len(gw.calls)==1 and len({c.source_display_name for c in r.citations})==2

def test_report_cannot_silently_replace_incompatible_sum(enabled):
    fx,svc,gw=enabled;gw.plan=report_plan
    r=svc.ask('What is the sum of June Revenue (USD) from Revenue-2025.csv and June Energy (kWh) from Energy-2025.csv?',mode=QueryMode.FAST)
    assert 'not computed' in r.answer and ('dimensions' in r.answer or 'same unit' in r.answer)
    assert len(gw.calls)==1

def test_partial_named_report_is_not_complete_answer(enabled):
    fx,svc,gw=enabled;gw.plan=lambda p:lookup(aliases(p)['Energy-2025.csv'],'Energy (kWh)')
    r=svc.ask('Report June Revenue (USD) from Revenue-2025.csv and June Energy (kWh) from Energy-2025.csv.',mode=QueryMode.FAST)
    assert r.abstained and not r.citations and len(gw.calls)==1

def test_missing_measure_in_one_file_refuses(enabled):
    fx,svc,gw=enabled;gw.plan=lookup('T1','Revenue (USD)')
    r=svc.ask('Report June Revenue (USD) and Cost (USD) in Revenue-2025.csv.',mode=QueryMode.FAST)
    assert r.abstained and 'Cost' in r.answer and len(gw.calls)==1

def test_unusable_plan_never_generates_unverified_table_answer(enabled):
    fx,svc,gw=enabled;gw.plan={'operation':'none'}
    r=svc.ask('What is the sum of Revenue (USD) in Revenue-2025.csv?',mode=QueryMode.FAST)
    assert r.abstained and not r.citations and len(gw.calls)==1

def test_actual_chained_period_turns_revalidate_authorization(enabled):
    fx,svc,gw=enabled;gw.plan=lookup('T1','Revenue (USD)','May')
    q='What was May Revenue (USD) in Revenue-2025.csv?';first=svc.ask(q,mode=QueryMode.FAST)
    assert not first.abstained
    history=[ConversationTurn(question=q,answer=first.answer)];gw.plan=lookup('T1','Revenue (USD)')
    second=svc.ask('What about June?',mode=QueryMode.FAST,history=history)
    assert not second.abstained and '300.30' in second.answer and second.question=='What about June?'
    assert second.table_query['request_context']['original']=='What about June?'
    assert len(gw.calls)==2
    fx.env.source_manager.deactivate_source(fx.env.source.id)
    third=svc.ask('What about June?',mode=QueryMode.FAST,history=history)
    assert third.abstained and not third.citations and len(gw.calls)==2

def test_anaphoric_arithmetic_is_deferred_without_prior_figures(enabled):
    fx,svc,gw=enabled
    r=svc.ask('Add that to June.',mode=QueryMode.FAST,history=[ConversationTurn(question='May Revenue in Revenue-2025.csv?',answer='999999 USD')])
    assert r.abstained and not gw.calls

def test_scope_cannot_be_widened_by_complete_named_request(enabled):
    fx,svc,gw=enabled;gw.plan=lookup('T1','Revenue (USD)')
    r=svc.ask('Report June Revenue in Revenue-2025.csv and Energy in Energy-2025.csv.',mode=QueryMode.FAST,scope=QueryScope(documents=[fx.versions['Revenue-2025.csv']]))
    assert r.abstained and not r.citations

@pytest.mark.parametrize('reverse',[False,True])
def test_temporal_plan_engine_preserve_source_with_column_permutation(lib,reverse):
    rows=[['Date','Amount (USD)'],['2025-06-14','123.40']]
    if reverse:rows=[list(reversed(row)) for row in rows]
    _csv(lib,'Renamed.csv',rows);versions=lib.ingest()
    engine=TableEngine(lib.session_factory,lib.store,temporal_normalization=True)
    records=engine.records(versions);v=next(iter(records));r=records[v];t=r['tables'][0]
    p=parse_plan(dict(operation='lookup',table=t['id'],columns=['Amount (USD)'],filters=[{'column':'Date','op':'eq','value':'14 June 2025'}]))
    check_plan(p,'Amount on June 14, 2025 in Renamed.csv?',r,t,temporal_normalization=True)
    out=engine.execute(p,versions,figures=True)
    assert any(o.number=='123.40' for o in out.operands) and out.evidence_complete
    assert '2025-06-14' in str(records)
    with pytest.raises(Refusal):check_plan(p,'Amount on June 14, 2024?',r,t,temporal_normalization=True)

@pytest.mark.parametrize('kind',['difference','ratio'])
def test_real_physical_operands_keep_originals_and_normalized_provenance(lib,kind):
    _csv(lib,'MassA.csv',[['Month','Mass (kg)'],['June','1']]);_csv(lib,'MassB.csv',[['Month','Mass (g)'],['June','500']]);versions=lib.ingest()
    parts=[lib.engine.execute(lookup(_table(lib,versions,n),c),versions,figures=True) for n,c in [('MassA.csv','Mass (kg)'),('MassB.csv','Mass (g)')]]
    result=combine_results(kind,'difference ratio percent',parts,physical=True)
    assert result.value=={'difference':Decimal('.5'),'ratio':Decimal(2)}[kind]
    assert result.normalized_operands[1]['original_value']=='500' and result.normalized_operands[1]['normalized_value']=='0.500'
    assert all(x['operands'][0]['chunk_ids'] for x in result.normalized_operands)
    assert parts[1].operands[0].number=='500'

def test_second_equally_plausible_conflicting_table_is_not_chosen(lib):
    for n,v in [('A.csv','10'),('B.csv','20')]:_csv(lib,n,[['Month','Revenue (USD)'],['June',v]])
    versions=lib.ingest()
    class G:
        def generate(self,**kw):return json.dumps(lookup('T1','Revenue (USD)'))
    r=TableQuery(lib.engine,G(),period_binding=True,semantic_recovery=True).run('Revenue in June?',versions,[],named_version_ids=versions)
    assert r.status=='limitation' and r.record['refusal']['code']=='ambiguous_table'

def test_self_contained_measure_change_with_history_uses_new_source_measure(enabled):
    fx,svc,gw=enabled;gw.plan=lookup('T1','Revenue (USD)')
    q='What was June Revenue (USD) in Revenue-2025.csv?';prior=svc.ask(q,mode=QueryMode.FAST)
    gw.plan=lookup('T1','Cost (USD)')
    r=svc.ask('What was June Cost (USD) in Revenue-2025.csv?',mode=QueryMode.FAST,history=[ConversationTurn(question=q,answer=prior.answer)])
    assert not r.abstained and '90.30' in r.answer and len(gw.calls)==2


def test_changed_operation_with_history_is_replanned_not_taken_from_answer(enabled):
    fx,svc,gw=enabled;gw.plan=lookup('T1','Revenue (USD)')
    q='What was June Revenue (USD) in Revenue-2025.csv?';prior=svc.ask(q,mode=QueryMode.FAST)
    gw.plan={'operation':'sum','table':'T1','column':'Revenue (USD)'}
    r=svc.ask('What is the sum of Revenue (USD) in Revenue-2025.csv?',mode=QueryMode.FAST,history=[ConversationTurn(question=q,answer=prior.answer)])
    assert not r.abstained and '500.50' in r.answer and len(gw.calls)==2


def test_missing_operand_terminates_before_text_fallback(enabled):
    fx,svc,gw=enabled;gw.plan=lookup('T1','Revenue (USD)','July')
    r=svc.ask('What was July Revenue (USD) in Revenue-2025.csv?',mode=QueryMode.FAST)
    assert r.abstained and len(gw.calls)==1

def test_explicit_entity_change_with_actual_preceding_response(enabled):
    fx,svc,gw=enabled
    def order(value):return {'operation':'lookup','table':'T1','columns':['Amount (GBP)'],'filters':[{'column':'Order','op':'eq','value':value}]}
    gw.plan=order('O-1001');q='What Amount (GBP) belongs to O-1001 in orders.csv?'
    prior=svc.ask(q,mode=QueryMode.FAST);assert not prior.abstained
    gw.plan=order('O-1002')
    r=svc.ask('What Amount (GBP) belongs to O-1002 in orders.csv?',mode=QueryMode.FAST,history=[ConversationTurn(question=q,answer=prior.answer)])
    assert not r.abstained and '300.25' in r.answer and len(gw.calls)==2

@pytest.mark.parametrize('other_name,other_month,question',[
    ('B.csv','May','Revenue in June?'),('B-budget.csv','June','actual Revenue in June?')])
def test_other_period_or_classification_is_not_false_conflict(lib,other_name,other_month,question):
    _csv(lib,'A.csv',[['Month','Revenue (USD)'],['June','10']])
    _csv(lib,other_name,[['Month','Revenue (USD)'],[other_month,'20']]);versions=lib.ingest()
    class G:
        def generate(self,**kw):
            alias=re.search(r'(T\d+)[^\n]*A\.csv',kw['prompt'])[1]
            return json.dumps(lookup(alias,'Revenue (USD)'))
    r=TableQuery(lib.engine,G(),period_binding=True).run(question,versions,[],named_version_ids=versions)
    prose=plain(r.answer)  # citation markers hold random hex hashes that can contain "20" by chance
    assert r.status=='answered' and '10' in prose and '20' not in prose.split('Computed')[0]

try:
    from hypothesis import given,settings,strategies as st,HealthCheck
except ImportError:
    pass
else:
    @given(st.permutations([['May','10.10'],['June','20.20'],['July','30.10']]),st.booleans())
    @settings(max_examples=8,derandomize=True,database=None,deadline=None,suppress_health_check=[HealthCheck.function_scoped_fixture])
    def test_actual_engine_row_column_permutation_and_rename(lib,order,reverse):
        rows=[['Month','Revenue (USD)'],*order]
        if reverse:rows=[list(reversed(row)) for row in rows]
        name='Renamed.csv' if reverse else 'Original.csv'
        _csv(lib,name,rows);versions=lib.ingest()
        p={'operation':'sum','table':_table(lib,versions,name),'column':'Revenue (USD)'}
        result=lib.engine.execute(p,versions)
        assert Decimal(result.value)==Decimal('60.40')
        assert sum((Decimal(o.number) for o in result.operands),Decimal(0))==Decimal('60.40')
        assert all(o.chunk_ids for o in result.operands)

def test_temporal_engine_never_equates_entity_names_with_shared_month(lib):
    _csv(lib,'Entities.csv',[['Company','Revenue (USD)'],['May Services','10'],['May Investments','20']]);versions=lib.ingest()
    engine=TableEngine(lib.session_factory,lib.store,temporal_normalization=True)
    p={'operation':'lookup','table':_table(lib,versions,'Entities.csv'),'columns':['Revenue (USD)'],
       'filters':[{'column':'Company','op':'eq','value':'May Investments'}]}
    r=engine.execute(p,versions,figures=True)
    assert len(r.row_ids)==1 and r.operands[0].number=='20'

def test_percentage_points_and_relative_percentage_change_differ(lib):
    _csv(lib,'RatesA.csv',[['Month','Margin (%)'],['June','20%']]);_csv(lib,'RatesB.csv',[['Month','Margin (%)'],['June','30%']]);versions=lib.ingest()
    parts=[lib.engine.execute(lookup(_table(lib,versions,n),'Margin (%)'),versions,figures=True) for n in ['RatesA.csv','RatesB.csv']]
    points=combine_results('difference','difference',parts,physical=True)
    relative=combine_results('percent_change','percentage change',parts,physical=True)
    added=combine_results('sum','sum',parts,physical=True)
    assert points.value==Decimal(-10) and 'percentage points' in points.shown
    assert relative.value==Decimal(50) and '%' in relative.shown
    assert added.value is None and added.kind=='report' and added.notes

def test_short_exact_file_names_route_completely_and_preserve_physical_units(enabled):
    fx,svc,gw=enabled
    _write(fx.env.folder/'A.csv',[['Month','Mass (kg)'],['June','1']]);_write(fx.env.folder/'B.csv',[['Month','Mass (g)'],['June','500']]);fx.ingest()
    def plan(p):
        a=re.search(r'(T\d+)[^\n]*\bA\.csv',p)[1];b=re.search(r'(T\d+)[^\n]*\bB\.csv',p)[1]
        return {'operation':'combine','combine':'difference','parts':[lookup(a,'Mass (kg)'),lookup(b,'Mass (g)')]}
    gw.plan=plan
    r=svc.ask('What is the difference between June Mass in A.csv and June Mass in B.csv?',mode=QueryMode.FAST)
    assert not r.abstained and r.table_query['value']=='0.500' and 'kg' in r.answer
    assert len({c.source_display_name for c in r.citations})==2 and len(gw.calls)==1


@pytest.mark.parametrize('physical',[False,True])
@pytest.mark.parametrize('semantic,period',[(False,False),(False,True),(True,False),(True,True)])
@pytest.mark.parametrize('kind,head_a,value_a,head_b,value_b,allowed',[
    ('sum','Margin (%)','20%','Margin (%)','30%',False),
    ('ratio','Mass (kg)','1','Duration (s)','2',False),
    ('percent_of','Amount (USD)','1','Mass (kg)','2',False),
    ('difference','Mass (kg)','5','Mass (kg)','2',True),
    ('percent_change','Margin (%)','20%','Margin (%)','30%',True),
])
def test_p0_calculation_safety_across_flags(lib,physical,semantic,period,kind,head_a,value_a,head_b,value_b,allowed):
    _csv(lib,'First-2025.csv',[['Month',head_a],['June',value_a],['January to December','']])
    _csv(lib,'Second-2026.csv',[['Month',head_b],['June',value_b],['January to December','']])
    versions=lib.ingest()
    class Gateway:
        def generate(self,**kw):
            p=kw['prompt']
            a=re.search(r'(T\d+)[^\n]*First-2025\.csv',p)[1]
            b=re.search(r'(T\d+)[^\n]*Second-2026\.csv',p)[1]
            return json.dumps(dict(operation='combine',combine=kind,parts=[lookup(a,head_a),lookup(b,head_b)]))
    question={'sum':'sum of','ratio':'ratio of','percent_of':'first as a percentage of',
              'difference':'difference between','percent_change':'percentage change from'}[kind]
    question+=f' June {head_a} in First-2025.csv to June {head_b} in Second-2026.csv'
    outcome=TableQuery(lib.engine,Gateway(),combine=True,period_binding=period,semantic_recovery=semantic,
                       physical_units=physical,numeric_contract=True).run(question,versions,[],named_version_ids=versions)
    supported=allowed and (kind!='percent_change' or period)
    if supported:
        assert outcome.status=='answered',outcome.record
        assert Decimal(outcome.record['value'])==Decimal(50 if kind=='percent_change' else 3)
    else:
        assert outcome.record.get('value') is None
        assert 'Combined result (' not in (outcome.answer or '')


@pytest.mark.parametrize('physical',[False,True])
def test_p0_adapter_conversion_is_optional_but_incompatible_arithmetic_is_not(lib,physical):
    _csv(lib,'WeightsA.csv',[['Month','Mass (kg)'],['June','1']])
    _csv(lib,'WeightsB.csv',[['Month','Mass (g)'],['June','500']]);versions=lib.ingest()
    parts=[lib.engine.execute(lookup(_table(lib,versions,n),c),versions,figures=True)
           for n,c in [('WeightsA.csv','Mass (kg)'),('WeightsB.csv','Mass (g)')]]
    r=combine_results('difference','difference',parts,physical=physical)
    assert (r.value==Decimal('.5')) if physical else (r.value is None and r.kind=='report')


def test_p0_supported_percentage_average_is_preserved(lib):
    _csv(lib,'Margins.csv',[['Month','Margin (%)'],['May','20%'],['June','30%']]);versions=lib.ingest()
    result=lib.engine.execute(dict(operation='average',table=_table(lib,versions,'Margins.csv'),column='Margin (%)'),versions)
    assert Decimal(result.value)==Decimal(25) and result.unit=='%'


def test_p0_numeric_year_filter_does_not_require_year_as_output(enabled):
    fx,svc,gw=enabled
    _write(fx.env.folder/'Periods.csv',[
        ['Year','Revenue (USD)'],['2025','10'],['2024','20']]);fx.ingest()
    gw.plan=dict(operation='sum',table='T1',column='Revenue (USD)',
                 filters=[dict(column='Year',op='eq',value='2025')])
    r=svc.ask('What is the sum of Revenue (USD) for Year 2025 in Periods.csv?',mode=QueryMode.FAST)
    assert not r.abstained and r.table_query['result']=='10' and r.citations


@pytest.mark.parametrize('physical',[False,True])
def test_n2_percent_of_requires_proven_part_whole_evidence(lib,physical):
    _csv(lib,'Shares.csv',[['Month','Amount (USD)'],['May','20'],['June','80']]);versions=lib.ingest()
    table=_table(lib,versions,'Shares.csv')
    part=lib.engine.execute(lookup(table,'Amount (USD)','May'),versions,figures=True)
    whole=lib.engine.execute(dict(operation='sum',table=table,column='Amount (USD)'),versions,figures=True)
    result=combine_results('percent_of','May Amount as a percentage of total Amount',[part,whole],physical=physical)
    assert result.value==Decimal(20) and result.shown=='20.00%'
    assert all(o.chunk_ids for r in result.parts for o in r.operands)
    class Gateway:
        def generate(self,**kw):
            return json.dumps(dict(operation='combine',combine='percent_of',parts=[
                lookup('T1','Amount (USD)','May'),dict(operation='sum',table='T1',column='Amount (USD)')]))
    routed=TableQuery(lib.engine,Gateway(),combine=True,period_binding=True,physical_units=physical).run(
        'What percentage of total Amount (USD) in Shares.csv comes from May?',versions,[],named_version_ids=versions)
    assert routed.status=='answered' and Decimal(routed.record['value'])==Decimal(20),routed.record
    unrelated=lib.engine.execute(lookup(table,'Amount (USD)','June'),versions,figures=True)
    refused=combine_results('percent_of','May Amount as a percentage of June Amount',[part,unrelated],physical=physical)
    assert refused.value is None and 'part-to-whole' in ' '.join(refused.notes)


@pytest.mark.parametrize('physical',[False,True])
@pytest.mark.parametrize('kind,first,second',[
    ('sum','USD','kWh'),('difference','USD','kWh'),('percent_of','kg','USD'),
    ('ratio','USD','count'),('ratio','m','s'),('ratio','kWh','USD')])
def test_n2_compound_ratio_and_incompatible_percent_are_never_unitless_answers(lib,physical,kind,first,second):
    from docket.intelligence.tables.answer import render_combined
    _csv(lib,'First.csv',[['Month',f'Value ({first})'],['June','20']])
    _csv(lib,'Second.csv',[['Month',f'Value ({second})'],['June','4']]);versions=lib.ingest()
    parts=[lib.engine.execute(lookup(_table(lib,versions,n),f'Value ({u})'),versions,figures=True)
           for n,u in [('First.csv',first),('Second.csv',second)]]
    # A typed count has a trusted count unit regardless of adapter settings.
    if second=='count':
        parts[1]=lib.engine.execute(dict(operation='count',table=_table(lib,versions,'Second.csv')),versions)
    result=combine_results(kind,'explicit ratio percent difference sum of',parts,physical=physical)
    assert result.value is None and result.kind=='report'
    assert 'Combined result (' not in render_combined(result)
    assert all(e.evidence_version_id in versions for r in result.parts for e in r.evidence)
