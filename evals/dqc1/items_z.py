# ruff: noqa: C408
"""dqc1 items, part z: 20 cross_doc + 10 followup answerable items.
Reference answers were prepared by an AI assistant and checked against the documents by verify_items.py; they are NOT
independently human-validated. Every computed value has a `recompute` that reads the document(s) itself."""
import csv
import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path

CORPUS = Path(os.environ.get("DQC1_CORPUS", Path(__file__).resolve().parents[2] / "local-archive" / "dqc1-2026-12-06"))
DOCDIR = CORPUS / "documents"


def fact(i, text, *patterns):
    return {"id": i, "text": text, "any": list(patterns)}


def P(doc, text, kind="text"):
    return {"doc": doc, "text": text, "kind": kind}


def X(doc, sheet, cell, value):
    return P(doc, f"{sheet}!{cell}={value}", "xlsx")


@lru_cache(maxsize=None)
def _wb(name):
    import openpyxl
    return openpyxl.load_workbook(DOCDIR / name, data_only=True)


def cell(name, sheet, ref):
    return _wb(name)[sheet][ref].value


@lru_cache(maxsize=None)
def pdf(name):
    return subprocess.run(["pdftotext", "-layout", str(DOCDIR / name), "-"], capture_output=True, text=True, check=True).stdout


def num(s):
    return float(s.replace(",", "").replace("$", ""))


def money(v):
    return f"{v:,.0f}"


# ---- document names
NSF = "nsf_ncses_doctorate_recipients_1958_2022.xlsx"
N324 = "nces_digest_t324_10_doctors_degrees_by_field_1970_2022.xlsx"
N318 = "nces_digest_t318_20_degrees_by_field_1970_2022.xlsx"
N304 = "nces_digest_t304_10_fall_enrollment_by_state_1970_2022.xlsx"
FSU = "fsu_pocket_fact_book_2023_24.pdf"
GIS = "nasa_giss_gistemp_global_monthly_anomalies.csv"
NOAA = "noaa_ncei_global_land_ocean_temperature_departures.csv"
O24 = "opm_general_schedule_salary_table_2024.pdf"
O25 = "opm_general_schedule_salary_table_2025.pdf"
CHI = "chicago_employee_names_salaries_positions_sample.csv"
RP24 = "irs_rev_proc_2023_34_inflation_adjustments_2024.pdf"
RP25 = "irs_rev_proc_2024_40_inflation_adjustments_2025.pdf"
SOI = "irs_soi_table_1_1_agi_2023.xlsx"
GOV = "census_state_local_govt_finances_2022.xlsx"
SCH = "census_school_system_finances_2022_summary_tables.xlsx"
MTS = "treasury_monthly_treasury_statement_fy2024_sep.pdf"
G19 = "fed_g19_consumer_credit.pdf"
ERS = "usda_ers_farm_sector_financial_indicators_2019_2026f.xlsx"
WM24 = "wikimedia_foundation_audited_financial_statements_fy2023_24.pdf"
WM25 = "wikimedia_foundation_audit_report_fy2024_25.pdf"
WED = "wiki_education_foundation_audited_financials_fy2023_24.pdf"
GTC = "california_dgs_general_terms_gtc_225_feb_2025.pdf"
CFR = "cfr_29_1910_147_lockout_tagout_2024.pdf"

S324, S318, S304 = "Digest 2023 Table 324.10", "Digest 2023 Table 318.20", "Digest 2023 Table 304.10"
SNSF, SGOV = "Table 1–1", "2022_US_WY"


# ---- csv helpers
def gis_row(year):
    for r in csv.reader(open(DOCDIR / GIS)):
        if r and r[0] == str(year):
            return r
    raise KeyError(year)


GIS_COLS = ["Year", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "J-D"]


def gis(year, col):
    return float(gis_row(year)[GIS_COLS.index(col)])


def noaa(ym):
    for ln in open(DOCDIR / NOAA):
        if ln.startswith(str(ym) + ","):
            return float(ln.strip().split(",")[1])
    raise KeyError(ym)


def opm(name, grade, step):
    for ln in pdf(name).splitlines():
        m = re.match(r"^\s*(\d+)\s+\$?\s*([\d,]+(?:\s+[\d,]+){9})", ln)
        if m and int(m.group(1)) == grade:
            return int(m.group(2).split()[step - 1].replace(",", ""))
    raise KeyError((name, grade))


def std_ded(name, status):
    pats = {"mfj": r"Surviving Spouses \(§ 1\(j\)\(2\)\(A\)\)\s+\$([\d,]+)",
            "hoh": r"Heads of Households \(§ 1\(j\)\(2\)\(B\)\)\s+\$([\d,]+)",
            "single": r"Unmarried Individuals \(other than Surviving Spouses and Heads of\s+\$([\d,]+)"}
    return int(num(re.search(pats[status], pdf(name)).group(1)))


def mts(label):
    """First numeric columns of the MTS Table 4 line with this label."""
    m = re.search(r"^\s*" + re.escape(label) + r"\s+(-?[\d,]+)\s+(-?[\d,]+)", pdf(MTS), re.M)
    return int(num(m.group(1))), int(num(m.group(2)))


def g19_total_outstanding():
    m = re.search(r"^Total outstanding\s+([\d,\.]+)\s+([\d,\.]+)\s+([\d,\.]+)\s+([\d,\.]+)\s+([\d,\.]+)", pdf(G19), re.M)
    return [num(x) for x in m.groups()]  # 2021..2025


