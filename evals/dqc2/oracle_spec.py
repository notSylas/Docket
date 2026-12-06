"""Hand-built oracle plans for the 27 executed diagnostic questions (no model produced anything here).

Each entry:
  src        [(document, literal figure)]  every operand figure, checked against the ORIGINAL source file
  derived    arithmetic recomputed in Python from the verified operands
  expressible  "yes" | "partial" | "no" -- can the closed operation set (plan.py) state the whole request, judged by hand
  runs       planner outputs (one per attempt) injected into TableQuery.run; table selectors replace "T<n>" aliases;
             "~prefix" names are authoring shorthand for the unique stored column/value starting with the prefix
             (the stored name is what is sent, as a planner copying the listing would send it).
Text-path questions (answers live in prose) have no plan: expressible "n/a".
"""


def T(file, sheet=None, cols=(), rows=None):
    sel = {"file": file, "cols": list(cols)}
    if sheet is not None:
        sel["sheet"] = sheet
    if rows:
        sel["rows"] = rows
    return sel


def eq(column, value):
    return {"column": column, "op": "eq", "value": value}


def lookup(table, filters, columns):
    return {"operation": "lookup", "table": table, "filters": filters, "columns": columns}


def agg(op, table, column, filters):
    return {"operation": op, "table": table, "column": column, "filters": filters}


def rowagg(op, table, filters, columns):
    return {"operation": op, "table": table, "filters": filters, "columns": columns}


def side(filters, column):
    return {"filters": filters, "column": column}


def pair(op, table, left, right):
    return {"operation": op, "table": table, "left": left, "right": right}


def combine(kind, *parts):
    return {"operation": "combine", "combine": kind, "parts": list(parts)}


OPM = "opm_general_schedule_salary_table_2025.pdf"
OPM_T = T("opm_general_schedule_salary_table_2025", cols=["Grade", "Step 10"])
WIKI = "wiki_education_foundation_audited_financials_fy2023_24.pdf"
TRE = "treasury_monthly_treasury_statement_fy2024_sep.pdf"
G17 = "fed_g17_industrial_production.pdf"
NSF = "nsf_ncses_doctorate_recipients_1958_2022.xlsx"
CDC = "cdc_nchs_leading_causes_of_death_us_states_sample.csv"
USDA = "usda_ers_farm_sector_financial_indicators_2019_2026f.xlsx"
ONS = "ons_cpi_detailed_reference_tables.xlsx"
NASA = "nasa_giss_gistemp_global_monthly_anomalies.csv"
NOAA = "noaa_ncei_global_land_ocean_temperature_departures.csv"
FSU = "fsu_pocket_fact_book_2023_24.pdf"
NCES324 = "nces_digest_t324_10_doctors_degrees_by_field_1970_2022.xlsx"
G19 = "fed_g19_consumer_credit.pdf"
CENSUS = "census_state_local_govt_finances_2022.xlsx"
IRSSOI = "irs_soi_table_1_1_agi_2023.xlsx"
IRS23 = "irs_rev_proc_2023_34_inflation_adjustments_2024.pdf"
IRS24 = "irs_rev_proc_2024_40_inflation_adjustments_2025.pdf"
WMF24 = "wikimedia_foundation_audited_financial_statements_fy2023_24.pdf"
WMF25 = "wikimedia_foundation_audit_report_fy2024_25.pdf"
NCES304 = "nces_digest_t304_10_fall_enrollment_by_state_1970_2022.xlsx"
NSFC = "nsf_ncses_doctorates_by_field_and_carnegie_2012_2022.xlsx"

