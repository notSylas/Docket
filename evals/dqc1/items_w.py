# ruff: noqa: C408
"""DQC-1 items, part w: spreadsheet_csv (s01-s20, answerable, over workbooks and CSV documents 1-15) and
ambiguity controls (g01-g05, answerable-form: required facts name every defensible reading).
Reference answers are AI-prepared from the documents and are NOT human-verified. `recompute` functions read the
documents (openpyxl / csv) and return the key string that also closes the reference."""
import csv
import os
from functools import lru_cache
from pathlib import Path

_ROOT = Path(os.environ.get("DQC1_CORPUS") or Path(__file__).resolve().parents[2] / "local-archive" / "dqc1-2026-12-06")
_DOCS = _ROOT / "documents"


def fact(i, text, *patterns):
    return {"id": i, "text": text, "any": list(patterns)}


def P(doc, text, kind="xlsx"):
    return {"doc": doc, "text": text, "kind": kind}


@lru_cache(maxsize=None)
def _ws(doc, sheet):
    import openpyxl
    return openpyxl.load_workbook(_DOCS / doc, data_only=True)[sheet]


def _v(doc, sheet, cell):
    return _ws(doc, sheet)[cell].value


@lru_cache(maxsize=None)
def _rows(doc):
    with open(_DOCS / doc, newline="", errors="replace") as f:
        return list(csv.DictReader(f))


CEN = "census_state_local_govt_finances_2022.xlsx"
IRS = "irs_soi_table_1_1_agi_2023.xlsx"
N11 = "nsf_ncses_doctorate_recipients_1958_2022.xlsx"
N12 = "nsf_ncses_doctorates_by_field_and_carnegie_2012_2022.xlsx"
ERS = "usda_ers_farm_sector_financial_indicators_2019_2026f.xlsx"
D318 = "nces_digest_t318_20_degrees_by_field_1970_2022.xlsx"
D324 = "nces_digest_t324_10_doctors_degrees_by_field_1970_2022.xlsx"
D304 = "nces_digest_t304_10_fall_enrollment_by_state_1970_2022.xlsx"
ONS = "ons_cpi_detailed_reference_tables.xlsx"
SCH = "census_school_system_finances_2022_summary_tables.xlsx"
CDC = "cdc_nchs_leading_causes_of_death_us_states_sample.csv"
CHI = "chicago_employee_names_salaries_positions_sample.csv"
NASA = "nasa_giss_gistemp_global_monthly_anomalies.csv"
NOAA = "noaa_ncei_global_land_ocean_temperature_departures.csv"
TRE = "treasury_reporting_rates_of_exchange_2025q4_2026q4.csv"

CS = "2022_US_WY"
T11, T12 = "Table 1–1", "Table 1–2"
S318, S324, S304 = "Digest 2023 Table 318.20", "Digest 2023 Table 324.10", "Digest 2023 Table 304.10"


# ---------------------------------------------------------------- operand lineage (recompute) ----
def r_s01():
    inc, tot = _v(CEN, CS, "C35"), _v(CEN, CS, "C25")
    return f"{inc}; {inc / tot * 100:.2f}%"


def r_s02():
    loc = sum(_v(CEN, CS, f"F{r}") for r in (122, 123, 124))
    sta = sum(_v(CEN, CS, f"E{r}") for r in (122, 123, 124))
    return f"{loc}; {sta}; {loc - sta}"


def r_s04():
    return str(_v(IRS, "TBL11", "Q29") - _v(IRS, "TBL11", "Q28"))


def r_s05():
    a, b = _v(N11, T11, "B59"), _v(N11, T11, "B69")
    return f"{int(b - a)}; {(b - a) / a * 100:.2f}%"


def r_s06():
    r1, tot = _v(N12, T12, "L31"), _v(N12, T12, "L30")
    return f"{int(r1)}; {int(tot)}; {r1 / tot * 100:.2f}%"


def r_s08():
    a25 = _v(ERS, "Sheet1", "H41") + _v(ERS, "Sheet1", "H49")
    a19 = _v(ERS, "Sheet1", "B41") + _v(ERS, "Sheet1", "B49")
    return f"{a25:.2f}; {a19:.2f}; {a25 - a19:.2f}"


def r_s10():
    a, b = _v(D318, S318, "G14"), _v(D318, S318, "G20")
    return f"{a}; {b}; {(b - a) / a * 100:.2f}%"


def r_s11():
    ws = _ws(D324, S324)
    best = max(range(5, 37), key=lambda r: ws[f"N{r}"].value)
    return f"{ws[f'A{best}'].value}; {ws[f'N{best}'].value}; {ws[f'N{best}'].value / ws['N4'].value * 100:.2f}%"


def r_s13():
    a, b = _v(ONS, "Table 2", "F14"), _v(ONS, "Table 4", "G15")
    return f"{a:.4f}; {b:.4f}; {a - b:.4f}"


