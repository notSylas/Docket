"""Run only the reviewed pure graph function via AST; never import OmniTQA's model loaders."""
import ast,json,typing,logging
from pathlib import Path
import networkx as nx
R=Path(__file__).resolve().parent
src=R/'sources/megagonlabs__OmniTQA/src/utils.py'
tree=ast.parse(src.read_text())
node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='get_topological_order')
ns=dict(nx=nx,logger=logging.getLogger('graph_probe'),List=typing.List,Dict=typing.Dict,Any=typing.Any)
exec(compile(ast.Module(body=[node],type_ignores=[]),str(src),'exec'),ns)
fn=ns['get_topological_order']

def validated_order(steps):
    ids=[s['id'] for s in steps]
    if len(set(ids))!=len(ids):raise ValueError('duplicate step')
    if any(p not in ids for s in steps for p in s['parent']):raise ValueError('missing dependency')
    if any(s['id'] in s['parent'] for s in steps):raise ValueError('self dependency')
    return fn(steps)

if __name__=='__main__':
    cases={
      'reversed':[{'id':'b','parent':['a']},{'id':'a','parent':[]}],
      'cycle':[{'id':'a','parent':['b']},{'id':'b','parent':['a']}],
      'missing':[{'id':'a','parent':['missing']}],
      'duplicate':[{'id':'a','parent':[]},{'id':'a','parent':[]}],
    }
    results=[]
    for k,steps in cases.items():
        for name,f in [('upstream',fn),('strict_adapter',validated_order)]:
            try:r=[s['id'] for s in f(steps)];status='accepted'
            except Exception as e:r=str(e);status='refused'
            results.append(dict(case=k,arm=name,status=status,result=r))
    (R/'results/graph-probe.json').write_text(json.dumps(results,indent=2));print(json.dumps(results,indent=2))