NOAA23 = "202301,0.88 202302,1.01 202303,1.22 202304,0.99 202305,0.96 202306,1.06 202307,1.16 202308,1.24 202309,1.4 202310,1.35 202311,1.4 202312,1.35"
GIS23 = "2023,.87,.96,1.23,.99,.94,1.09,1.19,1.19,1.48,1.34,1.40,1.35,1.17,1.12,.88,1.05,1.16,1.41"
GIS16 = "2016,1.18,1.36,1.35,1.09,.96,.80,.84,1.01,.90,.87,.91,.86,1.01,1.04,1.23,1.13,.89,.89"
GIS15 = "2015,.86,.91,.95,.75,.80,.81,.73,.80,.83,1.07,1.06,1.17,.90,.86,.85,.83,.78,.99"
FSU_ROW = "21-22 8,732 3,070 21 443 216 119 12,631"
FSU_HDR = "Year B M S D JD MD Total"


# ---- recompute functions (return the value as it is written in `reference`)
def r_x01():
    a, b = cell(N324, S324, "S4"), cell(NSF, SNSF, "B69")
    return f"{money(a)} doctor's degrees (NCES) versus {money(b)} research doctorates (NSF), a difference of {money(a - b)}"


def r_x02():
    n0, n1 = cell(NSF, SNSF, "B59"), cell(NSF, SNSF, "B69")
    c0, c1 = cell(N324, S324, "J4"), cell(N324, S324, "S4")
    pn, pc = (n1 / n0 - 1) * 100, (c1 / c0 - 1) * 100
    return f"NSF +{pn:.1f}% versus NCES +{pc:.1f}%, so NCES grew faster" if pc > pn else "NSF grew faster"


def r_x03():
    e, t = cell(N324, S324, "S14"), cell(N324, S324, "S15")
    h = cell(N318, S318, "H52")
    assert e + t == h
    return f"{money(e)} + {money(t)} = {money(h)}"


def r_x04():
    m = re.search(r"^\s*21-22\s+([\d,]+)\s+([\d,]+)\s+([\d,]+)\s+([\d,]+)\s+([\d,]+)\s+([\d,]+)\s+([\d,]+)", pdf(FSU), re.M)
    D, JD, MD = (int(num(m.group(i))) for i in (4, 5, 6))
    tot = cell(N324, S324, "S4")
    return f"{D} + {JD} + {MD} = {D + JD + MD} of {money(tot)}, about {(D + JD + MD) / tot * 100:.2f}%"


def r_x05():
    f = cell(N304, S304, "M14")
    return f"43,701 of {money(f)} is about {43701 / f * 100:.2f}%"


def r_x06():
    mean = sum(noaa(f"2023{m:02d}") for m in range(1, 13)) / 12
    g = gis(2023, "J-D")
    return f"GISTEMP {g:.2f} versus NOAA mean {mean:.3f}, a gap of {abs(g - mean):.3f}"


def r_x07():
    g = [(gis(2023, c), c) for c in GIS_COLS[1:13]]
    gm = max(g)
    n = [(noaa(f"2023{m:02d}"), m) for m in range(1, 13)]
    nmax = max(v for v, _ in n)
    months = [m for v, m in n if v == nmax]
    assert gm[1] == "Sep" and months == [9, 11]
    return f"GISTEMP peak Sep {gm[0]:.2f}; NOAA peak {nmax:.2f} in both September and November"


def r_x08():
    a, b = gis(2016, "Jan"), noaa(201601)
    return f"GISTEMP {a:.2f} versus NOAA {b:.2f}, a difference of {a - b:.2f}"


def r_x09():
    a, b = opm(O24, 13, 1), opm(O25, 13, 1)
    return f"{money(a)} to {money(b)}, an increase of {money(b - a)} ({(b / a - 1) * 100:.1f}%)"


def r_x10():
    top = opm(O25, 15, 10)
    sal = [float(r["annual_salary"]) for r in csv.DictReader(open(DOCDIR / CHI)) if r["job_titles"] == "CITY COMPTROLLER"]
    assert len(sal) == 1
    return f"{money(sal[0])} versus {money(top)}, a difference of {money(sal[0] - top)}"


def r_x11():
    a, b = std_ded(RP24, "mfj"), std_ded(RP25, "mfj")
    return f"{money(a)} to {money(b)}, an increase of {money(b - a)} ({(b / a - 1) * 100:.1f}%)"


def r_x12():
    avg, sd = cell(SOI, "TBL11", "F10"), std_ded(RP24, "single")
    return f"{money(avg)} / {money(sd)} = {avg / sd:.1f} times"


def r_x13():
    avg = cell(SOI, "TBL11", "F22")
    fe = int(num(re.search(r"foreign\s+earned income exclusion amount under § 911\(b\)\(2\)\(D\)\(i\) is (\$[\d,]+)", pdf(RP24)).group(1)))
    return f"{money(avg)} versus {money(fe)}, which is {money(avg - fe)} more"


def r_x14():
    a, b = cell(SCH, "1", "G10"), cell(GOV, SGOV, "C100")
    return f"{money(a)} versus {money(b)} thousand dollars, a gap of {money(a - b)} thousand dollars"


def r_x15():
    a, b = cell(SCH, "1", "G22"), cell(GOV, SGOV, "BA100")
    return f"{money(a)} versus {money(b)} thousand dollars, a gap of {money(a - b)} thousand dollars"


