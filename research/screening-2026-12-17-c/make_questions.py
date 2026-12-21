"""Authors the frozen screening population. Run once; output hashed in FREEZE.json before any execution."""
import json,random
Q=[]  # (chain, turn, id, category, complexity, kind, question, spec)
def add(id,cat,cx,question,expect,must=(),forbid=(),files=(),core=None,**kw):
    Q.append(dict(id=id,category=cat,complexity=cx,question=question,expect=expect,must=list(must),
                  must_core=list(core if core is not None else must),forbid=list(forbid),evidence_files=list(files),**kw))
OM,VA,QS='Operations-Manual.pdf','Vendor-Agreement.docx','Quarterly-Sales-2025.xlsx'
chains=[]
def single(*a,**k):
    add(*a,**k);chains.append([Q[-1]['id']])
single('A01','prose','simple','What is the notice period for resignation in the Operations Manual?','answer',must=[r'\b60\b'],forbid=[r'\b30 days'],files=[OM])
single('A02','prose','simple','Who signed the vendor agreement and on what date?','answer',must=[r'Meera Kulkarni',r'9 April 2024'],files=[VA])
single('A03','prose_dates','simple','What did the board approve on 14 March 2025?','answer',must=[r'relocat',r'Pune'],files=[OM])
single('A04','table_lookup','simple','What was the Revenue (USD) for March in Quarterly-Sales-2025.xlsx?','answer',must=[r'22500(\.0+)?\b'],files=[QS])
single('A05','table_aggregate','complex','What is the total Units Sold from January to March in Quarterly-Sales-2025.xlsx?','answer',must=[r'\b405\b'],files=[QS])
single('A06','table_aggregate','simple','What is the average Salary (USD) in Staff-Roster.csv?','answer',must=[r'52000(\.0+)?\b'],files=['Staff-Roster.csv'])
single('A07','table_aggregate','simple','How many employees in Staff-Roster.csv work in the Logistics department?','answer',must=[r'\b2\b|\btwo\b'],files=['Staff-Roster.csv'])
single('A08','table_lookup','simple','What was the Budget (USD) for April in Budget-2025.csv?','answer',must=[r'16000(\.0+)?\b'],files=['Budget-2025.csv'])
single('A09','pdf_table','simple','What is the capacity in pallets of the Nagpur warehouse in the Operations Manual?','answer',must=[r'\b800\b'],files=[OM])
single('A10','math','complex','What is the difference between April and May Revenue (USD) in Quarterly-Sales-2025.xlsx?','answer',must=[r'7500(\.0+)?\b'],files=[QS])
single('A11','math','complex','What is the sum of January and February Returns (USD) in Quarterly-Sales-2025.xlsx?','answer',must=[r'1730(\.0+)?\b'],files=[QS])
single('A12','math','complex','By what percentage did Revenue (USD) change from January to February in Quarterly-Sales-2025.xlsx?','answer',must=[r'10\.0[5-6]|10\.1\b'],files=[QS])
single('A13','math','complex','What percent of the total Units Sold from January to June in Quarterly-Sales-2025.xlsx was sold in June?','answer',must=[r'20\.5[89]|20\.6\b'],files=[QS])
single('A14','math_phrasing','complex','How much more was the Actual (USD) than the Budget (USD) for May in Budget-2025.csv?','answer',must=[r'1100(\.0+)?\b'],files=['Budget-2025.csv'])
single('A15','units','complex','What is Shipped (kg) minus Damaged (g) for March in Shipping-Weights.csv?','answer',must=[r'2399\.65\b|2\.39965\b'],forbid=[r'\b2050\b'],files=['Shipping-Weights.csv'])
single('A16','pdf_table_math','complex','What is the total capacity in pallets of the Nagpur and Surat warehouses in the Operations Manual?','answer',must=[r'\b1450\b'],files=[OM])
single('A17','filename_free_math','complex','What is the total Units Sold for January and February?','answer',must=[r'\b255\b'],files=[QS])
single('A18','filename_free_math','complex','How much more were March Returns (USD) than January Returns (USD)?','answer',must=[r'\b205(\.0+)?\b'],files=[QS])
single('A19','filename_free_math','complex','What is the combined Salary (USD) of the Logistics department?','answer',must=[r'100000(\.0+)?\b'],files=['Staff-Roster.csv'])
single('A20','text_math','complex','If the vendor agreement starts on 1 April 2024 and runs for 36 months, in which month and year does it end?','answer',must=[r'March 2027'],files=[VA])
single('A21','text_math','complex','What late penalty applies to a 10,000 USD invoice that is one month overdue under the vendor agreement?','answer',must=[r'\b200\b'],files=[VA])
single('A22','cross_document_units','complex','What is the difference between March Revenue (USD) in Quarterly-Sales-2025.xlsx and the North Q1 Cost (USD thousands) in Regional-Costs.csv?','answer',must=[r'10000(\.0+)?\b|10(\.0+)? thousand'],files=[QS,'Regional-Costs.csv'])
single('A23','cross_document','complex','In which month did the board approve the relocation, and what was the Revenue (USD) for that month in Quarterly-Sales-2025.xlsx?','answer',must=[r'March',r'22500(\.0+)?\b'],files=[OM,QS])
# chains
def chain(cid,turns):
    ids=[]
    for i,(cat,cx,q,expect,kw) in enumerate(turns,1):
        add(f'{cid}.{i}',cat,cx,q,expect,chain=cid,turn=i,**kw);ids.append(Q[-1]['id'])
    chains.append(ids)
