"""Deterministic source-routing diagnosis on the adapter scratch library."""
import os,json
from pathlib import Path
from budget import instrument
instrument()
R=Path(__file__).resolve().parent;repo=R.parents[1]
for k,v in json.loads((R/'results/runtime.json').read_text()).items():os.environ[k]=v
from docket.interfaces.cli.context import AppContext
from docket.interfaces.cli.interactive.session import _default_factory
from docket.services.query.classifier import QueryMode
c=AppContext();svc=_default_factory(c,c.vector_writer.table)
questions=['What is the difference between June Mass in MassA.csv and June Mass in MassB.csv?',
           'Compare "MassA.csv" and "MassB.csv" for June.',
           'What is the difference between June Mass (kg) from MassA.csv and June Mass (g) from MassB.csv?']
rows=[]
for q in questions:
    sig=svc._query_signals(q,None,None);p=svc._unified_plan(q,QueryMode.FAST,True,None)
    rows.append(dict(question=q,signals=str(sig),route=p.record(),documents=p.documents))
(R/'results/adapter-routing-diagnosis.json').write_text(json.dumps(rows,indent=2));print(json.dumps(rows,indent=2))