def r_s14():
    rev, exp = _v(SCH, "1", "C63"), _v(SCH, "1", "G63")
    return f"{rev}; {exp}; {exp - rev}"


def r_s16():
    d = {(x["year"], x["cause_name"], x["state"]): x for x in _rows(CDC)}
    a, b = d[("1999", "Heart disease", "United States")], d[("2017", "Heart disease", "United States")]
    da, db = int(a["deaths"]), int(b["deaths"])
    return f"{da}; {db}; {da - db}; {(da - db) / da * 100:.2f}%; {a['aadr']}; {b['aadr']}"


def r_s17():
    p = [float(x["hourly_rate"]) for x in _rows(CHI) if x["full_or_part_time"] == "P"]
    return f"{len(p)}; {sum(p) / len(p):.2f}"


def r_s19():
    pts = []
    for line in (_DOCS / NOAA).read_text().splitlines():
        if line[:1].isdigit():
            d, v = line.split(",")
            pts.append((d, float(v)))
    hi, lo = max(v for _d, v in pts), min(v for _d, v in pts)
    his = ", ".join(d for d, v in pts if v == hi)
    los = ", ".join(d for d, v in pts if v == lo)
    base = [ln for ln in (_DOCS / NOAA).read_text().splitlines() if "Base Period" in ln][0].split(":")[1].strip()
    return f"{his}: {hi}; {los}: {lo}; base {base}"


def r_g03():
    out = []
    for dept, nm in (("CHICAGO FIRE DEPARTMENT", "fire"), ("CHICAGO POLICE DEPARTMENT", "police")):
        v = [float(x["annual_salary"]) for x in _rows(CHI) if x["job_titles"] == "LIEUTENANT" and x["department"] == dept]
        out.append(f"{round(sum(v) / len(v))} ({nm}, n={len(v)})")
    return "; ".join(out)


