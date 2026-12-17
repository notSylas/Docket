import pytest
from operators import compile_graph
from hypothesis import given,strategies as st,settings

PLAN={'operation':'sum','table':'T1','column':'Revenue'}
def bind(id='a'):return dict(id=id,parent=[],operator='BindOperand',arguments=PLAN)
def test_original_plan_retained():assert compile_graph({'steps':[bind()],'output':'a'})==PLAN
@pytest.mark.parametrize('steps,output',[
 ([bind(),bind()],'a'),([dict(bind(),parent=['missing'])],'a'),([bind(),bind('b')],'a'),
 ([dict(bind(),operator='ExecutePython')],'a'),([dict(bind(),parent=['a'])],'a'),([bind()],'missing')])
def test_unsafe_graph_refused(steps,output):
    with pytest.raises(ValueError):compile_graph(dict(steps=steps,output=output))
@given(st.permutations(['a','b','calc']))
@settings(derandomize=True,database=None)
def test_dependency_permutation(order):
    nodes={'a':bind(),'b':dict(bind('b'),arguments={**PLAN,'table':'T2'}),'calc':dict(id='calc',parent=['a','b'],operator='Calculate',arguments={'combine':'difference'})}
    p=compile_graph({'steps':[nodes[x] for x in order],'output':'calc'})
    assert p['operation']=='combine' and [x['table'] for x in p['parts']]==['T1','T2']
