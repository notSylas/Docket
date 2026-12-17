"""OmniTQA-inspired bounded DAG planner; execution reuses all Docket checks.
No upstream model loader, SQL, new weights, generated Python or oracle operands.
"""
import json
from pathlib import Path
from graph_probe import validated_order
from docket.services.tables.query import TableQuery
from docket.prompts.query import TABLE_PLAN_SYSTEM_PROMPT,table_plan_prompt
from docket.services.tables.errors import Refusal


def compile_graph(graph):
    if set(graph)!={'steps','output'} or not 1<=len(graph['steps'])<=4:raise ValueError('bad graph envelope')
    steps=validated_order(graph['steps']);ids={s['id'] for s in steps}
    if graph['output'] not in ids:raise ValueError('missing output')
    compiled={};ancestors={}
    for s in steps:
        if set(s)!={'id','parent','operator','arguments'}:raise ValueError('unexpected node fields')
        if s['operator']=='BindOperand':
            if s['parent']:raise ValueError('binding cannot depend on computed results')
            p=s['arguments']
            if not isinstance(p,dict) or p.get('operation') in ('none','combine'):raise ValueError('bad operand plan')
            compiled[s['id']]=p
        elif s['operator']=='Calculate':
            if set(s['arguments'])!={'combine'} or not 2<=len(s['parent'])<=3:raise ValueError('bad calculation')
            ps=[compiled[i] for i in s['parent']]
            if any(p.get('operation')=='combine' for p in ps):raise ValueError('nested calculation unsupported')
            compiled[s['id']]={'operation':'combine','combine':s['arguments']['combine'],'parts':ps}
        else:raise ValueError('unknown operator')
        ancestors[s['id']]={s['id']}|set().union(*(ancestors[p] for p in s['parent']))
    if ancestors[graph['output']]!=ids:raise ValueError('orphan request component')
    return compiled[graph['output']]

class OperatorQuery(TableQuery):
    def _plan_call(self,question,candidates):
        # Same complete source table views as Docket; original question is authoritative.
        from docket.services.tables.query import describe
        views=[describe(f'T{n}',record,table,question) for n,(_v,record,table) in enumerate(candidates,1)]
        prompt=table_plan_prompt(question,views)
        instruction='''Return one JSON object with keys steps and output. steps has 1 to 4 nodes, each with exactly id, parent (list of prior node IDs), operator, arguments. BindOperand nodes have no parents and arguments is one ordinary Docket table operation plan using the offered T labels. Calculate nodes have 2 to 3 parents and arguments has only combine, using difference, ratio, percent_of, compare, report, sum, or percent_change. output names the final node. Every node must contribute to output. Preserve every component of the ORIGINAL question. Do not invent evidence, values, answers or units. No SQL or code. If no supported complete plan exists return {"operation":"none"}.'''
        raw=self._gateway.generate(system=TABLE_PLAN_SYSTEM_PROMPT+'\n'+instruction,prompt=prompt,format='json',think=False,options={'temperature':0,'num_predict':900,'num_ctx':8192})
        self.last_graph=raw
        try:
            g=json.loads(raw)
            if g=={'operation':'none'}:return raw
            return json.dumps(compile_graph(g))
        except Exception as e:
            raise Refusal('invalid_plan','operator graph rejected: '+str(e)) from e
