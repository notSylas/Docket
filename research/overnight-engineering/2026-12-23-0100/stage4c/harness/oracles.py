"""Hand-written, hand-verified plans: what a correct planner must say for each question, in the plan vocabulary Docket has."""
K="Kestrel_Solar_Output.csv"; M24="Meridian_Sales_2024.csv"; M23="Meridian_Sales_2023.csv"; PC="Port_Calder_Container_Throughput.csv"
MV="Mercy_Valley_Ward_Statistics_2025.xlsx"; SK="Sakura_Institute_Project_Mirai_Budget.pdf"; AE="Aerolite_Annual_Report_2025.docx"; LK="Larkspur_Summit_Budget_Memo.docx"
f=lambda c,v,op="eq": {"column":c,"op":op,"value":v}
fin=lambda c,vs: {"column":c,"op":"in","values":vs}
months=[f"2025-{m:02d}" for m in range(1,13)]
ORACLE={
 "a018": dict(file=K, operation="lookup", filters=[f("Site","Dunmore Flats"),f("Period","2025-06")], columns=["Energy_MWh"]),
 "a019": dict(file=K, operation="max", column="Capacity_factor_pct", filters=[f("Period","2025-08")]),
 "a038": dict(file=K, operation="sum", column="Energy_MWh", filters=[f("Site","Salt Pan"),fin("Period",months)]),
 "a049": dict(file=M24, operation="sum", column="Revenue (USD)", filters=[f("Region","Americas"),fin("Quarter",["Q1","Q2"])]),
 "a058": dict(file=M24, operation="sum", column="Revenue (USD)", filters=[]),
 "a059": dict(operation="combine", combine="percent_change", parts=[dict(file=M23,operation="sum",column="Revenue (USD)",filters=[]),dict(file=M24,operation="sum",column="Revenue (USD)",filters=[])]),
 "a072": dict(operation="combine", combine="percent_change", parts=[dict(file=PC,operation="sum",column="TEU",filters=[f("Year","2024")]),dict(file=PC,operation="sum",column="TEU",filters=[f("Year","2025")])]),
 "a075": dict(operation="combine", combine="difference", parts=[dict(file=MV,operation="sum",column="Q4 (Oct-Dec)",filters=[f("Ward","All wards","ne")]),dict(file=MV,operation="sum",column="Q1 (Jan-Mar)",filters=[f("Ward","All wards","ne")])]),
 "a085": dict(file=AE, table_index=1, operation="sum", column="Passengers 2025", filters=[fin("Region",["Europe","Asia-Pacific"])]),
 # No plan in the vocabulary expresses these; see the matrix for why.
 "a053": None,  # prose multi-document: no table plan exists
 "a097": dict(file=LK, operation="lookup", filters=[f("Item","Total")], columns=["Approved budget"]),
 "a073": dict(file=K, operation="group", group_by="Period", aggregate="sum", column="Energy_MWh", pick="max", filters=[]),
 "a078": dict(file=SK, operation="columns_sum", columns=["Year 1","Year 2","Year 3"], filters=[])  # INT-03: header recovered,
}