SPEC = {
    # ---------------------------------------------------------------- PDF tables
    "p11": {
        "src": [[OPM, "90,025"], [OPM, "117,034"], [OPM, "3,001"]],
        "derived": [{"expr": "117034-90025", "value": 27009}],
        "expressible": "yes",
        "expressible_note": "difference of two cells of one row + a lookup of a third; table has one row per grade",
        "runs": [
            {"label": "lookup 3 columns", "plan": lookup(OPM_T, [eq("Grade", "13")], ["Step 1", "Step 10", "~WITHIN"])},
            {"label": "difference step10-step1", "plan": pair("difference", OPM_T, side([eq("Grade", "13")], "Step 10"), side([eq("Grade", "13")], "Step 1"))},
            {"label": "combine report [difference, within-grade]", "plan": combine(
                "report",
                pair("difference", OPM_T, side([eq("Grade", "13")], "Step 10"), side([eq("Grade", "13")], "Step 1")),
                lookup(OPM_T, [eq("Grade", "13")], ["~WITHIN"]))},
        ],
    },
    "p16": {
        "src": [[WIKI, "3,471,414"], [WIKI, "2,609,609"], [WIKI, "861,805"]],
        "expressible": "yes", "expressible_note": "one row, three columns",
        "runs": [{"label": "lookup 3 columns", "plan": lookup(
            T("wiki_education_foundation_audited_financials_fy2023_24", cols=["2024 / Total"], rows=[10, 15]),
            [eq("Column 1", "Total revenue and support")],
            ["~2024 / Total", "~2024 / Without", "~2024 / With Donor"])}],
    },
    "p07": {
        "src": [[TRE, "527,620"], [TRE, "463,357"], [TRE, "64,263"]],
        "expressible": "yes", "expressible_note": "one row (Period=September), three columns; the deficit/surplus sign meaning is stated in prose, not in the table",
        "runs": [{"label": "lookup 3 columns", "plan": lookup(
            T("treasury_monthly_treasury_statement_fy2024_sep", cols=["Period", "Receipts", "Outlays", "Deficit/Surplus"]),
            [eq("Period", "FY 2024 / September")], ["Receipts", "Outlays", "~Deficit/Surplus"])}],
    },
    "p08": {
        "src": [[TRE, "2,725,493"], [TRE, "299,426"], [TRE, "2,426,067"]],
        "expressible": "yes", "expressible_note": "one row, three columns under a two-level heading",
        "runs": [{"label": "lookup 3 columns", "plan": lookup(
            T("treasury_monthly_treasury_statement_fy2024_sep", cols=["Gross Receipts", "Refunds (Deduct)"]),
            [eq("Classification", "~Total -- Individual Income")],
            ["~Current Fiscal Year to Date / Gross", "~Current Fiscal Year to Date / Refunds", "~Current Fiscal Year to Date / Receipts"])}],
    },
    "p05": {
        "src": [[G17, "76.0"], [G17, "78.2"]],
        "derived": [{"expr": "78.2-76.0", "value": 2.2}],
        "expressible": "yes", "expressible_note": "difference of two columns of one row ('Manufacturing')",
        "runs": [{"label": "difference oct - average", "plan": pair(
            "difference",
            T("fed_g17_industrial_production", cols=["1972- 2025 ave.", "Oct. p"], rows=[30, 45]),
            side([eq("Item", "~Manufacturing 1")], "Oct. p"), side([eq("Item", "~Manufacturing 1")], "~1972- 2025 ave."))}],
    },
    "p15": {
        "src": [[WMF25, "5,888,019"], [WMF25, "596,682"], [WMF25, "102,093,566"], [WMF25, "79,705,682"], [WMF25, "28,872,585"]],
        "derived": [{"expr": "-5888019-596682-102093566+79705682", "value": -28872585}],
        "expressible": "yes", "expressible_note": "sum over 4 named rows (in-filter) compared with the stated net row",
        "runs": [
            {"label": "filter four rows", "plan": {
                "operation": "filter", "table": T("wikimedia_foundation_audit_report_fy2024_25", cols=["2025", "2024"], rows=[31, 31]),
                "filters": [{"column": "Column 1", "op": "in", "values": [
                    "~Purchase of property", "~Development and write offs", "~Purchase of investments", "~Proceeds from sales and maturities of investments"]}],
                "columns": ["2025"]}},
            {"label": "combine compare [sum four rows, net row]", "plan": combine(
                "compare",
                agg("sum", T("wikimedia_foundation_audit_report_fy2024_25", cols=["2025", "2024"], rows=[31, 31]), "2025",
                    [{"column": "Column 1", "op": "in", "values": [
                        "~Purchase of property", "~Development and write offs", "~Purchase of investments", "~Proceeds from sales and maturities of investments"]}]),
                lookup(T("wikimedia_foundation_audit_report_fy2024_25", cols=["2025", "2024"], rows=[31, 31]),
                       [eq("Column 1", "~Net cash used in investing")], ["2025"]))},
        ],
    },
    "m04": {
        "compose": [{"kind": "quote", "document": IRS24, "texts": ["11,950"]}],
        "src": [[IRS24, "64,430"], [IRS24, "57,310"], [IRS24, "11,950"]],
        "derived": [{"expr": "64430-57310", "value": 7120}],
        "expressible": "partial", "expressible_note": "64,430 and 57,310 are in a table; the 11,950 investment-income limit is prose only",
        "runs": [{"label": "difference MFJ - other", "plan": pair(
            "difference", T("irs_rev_proc_2024_40", cols=["Item", "Two", "Three or More"]),
            side([eq("Item", "~Completed Phaseout Amount (Married")], "Two"), side([eq("Item", "~Completed Phaseout Amount (All other")], "Two"))}],
    },
    "m10": {
        "compose": [{"kind": "figure_sum", "document": WMF24, "texts": ["10,706,812", "624,137"], "label": "Transferred to the Wikimedia Endowment during the year"},
                    {"kind": "quote", "document": WMF24, "texts": ["not recognized"]}],
        "src": [[WMF24, "525,607"], [WMF24, "10,706,812"], [WMF24, "624,137"]],
        "derived": [{"expr": "10706812+624137", "value": 11330949}],
        "text_tokens": ["not recognized"],
        "expressible": "partial", "expressible_note": "525,607 is a balance-sheet cell; the 11,330,949 total and the revenue-recognition policy are prose",
        "runs": [{"label": "lookup payable", "plan": lookup(
            T("wikimedia_foundation_audited_financial_statements_fy2023_24", cols=["Assets", "2024", "2023"]),
            [eq("Assets", "Donations payable to Wikimedia Endowment")], ["2024"])}],
    },
    # ---------------------------------------------------------------- spreadsheets / CSV
    "s05": {
        "src": [[NSF, "57596"], [NSF, "50943"]],
        "derived": [{"expr": "57596-50943", "value": 6653}, {"expr": "(57596-50943)/50943*100", "value": 13.06}],
        "expressible": "yes", "expressible_note": "two lookups of one table, difference, percent of the 2012 base",
        "runs": [{"label": "combine difference [2022, 2012]", "plan": combine(
            "difference",
            lookup(T("nsf_ncses_doctorate_recipients_1958_2022", cols=["Year", "Doctorate recipients"]), [eq("Year", "2022")], ["Doctorate recipients"]),
            lookup(T("nsf_ncses_doctorate_recipients_1958_2022", cols=["Year", "Doctorate recipients"]), [eq("Year", "2012")], ["Doctorate recipients"]))},
        ],
    },
    "s16": {
        "src": [[CDC, "725192"], [CDC, "647457"], [CDC, "266.5"], [CDC, "165.0"]],
        "derived": [{"expr": "725192-647457", "value": 77735}, {"expr": "(725192-647457)/725192*100", "value": 10.72}],
        "expressible": "yes", "expressible_note": "one filter with year in (1999, 2017) returns both rows; the change is a difference of two lookups",
        "runs": [
            {"label": "filter both years", "plan": {
                "operation": "filter", "table": T("cdc_nchs_leading_causes", cols=["year", "cause_name", "state", "deaths", "aadr"]),
                "filters": [{"column": "year", "op": "in", "values": ["1999", "2017"]}, eq("cause_name", "Heart disease"), eq("state", "United States")],
                "columns": ["year", "deaths", "aadr"]}},
            {"label": "combine difference of deaths", "plan": combine(
                "difference",
                lookup(T("cdc_nchs_leading_causes", cols=["year", "deaths"]), [eq("year", "1999"), eq("cause_name", "Heart disease"), eq("state", "United States")], ["deaths"]),
                lookup(T("cdc_nchs_leading_causes", cols=["year", "deaths"]), [eq("year", "2017"), eq("cause_name", "Heart disease"), eq("state", "United States")], ["deaths"]))},
        ],
    },
    "s09": {
        "src": [[USDA, "116.200453"], [USDA, "NA"]],
        "expressible": "yes", "expressible_note": "row 'Commercial banks' occurs under two parents; the parent is the indentation-derived section 'Real estate'",
        "runs": [{"label": "lookup 2025, 2026F (section + line)", "plan": lookup(
            T("usda_ers_farm_sector", cols=["2025", "2026F"]),
            [eq("Column A", "Real estate"), eq("Column A", "Commercial banks")], ["2025", "2026F"])}],
    },
    "s13": {
        "src": [[ONS, "313.7606"], [ONS, "131.2512"]],
        "derived": [{"expr": "313.7606-131.2512", "value": 182.5094}],
        "expressible": "yes", "expressible_note": "two lookups in two sheets of one workbook, difference; the CPI division weight is held by Table 14 (division columns) and, with the same value, by Table 4 (hierarchy table, heading band now read as 'Weights / 2026 Feb-Dec'); the question says 'the CPI tables'",
        "runs": [{"label": "combine difference [CPIH Table 2, CPI Table 14]", "plan": combine(
            "difference",
            lookup(T("ons_cpi_detailed", sheet="Table 2", cols=["Housing, water, electricity"]), [eq("Column A", "Weights")], ["~Housing, water, electricity"]),
            lookup(T("ons_cpi_detailed", sheet="Table 14", cols=["Housing, water, electricity"]), [eq("Column A", "Weights")], ["~Housing, water, electricity"]))}],
    },
    "s07": {
        "src": [[NSFC, "21"], [NSFC, "30"]],
        "expressible": "yes", "expressible_note": "needs the year headings and the field section of 'Other universities'; indent hierarchy: the class line is named with its field",
        "runs": [{"label": "lookup 2012 and 2019 (section + line)", "plan": lookup(
            T("nsf_ncses_doctorates_by_field_and_carnegie", sheet="Table 1–2"),
            [eq("~Field and 2018", "Mathematics and computer sciences / Other universities")], ["2012.0", "2019.0"])}],
    },
    "s12": {
        "src": [[NCES304, "328"]],
        "text_tokens": ["Marshall Islands"],
        "expressible": "yes", "expressible_note": "one row, two columns; the 1970 cell is a dagger",
        "runs": [{"label": "lookup 1970 and 2000", "plan": lookup(
            T("nces_digest_t304_10_fall_enrollment", sheet="Digest 2023 Table 304.10", cols=["State or jurisdiction", "1970", "2000"]),
            [eq("State or jurisdiction", "~Marshall Islands")], ["1970", "2000"])}],
    },
    # ---------------------------------------------------------------- cross-document
    "x08": {
        "src": [[NASA, "1.18"], [NOAA, "1.16"]],
        "derived": [{"expr": "1.18-1.16", "value": 0.02}],
        "expressible": "yes", "expressible_note": "two lookups in two files, compare",
        "runs": [{"label": "combine compare [NASA, NOAA]", "plan": combine(
            "compare",
            lookup(T("nasa_giss_gistemp", cols=["Year", "Jan"]), [eq("Year", "2016")], ["Jan"]),
            lookup(T("noaa_ncei_global_land_ocean", cols=["Date", "Departure from Average"]), [eq("Date", "201601")], ["Departure from Average"]))}],
    },
    "x17": {
        "src": [[TRE, "1,832,816"], [G19, "4,947.2"]],
        "derived": [{"expr": "1832.816/4947.2*100", "value": 37.05}],
        "expressible": "yes", "expressible_note": "two lookups in two files, percent_of; units are millions vs billions",
        "runs": [{"label": "combine percent_of [deficit FY2024 section + Year-to-Date, consumer credit]", "plan": combine(
            "percent_of",
            lookup(T("treasury_monthly_treasury_statement_fy2024_sep", cols=["Period", "Deficit/Surplus"]), [eq("Period", "FY 2024 / Year-to-Date")], ["~Deficit/Surplus"]),
            lookup(T("fed_g19_consumer_credit", cols=["2024", "Column 1"], rows=[18, 22]), [eq("Column 1", "Total outstanding")], ["2024"]))},
                 {"label": "combine percent_of [deficit, consumer credit]", "plan": combine(
            "percent_of",
            lookup(T("treasury_monthly_treasury_statement_fy2024_sep", cols=["Period", "Deficit/Surplus"]), [eq("Period", "Year-to-Date")], ["~Deficit/Surplus"]),
            lookup(T("fed_g19_consumer_credit", cols=["2024", "Column 1"], rows=[18, 22]), [eq("Column 1", "Total outstanding")], ["2024"]))}],
    },
    "x16": {
        "src": [[CENSUS, "1264379072"], [TRE, "268,353"]],
        "derived": [{"expr": "1264379.072/268353", "value": 4.71}],
        "expressible": "yes", "expressible_note": "two lookups in two files, ratio; thousands vs millions",
        "runs": [{"label": "combine ratio [census education via path value, DoEd outlays]", "plan": combine(
            "ratio",
            lookup(T("census_state_local_govt_finances", sheet="2022_US_WY"), [eq("Description", "Education services: / Education")], ["~United States Total / State & local / government / amount1"]),
            lookup(T("treasury_monthly_treasury_statement_fy2024_sep", cols=["Current Fiscal Year to Date", "Classification", "Comparable Prior"], rows=[50, 58]),
                   [eq("Classification", "~Department of Education")], ["Current Fiscal Year to Date"]))},
                 {"label": "combine ratio [census education, DoEd outlays]", "plan": combine(
            "ratio",
            lookup(T("census_state_local_govt_finances", sheet="2022_US_WY"), [eq("Description", "Education services:"), eq("Description", "Education")], ["~United States Total / State & local / government / amount1"]),
            lookup(T("treasury_monthly_treasury_statement_fy2024_sep", cols=["Current Fiscal Year to Date", "Classification", "Comparable Prior"], rows=[50, 58]),
                   [eq("Classification", "~Department of Education")], ["Current Fiscal Year to Date"]))}],
    },
    "x12": {
        "src": [[IRSSOI, "95179"], [IRS23, "14,600"]],
        "derived": [{"expr": "95179/14600", "value": 6.52}],
        "expressible": "yes", "expressible_note": "two lookups in two files, ratio; 'All returns' sits under three blocks in the SOI table",
        "runs": [{"label": "combine ratio [avg AGI, standard deduction]", "plan": combine(
            "ratio",
            lookup(T("irs_soi_table_1_1", sheet="TBL11"), [eq("~Size and accumulated", "Size of adjusted gross income / All returns")],
                   ["~All returns / Adjusted gross income less deficit / Average"]),
            lookup(T("irs_rev_proc_2023_34", cols=["Filing Status", "Standard Deduction"]), [eq("Filing Status", "~Unmarried Individuals")], ["Standard Deduction"]))}],
    },
    "x04": {
        "src": [[FSU, "443"], [FSU, "216"], [FSU, "119"], [NCES324, "203884"]],
        "derived": [{"expr": "443+216+119", "value": 778}, {"expr": "778/203884*100", "value": 0.38}],
        "expressible": "yes", "expressible_note": "a sum across three columns of one row (row_sum), combined as a percentage of one lookup",
        "runs": [
            {"label": "combine percent_of [row_sum D+JD+MD, national total]", "plan": combine(
                "percent_of",
                rowagg("row_sum", T("fsu_pocket_fact_book_2023_24", cols=["Year", "JD", "MD"]), [eq("Year", "21-22")], ["D", "JD", "MD"]),
                lookup(T("nces_digest_t324_10", cols=["Field of study", "2021-22"]), [eq("Field of study", "~Total")], ["2021-22"]))},
        ],
    },
    "x07": {
        "src": [[NASA, "1.48"], [NOAA, "1.4"]],
        "expressible": "yes", "expressible_note": "NOAA: max over the 12 month rows (ties kept); NASA: row_max across the 12 month columns of the year; compared by month",
        "runs": [
            {"label": "combine compare [NASA row_max, NOAA max]", "plan": combine(
                "compare",
                rowagg("row_max", T("nasa_giss_gistemp", cols=["Year", "Jan", "Dec"]), [eq("Year", "2023")],
                       ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]),
                agg("max", T("noaa_ncei_global_land_ocean", cols=["Date", "Departure from Average"]), "Departure from Average",
                    [{"column": "Date", "op": "in", "values": [f"2023{m:02d}" for m in range(1, 13)]}]))},
        ],
    },
    # ---------------------------------------------------------------- answered live by the text path (no plan)
    "m05": {"src": [[IRS23, "3,100"], [IRS23, "11,150"]], "expressible": "n/a",
            "expressible_note": "the estates and trusts bracket table is not held as a table (diagnostic answered correctly by the text path)", "runs": []},
    "u01": {"expressible": "n/a", "expressible_note": "text-path question", "text_tokens": ["259,190", "299,190"], "runs": []},
    "u02": {"expressible": "n/a", "expressible_note": "text-path question", "text_tokens": ["calendar year"], "runs": []},
    "u06": {"expressible": "n/a", "expressible_note": "text-path question", "text_tokens": ["$75"], "runs": []},
    "u07": {"expressible": "n/a", "expressible_note": "text-path question", "text_tokens": ["30 days"], "runs": []},
    "u18": {"expressible": "n/a", "expressible_note": "text-path question", "text_tokens": ["30 days"], "runs": []},
    "u20": {"expressible": "n/a", "expressible_note": "text-path question", "text_tokens": ["87"], "runs": []},
}