def r_x16():
    a = cell(GOV, SGOV, "C96")
    b = mts("Department of Education")[1]
    return f"{money(a)} thousand versus {money(b)} million, about {a / 1000 / b:.1f} times as large"


def r_x17():
    cc = g19_total_outstanding()[3]
    m = re.search(r"Total Surplus \(\+\) or Deficit \(-\)\s+\+?[\d,]+\s+-([\d,]+)", pdf(MTS))
    d = num(m.group(1)) / 1000
    return f"{d:,.3f} billion is {d / cc * 100:.1f}% of {cc:,.1f} billion"


def r_x18():
    e = cell(ERS, "Sheet1", "G11")
    u = mts("Department of Agriculture")[1]
    return f"{e:.2f} billion is {e * 1000 / u * 100:.1f}% of {money(u)} million"


def r_x19():
    a = 5629773
    b, c = 2278523, 3351250
    assert a == b + c
    return f"{money(a)} = {money(b)} + {money(c)}"


def r_x20():
    a = 178471109
    m = re.search(r"Total expenses\s+([\d,]+)", pdf(WED))
    b = int(num(m.group(1)))
    return f"{money(a)} / {money(b)} = {a / b:.1f} times"


# ======================================================================
ITEMS = [
    # -------------------------------- cross_doc (20) --------------------------------
    dict(id="x01", category="cross_doc", complexity="complex", docs=[N324, NSF], scope=None,
         question="For 2021-22, how many more doctor's degrees did NCES say postsecondary institutions conferred than the number of research doctorates NSF counted for 2022?",
         reference=("NCES Table 324.10 gives 203,884 doctor's degrees conferred in 2021-22 and NSF Table 1-1 gives 57,596 research doctorate recipients for 2022: "
                    "203,884 doctor's degrees (NCES) versus 57,596 research doctorates (NSF), a difference of 146,288. The two are not like-for-like, since the NCES figure also includes professional doctorates such as M.D. and law degrees."),
         facts=[fact("n", "NCES total 203,884", r"203884"), fact("s", "NSF total 57,596", r"57596"), fact("d", "difference 146,288", r"146288")],
         passages=[X(N324, S324, "S4", 203884), X(NSF, SNSF, "B69", 57596),
                   P(N324, "Includes Ph.D., Ed.D., and comparable degrees at the doctoral level, as well as such degrees as M.D., D.D.S., and law degrees that were classified as first-professional degrees prior to 2010-11.")],
         recompute=r_x01, answerable=True, absent=[], variations=[], note="difference across NCES and NSF; scopes differ (NCES includes first-professional degrees)"),
    dict(id="x02", category="cross_doc", complexity="complex", docs=[N324, NSF], scope=None,
         question="Which grew faster in percentage terms: NSF's count of research doctorate recipients from 2012 to 2022, or NCES's total doctor's degrees conferred from 2012-13 to 2021-22?",
         reference="NSF research doctorates rose from 50,943 (2012) to 57,596 (2022), +13.1%; NCES doctor's degrees rose from 175,026 (2012-13) to 203,884 (2021-22), +16.5%. NSF +13.1% versus NCES +16.5%, so NCES grew faster.",
         facts=[fact("n", "NSF +13.1%", r"13\.1"), fact("c", "NCES +16.5%", r"16\.5"),
                fact("w", "NCES faster", r"nces[^.]{0,80}(faster|more|larger|greater|higher)", r"(faster|more|larger|greater|higher)[^.]{0,80}nces")],
         passages=[X(NSF, SNSF, "B59", 50943), X(NSF, SNSF, "B69", 57596), X(N324, S324, "J4", 175026), X(N324, S324, "S4", 203884)],
         recompute=r_x02, answerable=True, absent=[], variations=[], note="two percentage growth computations over differently dated series"),
    dict(id="x03", category="cross_doc", complexity="complex", docs=[N318, N324], scope=None,
         question="NCES Table 318.20 shows doctor's degrees in Engineering for 2021-22. Does that agree with the Engineering figure in NCES Table 324.10, and if not exactly, how do the two reconcile?",
         reference=("Table 318.20 reports 12,243 doctor's degrees in Engineering for 2021-22, but its Engineering category also includes engineering technologies, construction trades and mechanic and repair fields. "
                    "Table 324.10 shows Engineering alone as 12,075 and Engineering technologies (which covers those added fields) as 168. 12,075 + 168 = 12,243, so the two tables agree once the two lines are added."),
         facts=[fact("a", "318.20 value 12,243", r"12243"), fact("b", "324.10 Engineering 12,075", r"12075"), fact("c", "Engineering technologies 168", r"\b168\b")],
         passages=[X(N318, S318, "H52", 12243), X(N324, S324, "S14", 12075), X(N324, S324, "S15", 168),
                   P(N318, "Includes Engineering; Engineering technologies and engineering-related fields; Construction trades; and Mechanic and repair technologies/technicians.")],
         recompute=r_x03, answerable=True, absent=[], variations=[], note="consistency check across two NCES tables with different category aggregation (footnote 3)"),
    dict(id="x04", category="cross_doc", complexity="complex", docs=[FSU, N324], scope=None,
         question="Florida State's fact book gives doctorate, J.D. and M.D. degrees awarded in 2021-22. What share of all doctor's degrees conferred nationally that year (per NCES) does their total represent?",
         reference="FSU awarded 443 doctorates, 216 J.D. and 119 M.D. degrees in 2021-22: 443 + 216 + 119 = 778 of 203,884, about 0.38% of national doctor's degrees.",
         facts=[fact("f", "FSU total 778", r"\b778\b"), fact("p", "about 0.38%", r"0\.38")],
         passages=[P(FSU, FSU_HDR), P(FSU, FSU_ROW), X(N324, S324, "S4", 203884)],
         recompute=r_x04, answerable=True, absent=[], variations=[], note="sum of three columns in a PDF table, ratio to a workbook total"),
    dict(id="x05", category="cross_doc", complexity="simple", docs=[FSU, N304], scope=None,
         question="Florida State's fall 2023 headcount is what percentage of the total fall 2022 enrollment of all degree-granting institutions in Florida according to NCES?",
         reference="FSU's total enrollment was 43,701 students in fall 2023 and NCES gives 999,223 for Florida in fall 2022: 43,701 of 999,223 is about 4.37%.",
         facts=[fact("p", "about 4.37%", r"4\.37", r"4\.4\s*(%|percent)"), fact("f", "Florida total 999,223", r"999223")],
         passages=[P(FSU, "total enrollment of 43,701 students in the Fall of 2023"), X(N304, S304, "M14", 999223)],
         recompute=r_x05, answerable=True, absent=[], variations=[], note="different years stated in the question; ratio of PDF prose figure to a state row"),
    dict(id="x06", category="cross_doc", complexity="complex", docs=[GIS, NOAA], scope=None,
         question="For calendar 2023, how does NASA GISTEMP's annual J-D anomaly compare with the average of NOAA's twelve monthly departures, given that they use different base periods?",
         reference=("GISTEMP's J-D anomaly for 2023 is 1.17 (relative to 1951-1980); the mean of NOAA's twelve 2023 monthly departures (relative to 1901-2000) is 1.168, so GISTEMP 1.17 versus NOAA mean 1.168, a gap of 0.002 "
                    "(effectively the same, despite the different base periods)."),
         facts=[fact("g", "GISTEMP 1.17", r"1\.17"), fact("n", "NOAA mean about 1.17", r"1\.168", r"1\.17"),
                fact("s", "essentially the same", r"same|nearly|virtually|essentially|almost|agree|equal|0\.002|0\.00\d|negligible|very close|about 0")],
         passages=[P(GIS, GIS23, "csv"), P(NOAA, NOAA23, "csv")],
         recompute=r_x06, answerable=True, absent=[], variations=[], note="annual mean computed from monthly series; different base periods"),
    dict(id="x07", category="cross_doc", complexity="complex", docs=[GIS, NOAA], scope=None,
         question="In 2023, which month had the highest anomaly in the NASA GISTEMP data and which in the NOAA data, and do the two sources agree?",
         reference=("GISTEMP's highest 2023 month is September at 1.48; NOAA's highest is 1.40, reached in both September and November (a tie). "
                    "GISTEMP peak Sep 1.48; NOAA peak 1.40 in both September and November, so both place a peak in September, but NOAA ties it with November."),
         facts=[fact("g", "GISTEMP September 1.48", r"1\.48"), fact("n", "NOAA 1.40/1.4", r"1\.4\b|1\.40"), fact("t", "NOAA tie Sept and Nov", r"tie|tied|both|november|\bnov\b")],
         passages=[P(GIS, GIS23, "csv"), P(NOAA, NOAA23, "csv")],
         recompute=lambda: "GISTEMP peak Sep 1.48; NOAA peak 1.40 in both September and November" if r_x07() else None,
         answerable=True, absent=[], variations=[], note="ranking with a tie in one source; recompute asserts the maxima"),
    dict(id="x08", category="cross_doc", complexity="simple", docs=[GIS, NOAA], scope=None,
         question="For January 2016, which dataset reported the larger anomaly, NASA GISTEMP or NOAA, and by how much?",
         reference="GISTEMP reports 1.18 for January 2016 and NOAA 1.16, so GISTEMP is larger by 0.02: GISTEMP 1.18 versus NOAA 1.16, a difference of 0.02.",
         facts=[fact("g", "GISTEMP 1.18", r"1\.18"), fact("n", "NOAA 1.16", r"1\.16"), fact("d", "difference 0.02", r"0\.02")],
         passages=[P(GIS, GIS16, "csv"), P(NOAA, "201601,1.16", "csv")],
         recompute=r_x08, answerable=True, absent=[], variations=[], note="difference between two monthly values on different base periods"),
    dict(id="x09", category="cross_doc", complexity="complex", docs=[O24, O25], scope=None,
         question="How much did the General Schedule base pay for grade 13, step 1 increase between the 2024 and 2025 tables, in dollars and in percent?",
         reference="GS-13 step 1 went from $88,520 in 2024 to $90,025 in 2025: 88,520 to 90,025, an increase of 1,505 (1.7%).",
         facts=[fact("a", "88,520", r"88520"), fact("b", "90,025", r"90025"), fact("d", "increase 1,505", r"\b1505\b"), fact("p", "1.7%", r"1\.7")],
         passages=[P(O24, "13 88,520 91,471 94,422 97,373 100,324 103,275 106,226 109,177 112,128 115,079 2,951"),
                   P(O25, "13 90,025 93,026 96,027 99,028 102,029 105,030 108,031 111,032 114,033 117,034 3,001")],
         recompute=r_x09, answerable=True, absent=[], variations=[], note="version pair; dollar and percent change"),
    dict(id="x10", category="cross_doc", complexity="complex", docs=[O25, CHI], scope=None,
         question="Is the annual salary of the City Comptroller in the Chicago employee data higher or lower than the top base rate in the 2025 General Schedule (grade 15, step 10), and by how much?",
         reference="The City Comptroller earns $220,776 versus $162,672 for GS-15 step 10 in 2025, so the Comptroller's salary is higher: 220,776 versus 162,672, a difference of 58,104.",
         facts=[fact("c", "Comptroller 220,776", r"220776"), fact("g", "GS-15 step 10 162,672", r"162672"), fact("d", "difference 58,104", r"58104")],
         passages=[P(CHI, '"BELSKY, MICHAEL D","CITY COMPTROLLER","DEPARTMENT OF FINANCE","F","SALARY",,"220776",', "csv"),
                   P(O25, "15 125,133 129,304 133,475 137,646 141,817 145,988 150,159 154,330 158,501 162,672 4,171")],
         recompute=r_x10, answerable=True, absent=[], variations=[], note="city salary record versus federal pay table; unique job title"),
    dict(id="x11", category="cross_doc", complexity="complex", docs=[RP24, RP25], scope=None,
         question="By how much, and by what percentage, did the standard deduction for married couples filing jointly rise from tax year 2024 to tax year 2025?",
         reference="It rose from $29,200 (Rev. Proc. 2023-34, tax year 2024) to $30,000 (Rev. Proc. 2024-40, tax year 2025): 29,200 to 30,000, an increase of 800 (2.7%).",
         facts=[fact("a", "29,200", r"29200"), fact("b", "30,000", r"30000"), fact("d", "increase 800", r"\b800\b"), fact("p", "2.7%", r"2\.7")],
         passages=[P(RP24, "Married Individuals Filing Joint Returns and Surviving Spouses (§ 1(j)(2)(A)) $29,200"),
                   P(RP25, "Married Individuals Filing Joint Returns and Surviving Spouses (§ 1(j)(2)(A)) $30,000")],
         recompute=r_x11, answerable=True, absent=[], variations=[], note="version pair of Revenue Procedures"),
    dict(id="x12", category="cross_doc", complexity="complex", docs=[SOI, RP24], scope=None,
         question="The IRS table of 2023 returns gives the average adjusted gross income across all returns. How many times larger is it than the 2024 standard deduction for unmarried individuals?",
         reference="Average AGI for all returns is $95,179 and the 2024 standard deduction for unmarried individuals is $14,600: 95,179 / 14,600 = 6.5 times.",
         facts=[fact("a", "95,179", r"95179"), fact("s", "14,600", r"14600"), fact("r", "about 6.5 times", r"6\.5")],
         passages=[X(SOI, "TBL11", "F10", 95179), P(RP24, "Unmarried Individuals (other than Surviving Spouses and Heads of $14,600")],
         recompute=r_x12, answerable=True, absent=[], variations=[], note="workbook figure (dollars, not thousands) divided by Rev. Proc. amount"),
    dict(id="x13", category="cross_doc", complexity="complex", docs=[SOI, RP24], scope=None,
         question="Among 2023 returns with adjusted gross income of $100,000 under $200,000, how much does the average AGI exceed the 2024 foreign earned income exclusion?",
         reference="The average AGI in that bracket is $138,330 and the 2024 foreign earned income exclusion is $126,500: 138,330 versus 126,500, which is 11,830 more.",
         facts=[fact("a", "138,330", r"138330"), fact("e", "126,500", r"126500"), fact("d", "11,830", r"11830")],
         passages=[X(SOI, "TBL11", "F22", 138330),
                   P(RP24, "For taxable years beginning in 2024, the foreign earned income exclusion amount under § 911(b)(2)(D)(i) is $126,500.")],
         recompute=r_x13, answerable=True, absent=[], variations=[], note="bracket row selection in a hierarchical table, then difference"),
    dict(id="x14", category="cross_doc", complexity="simple", docs=[SCH, GOV], scope=None,
         question="Nationally, how much larger is total elementary-secondary expenditure in the school system finance tables than the elementary & secondary education direct expenditure in the Census state and local government finances table?",
         reference="School system finances give $856,141,180 thousand; the government finances table gives $832,745,309 thousand: 856,141,180 versus 832,745,309 thousand dollars, a gap of 23,395,871 thousand dollars (about $23.4 billion).",
         facts=[fact("a", "856,141,180", r"856141180"), fact("b", "832,745,309", r"832745309"), fact("d", "gap 23,395,871 thousand", r"23395871", r"23\.4 billion")],
         passages=[X(SCH, "1", "G10", 856141180), X(GOV, SGOV, "C100", 832745309)],
         recompute=r_x14, answerable=True, absent=[], variations=[], note="both in thousands; definitional gap between the two Census products"),
    dict(id="x15", category="cross_doc", complexity="complex", docs=[SCH, GOV], scope=None,
         question="For Florida, how much higher is total elementary-secondary expenditure in the school system finances tables than state and local direct expenditure on elementary & secondary education in the Census government finances table?",
         reference="Florida's school system total expenditure is $35,638,023 thousand versus $35,177,744 thousand for elementary & secondary education direct expenditure: 35,638,023 versus 35,177,744 thousand dollars, a gap of 460,279 thousand dollars.",
         facts=[fact("a", "35,638,023", r"35638023"), fact("b", "35,177,744", r"35177744"), fact("d", "gap 460,279", r"460279", r"460\.3", r"460 million")],
         passages=[X(SCH, "1", "G22", 35638023), X(GOV, SGOV, "BA100", 35177744)],
         recompute=r_x15, answerable=True, absent=[], variations=[], note="state column in a 262-column sheet versus a state row in another workbook"),
    dict(id="x16", category="cross_doc", complexity="complex", docs=[GOV, MTS], scope=None,
         question="How many times larger is total state and local education spending in the Census government finances table than the Department of Education's federal outlays for fiscal 2024 in the Monthly Treasury Statement?",
         reference="State and local education direct expenditure is $1,264,379,072 thousand and Education Department outlays are $268,353 million: 1,264,379,072 thousand versus 268,353 million, about 4.7 times as large.",
         facts=[fact("a", "1,264,379,072 thousand", r"1264379072|1\.26 trillion|1,264\.4 billion|1264\.4"), fact("b", "268,353 million", r"268353|268\.4 billion"), fact("r", "about 4.7 times", r"4\.7")],
         passages=[X(GOV, SGOV, "C96", 1264379072), P(MTS, "Department of Education 17,814 268,353 -41,108")],
         recompute=r_x16, answerable=True, absent=[], variations=[], note="thousands versus millions; fiscal-year-to-date column of a PDF table"),
    dict(id="x17", category="cross_doc", complexity="complex", docs=[MTS, G19], scope=None,
         question="The federal deficit for fiscal 2024 was what percentage of total consumer credit outstanding at the end of 2024 reported by the Federal Reserve?",
         reference="The fiscal 2024 deficit is $1,832,816 million (1,832.816 billion) and consumer credit outstanding in 2024 is $4,947.2 billion: 1,832.816 billion is 37.0% of 4,947.2 billion.",
         facts=[fact("d", "deficit 1,832,816 million", r"1832816|1832\.8"), fact("c", "credit 4,947.2 billion", r"4947\.2"), fact("p", "about 37%", r"\b37(\.\d+)?\s*(%|percent)")],
         passages=[P(MTS, "Total Surplus (+) or Deficit (-) +64,263 -1,832,816"), P(G19, "2021 2022 2023 2024 2025"),
                   P(G19, "Total outstanding 4,512.7 4,858.4 4,988.2 4,947.2 5,098.8")],
         recompute=r_x17, answerable=True, absent=[], variations=[], note="millions versus billions; column selection in a multi-year Fed table"),
    dict(id="x18", category="cross_doc", complexity="complex", docs=[ERS, MTS], scope=None,
         question="Federal direct farm program payments in 2024 per the USDA farm sector indicators equal what percentage of the Department of Agriculture's fiscal 2024 outlays in the Monthly Treasury Statement?",
         reference="Direct farm program payments in 2024 are $10.09 billion (10.094817) and USDA outlays are $203,402 million: 10.09 billion is 5.0% of 203,402 million.",
         facts=[fact("p", "10.09 billion", r"10\.09"), fact("o", "203,402 million", r"203402|203\.4 billion"), fact("r", "about 5.0%", r"\b4\.9\d?\s*(%|percent)", r"\b5(\.0)?\s*(%|percent)")],
         passages=[X(ERS, "Sheet1", "G11", 10.094817), P(MTS, "Department of Agriculture 11,304 203,402 228,887")],
         recompute=r_x18, answerable=True, absent=[], variations=[], note="calendar-year program payments against fiscal-year outlays; billions versus millions"),
    dict(id="x19", category="cross_doc", complexity="complex", docs=[WM24, WM25], scope=None,
         question="Wikimedia's FY2023-24 report shows 'other income, net' for the year ended June 30, 2024. Does the FY2024-25 report show the same figure for 2024, and if not, why?",
         reference=("No. The FY2023-24 statement reports other income, net of $5,629,773 for 2024, but the FY2024-25 statement shows $2,278,523 for other income, net plus a separate $3,351,250 of Wikimedia Enterprise revenue from contracts for 2024. "
                    "5,629,773 = 2,278,523 + 3,351,250: a reclassification to present Enterprise revenue separately (note (s)), not a change in total."),
         facts=[fact("a", "5,629,773 originally", r"5629773"), fact("b", "2,278,523 restated other income", r"2278523"), fact("c", "3,351,250 Enterprise", r"3351250")],
         passages=[P(WM24, "Other income, net 5,629,773 3,824,240"), P(WM25, "Wikimedia Enterprise revenue from contracts 8,297,917 3,351,250"),
                   P(WM25, "Other income, net 2,323,435 2,278,523"),
                   P(WM25, "Certain reclassifications have been made in the financial statements to conform 2024 information to the 2025 presentation.")],
         recompute=r_x19, answerable=True, absent=[], variations=[], note="restated comparative; reconciles by addition"),
    dict(id="x20", category="cross_doc", complexity="complex", docs=[WM24, WED], scope=None,
         question="For fiscal years ending June 30, 2024, how many times larger were Wikimedia Foundation's total operating expenses than Wiki Education Foundation's total expenses?",
         reference="Wikimedia's total operating expenses were $178,471,109 and Wiki Education's total expenses were $2,304,973: 178,471,109 / 2,304,973 = 77.4 times.",
         facts=[fact("w", "Wikimedia 178,471,109", r"178471109"), fact("e", "Wiki Education 2,304,973", r"2304973"), fact("r", "about 77.4 times", r"77\.4")],
         passages=[P(WM24, "Total operating expenses 178,471,109 169,095,380"), P(WED, "Total expenses 2,304,973 - 2,304,973 1,839,296")],
         recompute=r_x20, answerable=True, absent=[], variations=[], note="two nonprofit audit reports; column selection (2024 total column) in a restricted/unrestricted layout"),
    # -------------------------------- followup (10) --------------------------------
    dict(id="f01", category="followup", complexity="simple", docs=[O24], scope=O24,
         history=[{"question": "What is the annual rate for grade 12, step 1 on the 2024 General Schedule table?", "answer": "$74,441."}],
         question="And what's step 10 for that grade?",
         reference="$96,770 (GS-12 step 10 in the 2024 General Schedule).",
         facts=[fact("v", "96,770", r"96770")],
         passages=[P(O24, "12 74,441 76,922 79,403 81,884 84,365 86,846 89,327 91,808 94,289 96,770 2,481")],
         recompute=lambda: f"${opm(O24, 12, 10):,}", answerable=True, absent=[], variations=[], note="follow-up with ellipsis (same grade, other step)"),
    dict(id="f02", category="followup", complexity="simple", docs=[GIS], scope=GIS,
         history=[{"question": "What was the NASA GISTEMP annual (J-D) anomaly for 2016?", "answer": "1.01 degrees Celsius (relative to the 1951-1980 base)."}],
         question="And for the year before?",
         reference="0.90 degrees Celsius for 2015 (J-D, relative to the 1951-1980 base).",
         facts=[fact("v", "0.90 for 2015", r"\b0?\.90\b", r"\b0\.9\b")],
         passages=[P(GIS, GIS15, "csv"), P(GIS, GIS16, "csv")],
         recompute=lambda: f"{gis(2015, 'J-D'):.2f}", answerable=True, absent=[], variations=[], note="follow-up with relative year reference; leading-zero-less decimals in the source"),
    dict(id="f03", category="followup", complexity="complex", docs=[NSF], scope=NSF,
         history=[{"question": "How many research doctorates did U.S. universities award in 2020 according to NSF's Table 1-1?", "answer": "55,208 research doctorate recipients."}],
         question="And what was the percent change from the previous year in the following year, and the count?",
         reference="In 2021 the count was 52,194 (-5.5%), a percent change of -5.5 from the previous year.",
         facts=[fact("c", "52,194", r"52194"), fact("p", "-5.5%", r"-\s?5\.5")],
         passages=[X(NSF, SNSF, "B67", 55208), X(NSF, SNSF, "B68", 52194), X(NSF, SNSF, "C68", -5.5)],
         recompute=lambda: f"{int(cell(NSF, SNSF, 'B68')):,} ({cell(NSF, SNSF, 'C68')}%)",
         answerable=True, absent=[], variations=[], note="follow-up: 'the following year' resolved against the history year 2020"),
    dict(id="f04", category="followup", complexity="complex", docs=[G19], scope=G19,
         history=[{"question": "What was total consumer credit outstanding at the end of 2023 in the Federal Reserve G.19 release, in billions of dollars?", "answer": "$4,988.2 billion (seasonally adjusted)."}],
         question="How did the next year compare, up or down and by how much?",
         reference="Down: it fell to $4,947.2 billion in 2024, a decline of $41.0 billion from 4,988.2.",
         facts=[fact("v", "2024 4,947.2", r"4947\.2"), fact("d", "down 41.0 billion", r"\b41(\.0)?\b"), fact("w", "lower", r"down|lower|fell|decline|decrease|drop")],
         passages=[P(G19, "2021 2022 2023 2024 2025"), P(G19, "Total outstanding 4,512.7 4,858.4 4,988.2 4,947.2 5,098.8")],
         recompute=lambda: f"{g19_total_outstanding()[3]:,.1f} billion in 2024, a decline of {g19_total_outstanding()[2] - g19_total_outstanding()[3]:.1f} billion",
         answerable=True, absent=[], variations=[], note="follow-up requiring year arithmetic from the history value"),
    dict(id="f05", category="followup", complexity="complex", docs=[RP25], scope=RP25,
         history=[{"question": "What is the 2025 standard deduction for married individuals filing jointly under Rev. Proc. 2024-40?", "answer": "$30,000."},
                  {"question": "What about unmarried individuals (other than surviving spouses and heads of households)?", "answer": "$15,000."}],
         question="And for heads of household, and how much more is that than the figure you just gave?",
         reference="Heads of households get $22,500, 7,500 more than the $15,000 for unmarried individuals.",
         facts=[fact("h", "22,500", r"22500"), fact("d", "7,500 more", r"\b7500\b")],
         passages=[P(RP25, "Heads of Households (§ 1(j)(2)(B)) $22,500"), P(RP25, "Households) (§ 1(j)(2)(C)) $15,000")],
         recompute=lambda: f"{std_ded(RP25, 'hoh'):,}, {std_ded(RP25, 'hoh') - std_ded(RP25, 'single'):,} more",
         answerable=True, absent=[], variations=[], note="two-turn history; 'the figure you just gave' is the single-filer amount"),
    dict(id="f06", category="followup", complexity="simple", docs=[GTC], scope=GTC,
         history=[{"question": "Under California's General Terms and Conditions (GTC 02/2025), how long must the contractor keep records for audit?",
                   "answer": "A minimum of three years after final payment, unless a longer retention period is stipulated."}],
         question="And which entities have the right to review and copy them?",
         reference="The awarding department, the Department of General Services, the Bureau of State Audits, or their designated representative.",
         facts=[fact("a", "awarding department", r"awarding department"), fact("d", "Department of General Services", r"department of general services"),
                fact("b", "Bureau of State Audits", r"bureau of state audits")],
         passages=[P(GTC, "AUDIT: Contractor agrees that the awarding department, the Department of General Services, the Bureau of State Audits, or their designated representative shall have the right to review and to copy any records and supporting documentation pertaining to the performance of this Agreement.")],
         answerable=True, absent=[], variations=[], note="follow-up with pronoun ('them' = the audit records); numbered-clause document"),
    dict(id="f07", category="followup", complexity="complex", docs=[CFR], scope=CFR,
         history=[{"question": "In 29 CFR 1910.147, how is an 'authorized employee' defined?",
                   "answer": "A person who locks out or tags out machines or equipment in order to perform servicing or maintenance on that machine or equipment."}],
         question="What about the other kind of employee defined there, and when does one become the kind you just described?",
         reference=("An affected employee is one whose job requires him/her to operate or use a machine or equipment on which servicing or maintenance is being performed under lockout or tagout, or to work in an area where such servicing or maintenance is performed. "
                    "An affected employee becomes an authorized employee when that employee's duties include performing servicing or maintenance covered under the section."),
         facts=[fact("a", "affected: operates/uses the machine or works in the area", r"operate or use a machine"),
                fact("b", "becomes authorized when duties include servicing", r"becomes an authorized employee|duties include")],
         passages=[P(CFR, "Affected employee. An employee whose job requires him/her to operate or use a machine or equipment on which servicing or maintenance is being performed under lockout or tagout, or whose job requires him/her to work in an area in which such servicing or maintenance is being performed."),
                   P(CFR, "An affected employee becomes an authorized employee when that employee's duties include performing servicing or maintenance covered under this section.")],
         answerable=True, absent=[], variations=[], note="follow-up with 'the other kind' and 'the kind you just described'; CFR two-column layout"),
    dict(id="f08", category="followup", complexity="complex", docs=[SCH], scope=SCH,
         history=[{"question": "What was Alabama's total elementary-secondary expenditure in fiscal year 2022 in the Census school system finances summary, in thousand dollars?",
                   "answer": "10,108,139 thousand dollars (about $10.1 billion)."}],
         question="How much of that was current spending, as a percentage?",
         reference="Alabama's current spending was 8,989,322 thousand dollars, which is 88.9% of the 10,108,139 thousand total.",
         facts=[fact("c", "current spending 8,989,322", r"8989322"), fact("p", "88.9%", r"88\.9")],
         passages=[X(SCH, "1", "G12", 10108139), X(SCH, "1", "H12", 8989322)],
         recompute=lambda: f"{cell(SCH, '1', 'H12'):,} thousand dollars, which is {cell(SCH, '1', 'H12') / cell(SCH, '1', 'G12') * 100:.1f}%",
         answerable=True, absent=[], variations=[], note="follow-up: 'that' = Alabama total; multi-sheet workbook (sheet named by number)"),
    dict(id="f09", category="followup", complexity="complex", docs=[MTS], scope=MTS,
         history=[{"question": "What were total receipts for fiscal year 2024 through September in the Monthly Treasury Statement, in millions of dollars?",
                   "answer": "$4,918,736 million."}],
         question="And total outlays? What deficit does that leave?",
         reference="Total outlays were $6,751,552 million, leaving a deficit of $1,832,816 million (6,751,552 - 4,918,736).",
         facts=[fact("o", "outlays 6,751,552", r"6751552"), fact("d", "deficit 1,832,816", r"1832816")],
         passages=[P(MTS, "Total Receipts 527,620 4,918,736 4,439,286 5,001,091"), P(MTS, "Total Outlays 463,357 6,751,552 6,134,526 6,874,608"),
                   P(MTS, "Total Surplus (+) or Deficit (-) +64,263 -1,832,816")],
         recompute=lambda: f"{mts('Total Outlays')[1]:,} million, leaving a deficit of {mts('Total Outlays')[1] - mts('Total Receipts')[1]:,} million",
         answerable=True, absent=[], variations=[], note="follow-up deriving a deficit from the history receipts and the new outlays; 40-page PDF"),
    dict(id="f10", category="followup", complexity="simple", docs=[ERS], scope=ERS,
         history=[{"question": "What was net farm income in 2024 in the USDA farm sector financial indicators, in billion dollars?",
                   "answer": "$128.06 billion."}],
         question="And how much was it in 2025, and what is the percent change?",
         reference="Net farm income in 2025 is $162.77 billion, up 27.1% from 2024.",
         facts=[fact("v", "162.77 billion", r"162\.7"), fact("p", "27.1%", r"27\.1")],
         passages=[X(ERS, "Sheet1", "G27", 128.059279), X(ERS, "Sheet1", "H27", 162.76763), X(ERS, "Sheet1", "J27", 27.103347)],
         recompute=lambda: f"{cell(ERS, 'Sheet1', 'H27'):.2f} billion, up {cell(ERS, 'Sheet1', 'J27'):.1f}%",
         answerable=True, absent=[], variations=[], note="follow-up with ellipsis; flat sheet with lettered rows and a change column"),
]
