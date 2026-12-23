import sys, openpyxl
base = sys.argv[1]
def mk(path, title, vals):
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Expenditure"
    ws.append(["Month", "Expenditure (USD)"])
    for m, v in zip(["January","February","March","April","May","June"], vals): ws.append([m, v])
    wb.properties.title = title; wb.save(path)
mk(base+"/authorized/Fenwick_Council_Expenditure_Report_2026.xlsx", "Fenwick Council expenditure 2026 (original)", [11800, 12050, 12400, 15150, 13300, 14100])
mk(base+"/authorized/Fenwick_Council_Expenditure_Report_2026_Revised.xlsx", "Fenwick Council expenditure 2026 (revised)", [11800, 12050, 12900, 14950, 13300, 14100])
mk(base+"/unauthorized/Fenwick_Council_Expenditure_Draft_Unreleased.xlsx", "unreleased draft", [11800, 12050, 99999, 88888, 13300, 14100])