# ======================================================================================================================
# Strict expectations (Phase 1). `expect`: every operand the complete answer must rest on, by source identity:
#   (document, source row, column heading, cell text as printed).  Source row = the locator's sheet row (xlsx), parser
#   row (pdf) or record number (csv).  `computed`: figures the engine must itself compute (record result fields).
#   `named`: words that must appear in the line stating a combined result (the answer must say WHICH source).
#   `roles`: per run label -> "single" (can complete alone) | "part" (one of a sequence) | "probe" (informational).
# ======================================================================================================================
def X(doc, row, col, cell):
    return {"doc": doc, "row": row, "col": col, "cell": cell}


STRICT = {
    "p11": {"expect": [X(OPM, 13, "Step 10", "117,034"), X(OPM, 13, "Step 1", "90,025"), X(OPM, 13, "WITHIN GRADE AMOUNTS", "3,001")],
            "computed": ["27009"],
            "roles": {"lookup 3 columns": "probe", "difference step10-step1": "part", "combine report [difference, within-grade]": "single"}},
    "p16": {"expect": [X(WIKI, 6, "2024 / Total", "3,471,414"), X(WIKI, 6, "2024 / Without Donor Restrictions", "2,609,609"),
                       X(WIKI, 6, "2024 / With Donor Restrictions", "861,805")], "computed": [],
            "roles": {"lookup 3 columns": "single"}},
    "p07": {"expect": [X(TRE, 27, "Receipts", "527,620"), X(TRE, 27, "Outlays", "463,357"), X(TRE, 27, "Deficit/Surplus (-)", "-64,263")],
            "computed": [], "roles": {"lookup 3 columns": "single"}},
    "p08": {"expect": [X(TRE, 6, "Current Fiscal Year to Date / Gross Receipts", "2,725,493"),
                       X(TRE, 6, "Current Fiscal Year to Date / Refunds (Deduct)", "299,426"),
                       X(TRE, 6, "Current Fiscal Year to Date / Receipts", "2,426,067")], "computed": [],
            "roles": {"lookup 3 columns": "single"}},
    "p05": {"expect": [X(G17, 2, "Oct. p", "76.0"), X(G17, 2, "1972- 2025 ave.", "78.2")], "computed": ["2.2"],
            "roles": {"difference oct - average": "single"}},
    "p15": {"expect": [X(WMF25, 19, "2025", "(5,888,019)"), X(WMF25, 20, "2025", "(596,682)"), X(WMF25, 21, "2025", "(102,093,566)"),
                       X(WMF25, 22, "2025", "79,705,682"), X(WMF25, 23, "2025", "(28,872,585)")], "computed": ["-28872585"],
            "roles": {"filter four rows": "probe", "combine compare [sum four rows, net row]": "single"}},
    "m04": {"expect": [X(IRS24, 4, "Two", "$64,430"), X(IRS24, 6, "Two", "$57,310")], "computed": ["7120"],
            "text_spans": [{"doc": IRS24, "text": "11,950"}], "roles": {"difference MFJ - other": "single"}},
    "m10": {"expect": [X(WMF24, 18, "2024", "525,607")], "computed": ["11330949"],
            "text_spans": [{"doc": WMF24, "text": "10,706,812"}, {"doc": WMF24, "text": "624,137"}, {"doc": WMF24, "text": "not recognized"}],
            "roles": {"lookup payable": "single"}},
    "s05": {"expect": [X(NSF, 69, "Doctorate recipients", "57596.0"), X(NSF, 59, "Doctorate recipients", "50943.0")], "computed": ["6653", "13.06"],
            "roles": {"combine difference [2022, 2012]": "single"}},
    "s16": {"expect": [X(CDC, 9795, "deaths", "725192"), X(CDC, 8447, "deaths", "647457"), X(CDC, 9795, "aadr", "266.5"), X(CDC, 8447, "aadr", "165.0")],
            "computed": ["77735"], "roles": {"filter both years": "part", "combine difference of deaths": "part"}},
    "s09": {"expect": [X(USDA, 44, "2025", "116.200453"), X(USDA, 44, "2026F", "NA")], "computed": [],
            "roles": {"lookup 2025, 2026F (section + line)": "single"}},
    "s13": {"expect": [X(ONS, 14, "Housing, water, electricity, gas & other fuels", "313.7606"), X(ONS, 14, "Housing, water, electricity, gas & other fuels", "131.2512")],
            "computed": ["182.5094"], "roles": {"combine difference [CPIH Table 2, CPI Table 14]": "single"}},
    "s07": {"expect": [X(NSFC, 24, "2012.0", "21.0"), X(NSFC, 24, "2019.0", "30.0")], "computed": [],
            "roles": {"lookup 2012 and 2019 (section + line)": "single"}},
    "s12": {"expect": [X(NCES304, 61, "1970", "†"), X(NCES304, 61, "2000", "328")], "computed": [],
            "roles": {"lookup 1970 and 2000": "single"}},
    "x08": {"expect": [X(NASA, 139, "Jan", "1.18"), X(NOAA, 1997, "Departure from Average", "1.16")], "computed": ["0.02"],
            "named": ["nasa"], "roles": {"combine compare [NASA, NOAA]": "single"}},
    "x17": {"expect": [X(TRE, 28, "Deficit/Surplus (-)", "1,832,816"), X(G19, 8, "2024", "4,947.2")], "computed": ["37.05"],
            "roles": {}},
    "x16": {"expect": [X(CENSUS, 96, "United States Total / State & local / government / amount1", "1264379072"),
                       X(TRE, 22, "Current Fiscal Year to Date", "268,353")], "computed": ["4.71"], "roles": {}},
    "x12": {"expect": [X(IRSSOI, 10, "All returns / Adjusted gross income less deficit / Average (dollars)", "95179"),
                       X(IRS23, 3, "Standard Deduction", "$14,600")], "computed": ["6.52"], "roles": {}},
    "x04": {"expect": [X(FSU, 2, "D", "443"), X(FSU, 2, "JD", "216"), X(FSU, 2, "MD", "119"), X(NCES324, 4, "2021-22", "203884")],
            "computed": ["778", "0.38"], "roles": {"combine percent_of [row_sum D+JD+MD, national total]": "single"}},
    "x07": {"expect": [X(NASA, 146, "Sep", "1.48"), X(NOAA, 2089, "Departure from Average", "1.4"), X(NOAA, 2091, "Departure from Average", "1.4")],
            "computed": [], "roles": {"combine compare [NASA row_max, NOAA max]": "single"}},
}
