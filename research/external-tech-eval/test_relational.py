from decimal import Decimal as D
import pytest
from hypothesis import given,strategies as st,settings
from relational import Cell,Relational

def cells():
    return [Cell(f'{v}{p}{m}',v,g,p,m,D(n),'USD',(f'chunk-{v}-{p}',)) for v,g,p,m,n in [
        ('v1','A',1,'revenue','10.10'),('v1','A',2,'revenue','20.20'),('v2','B',1,'revenue','30.30'),('v2','B',2,'revenue','40.40'),
        ('v1','A',1,'cost','5.05'),('v1','A',2,'cost','10.10'),('v2','B',1,'cost','15.15'),('v2','B',2,'cost','20.20')]]

@pytest.fixture
def db():
    d=Relational(cells(),{'v1','v2'});yield d;d.close()

def test_grouped(db):
    r=db.aggregate('revenue',group=True)
    assert [x['value'] for x in r]==[D('30.30'),D('70.70')]
    assert all(len(x['ids'])==2 for x in r)

def test_period_over_period(db):
    r=db.aggregate('revenue',period=True)
    assert r[1]['value']-r[0]['value']==D('20.20')
    assert len(set(r[0]['ids']+r[1]['ids']))==4

def test_conditional(db): assert db.aggregate('revenue',selected_group='A')[0]['value']==D('30.30')
def test_multi_table(db):
    a=db.aggregate('revenue',versions=['v1'])[0];b=db.aggregate('revenue',versions=['v2'])[0]
    assert b['value']-a['value']==D('40.40')
def test_ratio(db): assert db.ratio('cost','revenue')['value']==D('.5')
def test_multistage(db):
    revenue=db.aggregate('revenue')[0];cost=db.aggregate('cost')[0]
    assert (revenue['value']-cost['value'])/revenue['value']==D('.5')

@pytest.mark.parametrize('sql',[
    "SELECT * FROM read_csv('/etc/passwd')", "COPY cells TO '/tmp/docket-external-should-not-exist.csv'", "INSTALL httpfs", "LOAD httpfs", "ATTACH '/tmp/anything.db' AS x", "SET enable_external_access=true", "SELECT * FROM secret", "SELECT * FROM read_csv('https://example.com/a.csv')"])
def test_defense_in_depth_blocks_external_access(db,sql):
    # Direct connection only in adversarial tests; production prototype exposes no SQL API.
    with pytest.raises(Exception):db.db.execute(sql)

@pytest.mark.parametrize('kind',['unauthorized','missing','subtotal','duplicate','grain','unit','precision'])
def test_bad_inputs_rejected(kind):
    from dataclasses import replace
    c=cells()[0]; other=cells()[1]
    rows={'unauthorized':[replace(c,version='secret')],'missing':[replace(c,chunks=())],'subtotal':[replace(c,leaf=False)],'duplicate':[c,c], 'grain':[c,replace(c,id='other')], 'unit':[replace(c,unit='')], 'precision':[replace(c,value=D('0.0000001'))]}[kind]
    with pytest.raises(ValueError):Relational(rows,{'v1','v2'})

@given(st.lists(st.integers(-100000,100000),min_size=1,max_size=30))
@settings(max_examples=50,deadline=None,derandomize=True,database=None)
def test_decimal_reference_and_order_invariance(values):
    cs=[Cell(str(i),'v','A',i,'m',D(n)/100,'USD',(str(i),)) for i,n in enumerate(values)]
    expected=sum((D(n)/100 for n in values),D(0))
    for order in [cs,cs[::-1]]:
        db=Relational(order,{'v'})
        try:
            r=db.aggregate('m')[0]
            assert r['value']==expected
            assert set(r['ids'])=={c.id for c in cs}
        finally:db.close()