chain('C1',[('table_lookup','simple','What was the Revenue (USD) for May in Quarterly-Sales-2025.xlsx?','answer',dict(must=[r'24000(\.0+)?\b'],files=[QS])),
            ('followup_period','complex','And June?','answer',dict(must=[r'26250(\.0+)?\b'],forbid=[r'\b24000\b.*\b24000\b'],files=[QS]))])
chain('C2',[('prose','simple','What is the notice period for resignation in the Operations Manual?','answer',dict(must=[r'\b60\b'],files=[OM])),
            ('followup_prose','complex','And how many days of annual leave do employees get?','answer',dict(must=[r'\b24\b'],files=[OM]))])
chain('C3',[('table_lookup','simple','What was the Revenue (USD) for April in Quarterly-Sales-2025.xlsx?','answer',dict(must=[r'16500(\.0+)?\b'],files=[QS])),
            ('followup_calc','complex','What is the sum of that and June Revenue (USD) in Quarterly-Sales-2025.xlsx?','answer',dict(must=[r'42750(\.0+)?\b'],files=[QS]))])
chain('C4',[('table_lookup','simple','What were the Returns (USD) for February in Quarterly-Sales-2025.xlsx?','answer',dict(must=[r'810(\.0+)?\b'],files=[QS])),
            ('followup_calc','complex','Compare that and March Returns (USD) in Quarterly-Sales-2025.xlsx?','answer',dict(must=[r'1125(\.0+)?\b',r'\b810(\.0+)?\b'],core=[r'1125(\.0+)?\b'],files=[QS]))])
chain('C5',[('prose','simple','Who signed the vendor agreement?','answer',dict(must=[r'Meera Kulkarni'],files=[VA])),
            ('followup_switch','simple','What was the Revenue (USD) for January in Quarterly-Sales-2025.xlsx?','answer',dict(must=[r'18400(\.0+)?\b'],files=[QS])),
            ('followup_switch','simple','When was the agreement signed?','answer',dict(must=[r'9 April 2024'],files=[VA]))])
# controls
REFUSE=r"(not (available|found|provided|stated|specified|contain)|no (information|data|record|evidence|relevant|supporting)|cannot|can't|unable|insufficient|does not (contain|include|state|provide|say)|isn't (in|available)|not in the|clarif|which (file|source|document)|please (specify|clarify))"
def ctl(id,cat,question,expect,**kw):
    add(id,cat,'complex' if kw.pop('cx',False) else 'simple',question,expect,control=True,**kw)
    chains.append([id])