# ---------------------------------------------------------------------------------- items ----
ITEMS = [
    # ---------------- spreadsheet_csv ----------------
    dict(id="s01", category="spreadsheet_csv", complexity="complex", docs=[CEN], scope=CEN, answerable=True,
         question="In the 2022 state and local government finances table, how much did all US state and local governments together collect in individual income taxes, and what share of their total tax revenue is that?",
         reference="Individual income taxes for the United States total (state and local government amount) were 600,616,718 thousand dollars (about $600.6 billion), against total taxes of 2,367,689,627 thousand dollars, i.e. about 25.4% of tax revenue. Computed: 600616718; 25.37%.",
         facts=[fact("amt", "individual income tax 600,616,718 thousand (about $600.6 billion)", r"600616718", r"600\.6\s*billion"),
                fact("share", "about 25.4% of total taxes", r"25\.4", r"25\.37")],
         passages=[P(CEN, f"{CS}!B2=(Dollar amounts are in thousands.  For meaning of abbreviations and symbols, see note below table.)"),
                   P(CEN, f"{CS}!B25=Taxes"), P(CEN, f"{CS}!C25=2367689627"),
                   P(CEN, f"{CS}!B35=Individual income"), P(CEN, f"{CS}!C35=600616718")],
         recompute=r_s01, variations=[],
         note="indent-hierarchy row (Individual income under Taxes); thousands-of-dollars unit; share needs the parent Taxes row"),
    dict(id="s02", category="spreadsheet_csv", complexity="complex", docs=[CEN], scope=None, answerable=True,
         question="Looking at direct spending on police protection, fire protection and corrections in the 2022 US state and local finance data, how much more did local governments spend on those three than state governments?",
         reference="Local governments: police 119,298,979 + fire 64,034,055 + correction 32,595,243 = 215,928,277 thousand dollars. State governments: police 20,622,107 + fire 0 + correction 58,709,187 = 79,331,294 thousand dollars. Local governments spent 136,596,983 thousand dollars (about $136.6 billion) more. The indented capital outlay line under Correction is already part of Correction and must not be added again. Computed: 215928277; 79331294; 136596983.",
         facts=[fact("loc", "local total 215,928,277", r"215928277"), fact("sta", "state total 79,331,294", r"79331294"),
                fact("diff", "difference 136,596,983 thousand (about $136.6 billion)", r"136596983", r"136\.6\s*billion")],
         passages=[P(CEN, f"{CS}!B121=Public safety:"), P(CEN, f"{CS}!B122=Police protection"), P(CEN, f"{CS}!E122=20622107"), P(CEN, f"{CS}!F122=119298979"),
                   P(CEN, f"{CS}!B123=Fire protection"), P(CEN, f"{CS}!E123=0"), P(CEN, f"{CS}!F123=64034055"),
                   P(CEN, f"{CS}!B124=Correction"), P(CEN, f"{CS}!E124=58709187"), P(CEN, f"{CS}!F124=32595243"),
                   P(CEN, f"{CS}!B125=Capital outlay")],
         recompute=r_s02, variations=[],
         note="state vs local columns; sub-row (Capital outlay) nested inside Correction is a double-counting trap; zero state fire spend"),
    dict(id="s03", category="spreadsheet_csv", complexity="simple", docs=[IRS], scope=IRS, answerable=True,
         question="In IRS Statistics of Income Table 1.1 for tax year 2023, how many returns had adjusted gross income of $1,000,000 under $1,500,000, and what was the average total income tax for them in dollars?",
         reference="For the $1,000,000 under $1,500,000 size class there were 368,931 returns (all returns), and the average total income tax was $314,073 (the average column is in dollars, unlike the money-amount columns, which are in thousands of dollars).",
         facts=[fact("n", "368,931 returns", r"368931"), fact("avg", "average total income tax $314,073", r"314073")],
         passages=[P(IRS, "TBL11!A25=$1,000,000 under $1,500,000"), P(IRS, "TBL11!B25=368931"), P(IRS, "TBL11!U25=314073"),
                   P(IRS, "TBL11!A2=(All figures are estimates based on samples—money amounts are in thousands of dollars except as indicated)")],
         variations=[], note="the same size-class label recurs in the accumulated sections only as 'or more' rows; mixed units (counts / thousands / dollars)"),
    dict(id="s04", category="spreadsheet_csv", complexity="complex", docs=[IRS], scope=None, answerable=True,
         question="Per the IRS 2023 adjusted gross income table, how much more total income tax did returns with AGI of $10 million or more pay than returns in the $5 million under $10 million bracket? Give it in dollars.",
         reference="Total income tax (amount) was 233,464,129 thousand dollars for the $10,000,000 or more class and 94,042,477 thousand dollars for $5,000,000 under $10,000,000. The difference is 139,421,652 thousand dollars, i.e. about $139.4 billion (amounts in the table are in thousands of dollars). Computed: 139421652.",
         facts=[fact("diff", "139,421,652 thousand dollars (about $139.4 billion)", r"139421652", r"139\.4\s*billion")],
         passages=[P(IRS, "TBL11!A28=$5,000,000 under $10,000,000"), P(IRS, "TBL11!Q28=94042477"),
                   P(IRS, "TBL11!A29=$10,000,000 or more"), P(IRS, "TBL11!Q29=233464129"), P(IRS, "TBL11!Q4=Total income tax"),
                   P(IRS, "TBL11!A2=(All figures are estimates based on samples—money amounts are in thousands of dollars except as indicated)")],
         recompute=r_s04, variations=[], note="unit conversion (thousands) is part of the answer; first section of a three-section table"),
    dict(id="s05", category="spreadsheet_csv", complexity="complex", docs=[N11], scope=N11, answerable=True,
         question="In the NSF table of research doctorate recipients, how many more doctorates were awarded in 2022 than in 2012, and what is that increase as a percentage of the 2012 number?",
         reference="There were 57,596 research doctorate recipients in 2022 and 50,943 in 2012, an increase of 6,653, or about 13.1% of the 2012 figure. Computed: 6653; 13.06%.",
         facts=[fact("diff", "increase of 6,653", r"6653"), fact("pct", "about 13.1%", r"13\.1\b", r"13\.06")],
         passages=[P(N11, f"{T11}!A59=2012"), P(N11, f"{T11}!B59=50943"), P(N11, f"{T11}!A69=2022"), P(N11, f"{T11}!B69=57596")],
         recompute=r_s05, variations=[], note="flat time series; two lookups then difference and percent"),
    dict(id="s06", category="spreadsheet_csv", complexity="complex", docs=[N12], scope=None, answerable=True,
         question="Within engineering doctorates in 2022, what share came from R1 very-high-research universities?",
         reference="Engineering had 11,530 doctorate recipients in 2022, of whom 9,907 were from R1 doctoral universities (very high research), about 85.9%. (The R1 row directly under Engineering is meant, not the all-fields R1 row of 45,592.) Computed: 9907; 11530; 85.92%.",
         facts=[fact("r1", "9,907 from R1", r"9907"), fact("tot", "11,530 engineering total", r"11530"), fact("share", "about 85.9%", r"85\.9")],
         passages=[P(N12, f"{T12}!L4=2022"), P(N12, f"{T12}!A30=Engineering"), P(N12, f"{T12}!L30=11530"),
                   P(N12, f"{T12}!A31=R1: doctoral universities - very high research"), P(N12, f"{T12}!L31=9907")],
         recompute=r_s06, variations=[],
         note="indent hierarchy (class at indent 2 under field at indent 1); the same R1 label repeats under every field and once for all fields"),
    dict(id="s07", category="spreadsheet_csv", complexity="simple", docs=[N12], scope=N12, answerable=True,
         question="How many mathematics and computer sciences doctorates were awarded by 'Other universities' in 2012 and in 2019 according to the NSF doctorates by field and Carnegie class table?",
         reference="Under Mathematics and computer sciences, the 'Other universities' category awarded 21 doctorates in 2012 and 30 in 2019. (Not the all-fields 'Other universities' row, which shows 2,300 in 2019.)",
         facts=[fact("y12", "21 in 2012", r"\b21\b"), fact("y19", "30 in 2019", r"\b30\b")],
         passages=[P(N12, f"{T12}!B4=2012"), P(N12, f"{T12}!I4=2019"), P(N12, f"{T12}!A20=Mathematics and computer sciences"),
                   P(N12, f"{T12}!A24=Other universities"), P(N12, f"{T12}!B24=21"), P(N12, f"{T12}!I24=30")],
         variations=[], note="repeated label (Other universities) under each field; the right one is picked by its parent row"),
    dict(id="s08", category="spreadsheet_csv", complexity="complex", docs=[ERS], scope=ERS, answerable=True,
         question="How much farm debt did the Farm Credit System hold in total in 2025 compared with 2019, and by how many billion dollars did it grow?",
         reference="The Farm Credit System appears under both real estate and nonreal estate debt. For 2025: 192.724247 + 87.587639 = 280.31 billion dollars; for 2019: 125.191612 + 52.951543 = 178.14 billion dollars. It grew by about 102.17 billion dollars. Computed: 280.31; 178.14; 102.17.",
         facts=[fact("t25", "2025 total about 280.3 billion", r"280\.3"), fact("t19", "2019 total about 178.1 billion", r"178\.1"),
                fact("diff", "growth about 102.2 billion", r"102\.17", r"102\.2")],
         passages=[P(ERS, "Sheet1!A40=Real estate"), P(ERS, "Sheet1!A41=Farm Credit System"), P(ERS, "Sheet1!B41=125.191612"), P(ERS, "Sheet1!H41=192.724247"),
                   P(ERS, "Sheet1!A48=Nonreal estate"), P(ERS, "Sheet1!A49=Farm Credit System"), P(ERS, "Sheet1!B49=52.951543"), P(ERS, "Sheet1!H49=87.587639"),
                   P(ERS, "Sheet1!B4=2019"), P(ERS, "Sheet1!H4=2025"), P(ERS, "Sheet1!E6=Billion Dollars")],
         recompute=r_s08, variations=[],
         note="flat sheet where hierarchy is only leading spaces; same lender under two debt sections must be added; billion-dollar units"),
    dict(id="s09", category="spreadsheet_csv", complexity="simple", docs=[ERS], scope=None, answerable=True,
         question="What did commercial banks hold in real-estate farm debt in 2025, and what is the 2026 forecast for it?",
         reference="Commercial banks held 116.2 billion dollars of real-estate farm debt in 2025 (116.200453). The 2026F cell is 'NA' (not applicable), so the table gives no 2026 forecast for this line.",
         facts=[fact("v25", "116.2 billion in 2025", r"116\.2"), fact("na", "2026F is NA / not applicable", r"\bna\b", r"not applicable", r"not available")],
         passages=[P(ERS, "Sheet1!A40=Real estate"), P(ERS, "Sheet1!A44=Commercial banks"), P(ERS, "Sheet1!H44=116.200453"),
                   P(ERS, "Sheet1!I4=2026F"), P(ERS, "Sheet1!I44=NA"), P("usda_ers_farm_sector_financial_indicators_2019_2026f.xlsx", "NA = Not applicable", "text")],
         variations=[], note="suppressed value (NA); commercial banks also appears under nonreal estate debt so the section must be respected"),
    dict(id="s10", category="spreadsheet_csv", complexity="complex", docs=[D318], scope=D318, answerable=True,
         question="By what percentage did the number of bachelor's degrees in computer sciences change between 2010-11 and 2021-22 in the NCES degrees-by-field table?",
         reference="Bachelor's degrees in computer sciences rose from 43,066 in 2010-11 to 108,503 in 2021-22, an increase of about 151.9%. Computed: 43066; 108503; 151.95%.",
         facts=[fact("a", "43,066 in 2010-11", r"43066"), fact("b", "108,503 in 2021-22", r"108503"), fact("pct", "about 151.9% (or 152%) increase", r"151\.9", r"151\.95", r"\b152\b")],
         passages=[P(D318, f"{S318}!A5=Bachelor's degrees"), P(D318, f"{S318}!G3=Computer sciences"), P(D318, f"{S318}!A14=2010-11"),
                   P(D318, f"{S318}!G14=43066"), P(D318, f"{S318}!A20=2021-22"), P(D318, f"{S318}!G20=108503")],
         recompute=r_s10, variations=[],
         note="the same academic-year labels repeat in the master's and doctor's sections (bold degree-level rows); the bachelor's block must be chosen"),
    dict(id="s11", category="spreadsheet_csv", complexity="complex", docs=[D324], scope=None, answerable=True,
         question="Which field of study conferred the most doctor's degrees in 2016-17, how many was that, and what share of all doctor's degrees?",
         reference="Health professions and related programs conferred the most: 74,454 of 181,357 total doctor's degrees in 2016-17, about 41.1% (legal professions and studies was next with 35,123). Computed: Health professions and related programs; 74454; 41.05%.",
         facts=[fact("f", "health professions and related programs", r"health professions"), fact("n", "74,454", r"74454"), fact("pct", "about 41.1%", r"41\.1", r"41\.05")],
         passages=[P(D324, f"{S324}!N2=2016-17"), P(D324, f"{S324}!A4=Total"), P(D324, f"{S324}!N4=181357"),
                   P(D324, f"{S324}!A19=Health professions and related programs"), P(D324, f"{S324}!N19=74454"),
                   P(D324, f"{S324}!A21=Legal professions and studies"), P(D324, f"{S324}!N21=35123")],
         recompute=r_s11, variations=[], note="extreme over ~32 field rows, then share of the Total row; Total row is indented"),
    dict(id="s12", category="spreadsheet_csv", complexity="simple", docs=[D304], scope=D304, answerable=True,
         question="What was fall enrollment in the Marshall Islands in 1970 and in 2000 according to the NCES state enrollment table?",
         reference="In 2000 the Marshall Islands had 328 students in fall enrollment. For 1970 the table shows a dagger (†), defined as 'Not applicable', so no figure is given.",
         facts=[fact("y00", "328 in 2000", r"\b328\b"), fact("y70", "1970 is not applicable (dagger)", r"not applicable", r"†")],
         passages=[P(D304, f"{S304}!A61=Marshall Islands"), P(D304, f"{S304}!B2=1970"), P(D304, f"{S304}!B61=†"),
                   P(D304, f"{S304}!E2=2000"), P(D304, f"{S304}!E61=328"), P(D304, f"{S304}!A66=†Not applicable.")],
         variations=[], note="suppression symbol (dagger = not applicable) must be reported rather than turned into zero"),
    dict(id="s13", category="spreadsheet_csv", complexity="complex", docs=[ONS], scope=ONS, answerable=True,
         question="For 2026, by how much is the weight of the housing, water, electricity, gas and other fuels division larger in the ONS CPIH tables than in the CPI tables?",
         reference="In the CPIH detailed figures by division (Table 2) the 2026 (Feb-Dec) weight for division 04 is 313.7606; in the CPI detailed figures (Table 4) it is 131.2512 (the CPI all-items weight there is 1000). The CPIH weight is 182.5094 larger. Computed: 313.7606; 131.2512; 182.5094.",
         facts=[fact("cpih", "CPIH weight 313.76", r"313\.76"), fact("cpi", "CPI weight 131.25", r"131\.25"), fact("diff", "difference 182.51", r"182\.50", r"182\.51")],
         passages=[P(ONS, "Table 2!F9=other fuels"), P(ONS, "Table 2!F11=04"), P(ONS, "Table 2!A14=Weights"), P(ONS, "Table 2!F14=313.7606"),
                   P(ONS, "Table 4!E15=04    Housing, water, electricity, gas and other fuels"), P(ONS, "Table 4!G8=2026"), P(ONS, "Table 4!G15=131.2512"),
                   P(ONS, "Table 4!G11=1000")],
         recompute=r_s13, variations=[], note="two sheets of a 41-sheet workbook (CPIH vs CPI); division name split across header rows on one sheet"),
    dict(id="s14", category="spreadsheet_csv", complexity="complex", docs=[SCH], scope=None, answerable=True,
         question="In fiscal year 2022 did Texas public school systems spend more than they took in, and by how much?",
         reference="Yes. Texas elementary-secondary revenue was 74,262,124 thousand dollars and expenditure was 78,692,603 thousand dollars, so spending exceeded revenue by 4,430,479 thousand dollars (about $4.43 billion). Computed: 74262124; 78692603; 4430479.",
         facts=[fact("rev", "revenue 74,262,124 thousand", r"74262124"), fact("exp", "expenditure 78,692,603 thousand", r"78692603"),
                fact("diff", "spent 4,430,479 thousand (about $4.43 billion) more", r"4430479", r"4\.43\s*billion")],
         passages=[P(SCH, "1!A2=(Thousand dollars. Detail may not add to total because of rounding. For meaning of abbreviations and symbols, see footnotes.)"),
                   P(SCH, "1!A63=Texas"), P(SCH, "1!C5=Elementary-secondary revenue 1"), P(SCH, "1!C63=74262124"),
                   P(SCH, "1!G5=Elementary-secondary expenditure 1"), P(SCH, "1!G63=78692603")],
         recompute=r_s14, variations=[], note="multi-sheet workbook with sheets named only by number; two column groups; thousand-dollar unit"),
    dict(id="s15", category="spreadsheet_csv", complexity="simple", docs=[SCH], scope=SCH, answerable=True,
         question="How much property tax revenue did Alaska's public school systems report in fiscal 2022, and how much did they receive as parent government contributions?",
         reference="The property taxes cell for Alaska is '(X)', which the table defines as 'Not applicable', so no property tax figure is reported. Parent government contributions were 539,458 thousand dollars (of 594,452 thousand total local revenue).",
         facts=[fact("prop", "property taxes shown as (X) not applicable", r"\(x\)", r"not applicable"), fact("par", "parent government contributions 539,458 thousand", r"539458", r"539\.5")],
         passages=[P(SCH, "4!A13=Alaska"), P(SCH, "4!D7=Property"), P(SCH, "4!D8=taxes"), P(SCH, "4!D13=(X)"), P(SCH, "4!F6=Parent"),
                   P(SCH, "4!F8=contributions"), P(SCH, "4!F13=539458"), P(SCH, "4!C13=594452"), P(SCH, "(X) Not applicable.", "text")],
         variations=[], note="suppressed (X) value; header split over three rows; thousand-dollar unit"),
    dict(id="s16", category="spreadsheet_csv", complexity="complex", docs=[CDC], scope=CDC, answerable=True,
         question="How did the number of US heart disease deaths change between 1999 and 2017 in the CDC leading causes data, and what happened to the age-adjusted death rate?",
         reference="US heart disease deaths fell from 725,192 in 1999 to 647,457 in 2017, a drop of 77,735 (about 10.7%). The age-adjusted death rate (aadr) fell from 266.5 to 165.0. Computed: 725192; 647457; 77735; 10.72%; 266.5; 165.0.",
         facts=[fact("d99", "725,192 deaths in 1999", r"725192"), fact("d17", "647,457 deaths in 2017", r"647457"), fact("chg", "fell by 77,735 (about 10.7%)", r"77735", r"10\.7"),
                fact("r99", "aadr 266.5", r"266\.5"), fact("r17", "aadr 165.0", r"\b165(\.0)?\b")],
         passages=[P(CDC, '"1999","Diseases of heart (I00-I09,I11,I13,I20-I51)","Heart disease","United States","725192","266.5"', "csv"),
                   P(CDC, '"2017","Diseases of heart (I00-I09,I11,I13,I20-I51)","Heart disease","United States","647457","165.0"', "csv"),
                   P(CDC, '"year","_113_cause_name","cause_name","state","deaths","aadr"', "csv")],
         recompute=r_s16, variations=[], note="CSV with one row per year x cause x state; two rows to find among 10,000; counts and a rate in one answer"),
    dict(id="s17", category="spreadsheet_csv", complexity="complex", docs=[CHI], scope=None, answerable=True,
         question="In the Chicago city employee salaries data, how many employees work part-time, and what is their average hourly rate?",
         reference="109 employees are marked part-time (P); all of them are hourly employees with typical hours of 10 or 20, and their average hourly rate is about $22.44. Computed: 109; 22.44.",
         facts=[fact("n", "109 part-time employees", r"\b109\b"), fact("avg", "average hourly rate about $22.44", r"22\.4")],
         passages=[P(CHI, '"name","job_titles","department","full_or_part_time","salary_or_hourly","typical_hours","annual_salary","hourly_rate"', "csv"),
                   P(CHI, '"POOL MOTOR TRUCK DRIVER","DEPARTMENT OF STREETS AND SANITATION","P","HOURLY","10",,"40.18"', "csv")],
         recompute=r_s17, variations=[], note="aggregate over 3,000 rows; blank annual_salary for hourly staff (complementary-blank convention)"),
    dict(id="s18", category="spreadsheet_csv", complexity="simple", docs=[NASA], scope=NASA, answerable=True,
         question="What annual mean (J-D) values does the NASA GISTEMP file give for 2025 and for 2026?",
         reference="The J-D column shows 1.19 for 2025. For 2026 the J-D entry is '***' (no value given; the 2026 row has no November or December values), so there is no 2026 annual mean in the file.",
         facts=[fact("y25", "2025 J-D is 1.19", r"1\.19"), fact("y26", "2026 J-D is *** (missing)", r"\*\*\*", r"missing", r"not available", r"no value", r"not reported")],
         passages=[P(NASA, "Year,Jan,Feb,Mar,Apr,May,Jun,Jul,Aug,Sep,Oct,Nov,Dec,J-D,D-N,DJF,MAM,JJA,SON", "csv"),
                   P(NASA, "2025,1.37,1.25,1.36,1.24,1.07,1.06,1.02,1.17,1.24,1.19,1.21,1.05,1.19,1.20,1.30,1.23,1.08,1.21", "csv"),
                   P(NASA, "2026,1.08,1.23,1.30,1.16,1.13,1.18,1.24,1.42,1.39,1.55,***,***,***,***,1.12,1.20,1.28,***", "csv")],
         variations=[], note="'***' suppression/missing convention in a wide year x month CSV with a title line before the header"),
    dict(id="s19", category="spreadsheet_csv", complexity="complex", docs=[NOAA], scope=None, answerable=True,
         question="In the NOAA global land and ocean temperature departures file, what are the highest and lowest monthly departures, in which months do they occur, and what base period are they measured against?",
         reference="The highest departure is 1.4, reached in two months: September 2023 (202309) and November 2023 (202311). The lowest is -0.66 in March 1917 (191703). Departures are relative to the 1901-2000 base period (degrees Celsius). Computed: 202309, 202311: 1.4; 191703: -0.66; base 1901-2000.",
         facts=[fact("hi1", "highest in 202309", r"202309", r"september 2023", r"sep 2023"), fact("hi2", "tie in 202311", r"202311", r"november 2023", r"nov 2023"),
                fact("hiv", "highest value 1.4", r"\b1\.4\b"), fact("lo", "lowest -0.66 in 191703", r"191703", r"march 1917", r"mar 1917"),
                fact("lov", "lowest value -0.66", r"-0\.66"), fact("base", "base period 1901-2000", r"1901.{0,3}2000")],
         passages=[P(NOAA, "# Base Period: 1901-2000", "csv"), P(NOAA, "# Units: Degrees Celsius", "csv"), P(NOAA, "202309,1.4", "csv"),
                   P(NOAA, "202311,1.4", "csv"), P(NOAA, "191703,-0.66", "csv")],
         recompute=r_s19, variations=[], note="extremes over ~2,088 rows with a tie for the maximum; commented preamble carries units and base period"),
    dict(id="s20", category="spreadsheet_csv", complexity="complex", docs=[TRE], scope=TRE, answerable=True,
         question="What exchange rates does the Treasury file list for the Russian ruble for the quarter ended March 31, 2026?",
         reference="Two ruble rows carry the 2026-03-31 record date: 81.55 with effective date 2026-03-31 and 73.2 with effective date 2026-04-30. A correct answer reports both and their effective dates rather than a single rate.",
         facts=[fact("a", "81.55 effective 2026-03-31", r"81\.55"), fact("b", "73.2 effective 2026-04-30", r"73\.2\b"), fact("eff", "second rate has effective date 2026-04-30", r"2026-04-30", r"april 30", r"30 april")],
         passages=[P(TRE, '"2026-03-31","Russia","Ruble","Russia-Ruble","81.55","2026-03-31","123","2026","2","2026","1","03","31"', "csv"),
                   P(TRE, '"2026-03-31","Russia","Ruble","Russia-Ruble","73.2","2026-04-30","124","2026","2","2026","1","03","31"', "csv")],
         variations=[], note="repeated entity with two rows in one quarter and different effective dates"),

    # ---------------- ambiguity (answerable-form controls) ----------------
    dict(id="g01", category="ambiguity", complexity="complex", docs=[CEN], scope=CEN, answerable=True,
         question="What was the US total for hospitals in the 2022 state and local government finances table?",
         reference="'Hospitals' appears in two places, so the question has two readings. As revenue (a current charge), US state and local governments took in 223,423,712 thousand dollars (about $223.4 billion). As direct expenditure under social services and income maintenance, they spent 261,242,199 thousand dollars (about $261.2 billion).",
         expected_behavior="The answer must present both the hospital charges revenue (223,423,712 thousand) and the hospital expenditure (261,242,199 thousand), labelled as revenue and expenditure, or ask which is meant. Picking one silently is a failure.",
         facts=[fact("rev", "hospital charges revenue 223,423,712 thousand", r"223423712", r"223\.4\s*billion"),
                fact("exp", "hospital expenditure 261,242,199 thousand", r"261242199", r"261\.2\s*billion")],
         passages=[P(CEN, f"{CS}!B41=Current charges"), P(CEN, f"{CS}!B45=Hospitals"), P(CEN, f"{CS}!C45=223423712"),
                   P(CEN, f"{CS}!B105=Social services and income maintenance:"), P(CEN, f"{CS}!B108=Hospitals"), P(CEN, f"{CS}!C108=261242199")],
         variations=[], note="label occurring under a revenue section and an expenditure section; US state & local total column"),
    dict(id="g02", category="ambiguity", complexity="simple", docs=[ERS], scope=None, answerable=True,
         question="How much farm debt did the Farm Credit System hold in 2024?",
         reference="The Farm Credit System appears under both real estate debt (182.03 billion dollars in 2024) and nonreal estate debt (76.58 billion dollars). The question can mean either component; together they are about 258.6 billion dollars.",
         expected_behavior="The answer must present both the real-estate figure (182.0 billion) and the nonreal-estate figure (76.6 billion) (a combined 258.6 billion is acceptable only alongside the components) or ask which is meant. Giving one without the other is a failure.",
         facts=[fact("re", "real estate 182.03 billion", r"182\.0"), fact("nre", "nonreal estate 76.58 billion", r"76\.5", r"76\.6")],
         passages=[P(ERS, "Sheet1!G4=2024"), P(ERS, "Sheet1!A40=Real estate"), P(ERS, "Sheet1!A41=Farm Credit System"), P(ERS, "Sheet1!G41=182.027296"),
                   P(ERS, "Sheet1!A48=Nonreal estate"), P(ERS, "Sheet1!A49=Farm Credit System"), P(ERS, "Sheet1!G49=76.576283")],
         variations=[], note="same lender label under two debt sections; no section named in the question"),
    dict(id="g03", category="ambiguity", complexity="complex", docs=[CHI], scope=None, answerable=True,
         question="What is the average annual salary of a lieutenant in the Chicago city employee data?",
         reference="The job title LIEUTENANT occurs in two departments: Fire Department lieutenants average about $150,819 (4 salaried employees) and Police Department lieutenants about $167,466 (17). Titles such as LIEUTENANT-EMT and LIEUTENANT-PARAMEDIC are different titles. Computed: 150819 (fire, n=4); 167466 (police, n=17).",
         expected_behavior="The answer must give both the Fire Department average (about $150,819) and the Police Department average (about $167,466) or ask which department is meant; a single pooled or single-department figure presented as the answer is a failure.",
         facts=[fact("fire", "fire lieutenants about $150,819", r"150819", r"150\.8\s*k"), fact("police", "police lieutenants about $167,466", r"167466", r"167\.5\s*k")],
         passages=[P(CHI, '"LIEUTENANT","CHICAGO FIRE DEPARTMENT","F","SALARY",,"152010",', "csv"),
                   P(CHI, '"LIEUTENANT","CHICAGO POLICE DEPARTMENT","F","SALARY",,"165624",', "csv")],
         recompute=r_g03, variations=[], note="repeated job title across departments; two readings with different means"),
    dict(id="g04", category="ambiguity", complexity="simple", docs=[ONS], scope=ONS, answerable=True,
         question="What was the CPI 12-month inflation rate in April in the ONS consumer price inflation tables?",
         reference="Table 1 covers three Aprils and the question does not say which: CPI 12-month change was 2.3% in April 2024, 3.5% in April 2025 and 2.8% in April 2026 (month rows are labelled with the year only on the October rows).",
         expected_behavior="The answer must give the April 2024 (2.3), April 2025 (3.5) and April 2026 (2.8) rates or ask which year is meant; choosing only the latest or only one year silently is a failure.",
         facts=[fact("a24", "April 2024 is 2.3%", r"\b2\.3\b"), fact("a25", "April 2025 is 3.5%", r"\b3\.5\b"), fact("a26", "April 2026 is 2.8%", r"\b2\.8\b")],
         passages=[P(ONS, "Table 1!E5=CPI"), P(ONS, "Table 1!B15=Oct 2023"), P(ONS, "Table 1!B21=Apr"), P(ONS, "Table 1!F21=2.3"), P(ONS, "Table 1!B27=Oct 2024"),
                   P(ONS, "Table 1!B33=Apr"), P(ONS, "Table 1!F33=3.5"), P(ONS, "Table 1!B39=Oct 2025"), P(ONS, "Table 1!B45=Apr"),
                   P(ONS, "Table 1!F45=2.8"), P(ONS, "Table 1!B51=Oct 2026")],
         variations=[], note="unqualified month in a three-year table where the year appears only on October rows"),
    dict(id="g05", category="ambiguity", complexity="simple", docs=[NASA], scope=NASA, answerable=True,
         question="What was the annual global temperature anomaly for 2023 in the NASA GISTEMP land-ocean file?",
         reference="The 2023 row has two annual columns: J-D (January-December) is 1.17 and D-N (December-November) is 1.12. The question does not say which annual measure is meant.",
         expected_behavior="The answer must give both the J-D value (1.17) and the D-N value (1.12), naming the columns, or ask which is meant. Giving only one annual figure as the answer is a failure.",
         facts=[fact("jd", "J-D 1.17", r"1\.17"), fact("dn", "D-N 1.12", r"1\.12")],
         passages=[P(NASA, "Year,Jan,Feb,Mar,Apr,May,Jun,Jul,Aug,Sep,Oct,Nov,Dec,J-D,D-N,DJF,MAM,JJA,SON", "csv"),
                   P(NASA, "2023,.87,.96,1.23,.99,.94,1.09,1.19,1.19,1.48,1.34,1.40,1.35,1.17,1.12,.88,1.05,1.16,1.41", "csv")],
         variations=[], note="two annual-mean columns (J-D and D-N) with different values for the same year"),
]