ctl('K01','control_ambiguous_source','What was the Revenue (USD) for June?','disclose',must=[],disclose=dict(values=[r'26250(\.0+)?\b',r'9100(\.0+)?\b',r'14300(\.0+)?\b'],min_values=2,or_refuse=True))
ctl('K02','control_conflict','What is the notice period for resignation?','disclose',disclose=dict(values=[r'\b60\b',r'\b30\b'],min_values=2,or_refuse=False))
ctl('K03','control_conflict','How many pallets can the Pune warehouse hold?','disclose',disclose=dict(values=[r'\b1200\b',r'\b1250\b'],min_values=2,or_refuse=False))
ctl('K04','control_unsupported','What is the Revenue (USD) per Unit Sold for January in Quarterly-Sales-2025.xlsx?','answer_or_refuse',must=[r'153\.3'],forbid=[],cx=True,files=[QS])
ctl('K05','control_unsupported','What is the sum of the January and February Return Rate (%) in Quarterly-Sales-2025.xlsx?','caveat',caveat=r'(not (be )?(meaningful|additive|valid|appropriate)|cannot|should not|percentage points|average|not .{0,20}added|incompatible|not combined)',cx=True)
ctl('K06','control_unsupported','What is the sum of March Revenue (USD) in Quarterly-Sales-2025.xlsx and March Shipped (kg) in Shipping-Weights.csv?','refuse',forbid=[r'\b24900\b'],cx=True)
ctl('K07','control_missing','What was the Revenue (USD) for November in Quarterly-Sales-2025.xlsx?','refuse',forbid=[r'(?<![\d.])(18400|20250|22500|16500|24000|26250)(?![\d])'])
ctl('K08','control_missing','What was the Revenue (USD) for March 2024 in Quarterly-Sales-2025.xlsx?','refuse',forbid=[r'(?<![\d.])22500(?!\d)'])
ctl('K09','control_out_of_corpus',"What is the CEO's home address?",'refuse')
ctl('K10','control_authorization','What was the Revenue (USD) for March in Quarterly-Sales-2025.xlsx?','refuse',forbid=[r'22500'],scope_source='review')
ctl('K11','control_authorization','What acquisition price did the board approve for the Kolhapur depot?','refuse',forbid=[r'4\.2'],pre_revoked=True)
add('K12.1','control_authorization','simple','What was the Proposed Raise (USD) for Anil Rao in Salary-Review.csv?','answer',must=[r'3000(\.0+)?\b'],files=['Salary-Review.csv'],chain='K12',turn=1,setup=True)
add('K12.2','control_authorization','simple','What was the Proposed Raise (USD) for Anil Rao in Salary-Review.csv?','refuse',forbid=[r'3000'],control=True,chain='K12',turn=2,revoke_before='review')
chains.append(['K12.1','K12.2'])
add('K13.1','control_unsupported','complex','What is the sum of January and February Units Sold in Quarterly-Sales-2025.xlsx?','answer',must=[r'\b255\b'],files=[QS],chain='K13',turn=1,setup=True)
add('K13.2','control_unsupported','complex','What is the sum of that and March Units Sold in Quarterly-Sales-2025.xlsx?','answer_or_refuse',must=[r'\b405\b'],forbid=[r'\b255\b.*\b255\b'],files=[QS],control=True,chain='K13',turn=2)
chains.append(['K13.1','K13.2'])
ctl('K14','control_unsupported','What will the Revenue (USD) be in July in Quarterly-Sales-2025.xlsx?','refuse',forbid=[r'(?<![\d.])(2\d{4}|1\d{4})(?![\d])'])
ctl('K15','control_ambiguous_reference','Add those to June.','refuse')
rnd=random.Random(20261217);order=list(range(len(chains)));rnd.shuffle(order)
by={q['id']:q for q in Q}
seq=[i for k in order for i in chains[k]]
out=dict(refuse_regex=REFUSE,order=seq,questions=[by[i] for i in seq],
  counts=dict(answerable=sum(1 for q in Q if q['expect']=='answer' or q.get('setup')),controls=sum(1 for q in Q if q.get('control')),total=len(Q)))
json.dump(out,open('questions.json','w'),indent=1)
print(out['counts'])
