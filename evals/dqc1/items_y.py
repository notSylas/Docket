# ruff: noqa: C408
"""DQC-1 items, part y: 20 pdf_table (p01-p20, answerable) + 5 conflict controls (c01-c05, version pairs; answerable form).
Every computed value is produced by a recompute callable that reads the document with pdftotext (the reference text is built
from the same callable). AI-prepared, not human-validated."""
import functools
import re
import subprocess
from pathlib import Path

DD = Path(__file__).resolve().parents[2] / "local-archive" / "dqc1-2026-12-06" / "documents"

G19, G17, MTS = "fed_g19_consumer_credit.pdf", "fed_g17_industrial_production.pdf", "treasury_monthly_treasury_statement_fy2024_sep.pdf"
OPM24, OPM25 = "opm_general_schedule_salary_table_2024.pdf", "opm_general_schedule_salary_table_2025.pdf"
RPV24, RPV25 = "rpv_master_schedule_of_fees_fy2024_25.pdf", "rpv_master_schedule_of_fees_fy2025_26.pdf"
WM24, WM25 = "wikimedia_foundation_audited_financial_statements_fy2023_24.pdf", "wikimedia_foundation_audit_report_fy2024_25.pdf"
WEF, FSU = "wiki_education_foundation_audited_financials_fy2023_24.pdf", "fsu_pocket_fact_book_2023_24.pdf"
IRS23, IRS24 = "irs_rev_proc_2023_34_inflation_adjustments_2024.pdf", "irs_rev_proc_2024_40_inflation_adjustments_2025.pdf"
NJ25, NJ26 = "nj_combined_standard_terms_and_conditions_rev_2025_06_03.pdf", "nj_combined_standard_terms_and_conditions_rev_2026_10_21.pdf"


# ------------------------------------------------------------------ helpers (read the documents)
@functools.lru_cache(maxsize=None)
def pages(doc):
    out = subprocess.run(["pdftotext", "-layout", str(DD / doc), "-"], capture_output=True, check=True, text=True).stdout
    return out.split("\f")


def line(doc, page, pat, nth=0):
    """nth line (stripped) on a 1-based page whose text matches regex `pat`."""
    hits = [ln.strip() for ln in pages(doc)[page - 1].splitlines() if re.search(pat, ln)]
    return hits[nth]


def tok(ln):
    """value tokens of a table row (label = text before the first run of 2+ spaces); '$' tokens dropped."""
    parts = re.split(r"\s{2,}", ln.strip(), maxsplit=1)
    return [t for t in (parts[1].split() if len(parts) > 1 else []) if t != "$"]


def n(x):
    x = x.replace(",", "").replace("$", "")
    neg = x.startswith("(") and x.endswith(")")
    x = x.strip("()")
    try:
        return -float(x) if neg else float(x)
    except ValueError:
        return None  # '......' (no transactions), '(**)' (less than 500 thousand), '—'



def vals(doc, page, pat, nth=0):
    return [n(t) for t in tok(line(doc, page, pat, nth))]


def fact(i, text, *patterns):
    return {"id": i, "text": text, "any": list(patterns)}


def P(doc, text):
    return {"doc": doc, "text": text, "kind": "text"}


def item(id, doc, question, ref, facts, passages, complexity="complex", note="", computed=True, docs=None, category="pdf_table", scope=None, **kw):
    d = dict(id=id, category=category, complexity=complexity, docs=docs or [doc], scope=scope, answerable=True, question=question,
             reference=ref(), facts=facts, passages=passages, variations=[], note=note, **kw)
    if computed:
        d["recompute"] = ref
    return d


def money(x):
    return f"{x:,.0f}"


ITEMS = []

# ================================================================== pdf_table
# ---- p01 G.19 seasonally adjusted total outstanding (page 1 vs NSA on page 2)
ITEMS.append(item(
    "p01", G19,
    "In the Federal Reserve's G.19 consumer credit release for September 2026, what was total consumer credit outstanding at the end of September on a seasonally adjusted basis, in billions of dollars?",
    lambda: f"${vals(G19, 1, r'^\s*Total outstanding')[12]:,.1f} billion (seasonally adjusted, September 2026; the September column is marked preliminary).",
    [fact("v", "total outstanding Sept 2026 SA", r"5224\.4")],
    [P(G19, line(G19, 1, r"^\s*Total outstanding"))], complexity="simple", scope=G19,
    note="page 1 is seasonally adjusted (5,224.4); the not-seasonally-adjusted Total on page 2 is 5,192.1 (hazard)"))

# ---- p02 G.19 NSA share held by the federal government
def _p02():
    tot = vals(G19, 2, r"^\s*Total\s+4,512")[12]
    fed = vals(G19, 2, r"^\s*Federal government7", 0)[12]
    return tot, fed, fed / tot * 100


ITEMS.append(item(
    "p02", G19,
    "In the G.19's not-seasonally-adjusted levels table, what share of total consumer credit outstanding at the end of September 2026 was held by the federal government?",
    lambda: (f"About {_p02()[2]:.1f} percent ({_p02()[2]:.2f}%): federal government holdings of {_p02()[1]:,.1f} billion divided by total "
             f"consumer credit outstanding of {_p02()[0]:,.1f} billion (not seasonally adjusted, September 2026)."),
    [fact("share", "share ~31.4-31.5 percent", r"31\.[45]\d?"), fact("fed", "federal holdings 1,632.9", r"1632\.9"), fact("tot", "total 5,192.1 NSA", r"5192\.1")],
    [P(G19, line(G19, 2, r"^\s*Total\s+4,512")), P(G19, line(G19, 2, r"^\s*Federal government7", 0))], scope=G19,
    note="share requires the NSA total (5,192.1) not the SA total (5,224.4); Federal government appears twice (major holders, and under nonrevolving)"))

# ---- p03 G.19 '...' not-applicable convention
ITEMS.append(item(
    "p03", G19,
    "What does the G.19 not-seasonally-adjusted levels table show for the federal government's revolving credit outstanding in September 2026?",
    lambda: "No amount: the entry is '...', which the release defines as 'not applicable' (it is not a zero or a missing value); the federal government's holdings appear under nonrevolving credit ($1,632.9 billion in September 2026).",
    [fact("na", "entry is '...' = not applicable (no number)", r"not applicable", r"n/?a\b(?!\.)[^.]{0,20}not applicable")],
    [P(G19, line(G19, 2, r"^\s*Federal government7\s+\.\.\.")), P(G19, "r=revised. p=preliminary. n.a.=not available. ...=not applicable.")],
    complexity="simple", scope=G19, computed=False,
    note="'...' means not applicable, distinct from 'n.a.' (not available)"))

# ---- p04 G.17 previous estimates row
ITEMS.append(item(
    "p04", G17,
    "In the Federal Reserve's G.17 release dated November 17, 2026, how did the revised August 2026 total industrial production index compare with its previous estimate, and what was the revised monthly percent change for August?",
    lambda: (f"The revised August total index is {vals(G17, 1, r'^\s*Total index')[3]:.1f} (2017=100) versus a previous estimate of "
             f"{vals(G17, 1, r'^\s*Previous estimates', 0)[3]:.1f}, i.e. {vals(G17, 1, r'^\s*Previous estimates', 0)[3] - vals(G17, 1, r'^\s*Total index')[3]:.1f} points lower after revision; "
             f"the revised August monthly change is {vals(G17, 1, r'^\s*Total index')[9]:.1f} percent (previously {vals(G17, 1, r'^\s*Previous estimates', 0)[8]:+.1f})."),
    [fact("rev", "revised Aug index 103.1", r"103\.1\b"), fact("prev", "previous estimate 103.3", r"103\.3\b"),
     fact("diff", "0.2 lower", r"0?\.2\b"), fact("chg", "revised Aug change -0.1", r"-\s?0?\.1\b", r"(decline|decrease|fell|down|drop)[^.]{0,40}0?\.1\b")],
    [P(G17, line(G17, 1, r"^\s*Total index")), P(G17, line(G17, 1, r"^\s*Previous estimates", 0))], scope=G17,
    note="'Previous estimates' row sits directly under 'Total index'; columns are May..Oct index then May..Oct percent change"))

# ---- p05 G.17 manufacturing capacity utilization vs long-run average
ITEMS.append(item(
    "p05", G17,
    "In the G.17 release's capacity utilization section, what was manufacturing capacity utilization in October 2026, and how many percentage points below its 1972-2025 average was that?",
    lambda: (f"{vals(G17, 1, r'^\s*Manufacturing \(see note', 1)[11]:.1f} percent in October 2026 (preliminary), versus a 1972-2025 average of "
             f"{vals(G17, 1, r'^\s*Manufacturing \(see note', 1)[0]:.1f}: {vals(G17, 1, r'^\s*Manufacturing \(see note', 1)[0] - vals(G17, 1, r'^\s*Manufacturing \(see note', 1)[11]:.1f} percentage points below."),
    [fact("cu", "76.0 percent", r"76\.0"), fact("gap", "2.2 points below", r"2\.2\b")],
    [P(G17, line(G17, 1, r"^\s*Manufacturing \(see note", 1))], complexity="simple", scope=G17,
    note="'Manufacturing (see note below)' appears in both the index and the capacity block; the second occurrence is capacity utilization"))

# ---- p06 G.17 Table 2 nested sub-aggregate weights
ITEMS.append(item(
    "p06", G17,
    "In Table 2 of the G.17 release, what are the 2025 proportions listed for computers and peripheral equipment, communications equipment, and semiconductors and related electronic components, and do they add up to the proportion shown for selected high-technology industries?",
    lambda: (f"Computers and peripheral equipment {vals(G17, 8, r'^\s*Computers and peripheral')[1]:.2f}, communications equipment {vals(G17, 8, r'^\s*Communications equipment')[1]:.2f}, "
             f"semiconductors and related electronic components {vals(G17, 8, r'^\s*electronic components')[1]:.2f}; their sum "
             f"{vals(G17, 8, r'^\s*Computers and peripheral')[1] + vals(G17, 8, r'^\s*Communications equipment')[1] + vals(G17, 8, r'^\s*electronic components')[1]:.2f} "
             f"equals the {vals(G17, 8, r'^\s*Selected high-technology')[0]:.2f} shown for selected high-technology industries."),
    [fact("c", "0.21", r"(?<!\d)0?\.21\b"), fact("m", "0.45", r"(?<!\d)0?\.45\b"), fact("s", "1.49", r"1\.49\b"), fact("t", "sum 2.15 matches", r"2\.15\b")],
    [P(G17, line(G17, 8, r"^\s*Selected high-technology")), P(G17, line(G17, 8, r"^\s*Computers and peripheral")),
     P(G17, line(G17, 8, r"^\s*Communications equipment")), P(G17, line(G17, 8, r"^\s*electronic components"))], scope=G17,
    note="nested group: three NAICS detail rows (the semiconductor label wraps onto two lines) sum to the group row; first value after the NAICS code is the 2025 proportion"))

# ---- p07 MTS Table 1 sign convention
ITEMS.append(item(
    "p07", MTS,
    "In Table 1 of the Monthly Treasury Statement for September 2024, what were receipts, outlays and the deficit/surplus figure for September 2024, and was the month a deficit or a surplus?",
    lambda: (f"Receipts ${vals(MTS, 5, r'^\s*September', 1)[0]:,.0f} million, outlays ${vals(MTS, 5, r'^\s*September', 1)[1]:,.0f} million; the Deficit/Surplus (-) column shows "
             f"{vals(MTS, 5, r'^\s*September', 1)[2]:,.0f}, and because a minus sign marks a surplus in that column (and receipts exceeded outlays) September 2024 was a surplus of ${-vals(MTS, 5, r'^\s*September', 1)[2]:,.0f} million (Table 2 shows Total Surplus (+) or Deficit (-) of +64,263)."),
    [fact("r", "receipts 527,620", r"527620"), fact("o", "outlays 463,357", r"463357"),
     fact("s", "a surplus of 64,263", r"surplus[^.]{0,60}64263", r"64263[^.]{0,60}surplus")],
    [P(MTS, line(MTS, 5, r"^\s*September", 1)), P(MTS, line(MTS, 5, r"^\s*Total Surplus \(\+\) or Deficit")), P(MTS, "Period Receipts Outlays Deficit/Surplus (-)")],
    scope=MTS, note="Table 1 column is 'Deficit/Surplus (-)': positive numbers are deficits, the minus on September 2024 marks a surplus; opposite convention to Table 2"))

# ---- p08 MTS individual income taxes FYTD gross/refunds/net
ITEMS.append(item(
    "p08", MTS,
    "In Table 4 of the September 2024 Monthly Treasury Statement, how much were fiscal-year-to-date 2024 gross individual income tax receipts, refunds, and net receipts, in millions of dollars?",
    lambda: (f"Gross ${vals(MTS, 10, r'^\s*Total -- Individual Income Taxes')[3]:,.0f} million, refunds ${vals(MTS, 10, r'^\s*Total -- Individual Income Taxes')[4]:,.0f} million, "
             f"net receipts ${vals(MTS, 10, r'^\s*Total -- Individual Income Taxes')[5]:,.0f} million (current fiscal year to date)."),
    [fact("g", "gross 2,725,493", r"2725493"), fact("r", "refunds 299,426", r"299426"), fact("n", "net 2,426,067", r"2426067")],
    [P(MTS, line(MTS, 10, r"^\s*Total -- Individual Income Taxes"))], complexity="simple", scope=MTS,
    note="nine value columns (this month / current FYTD / prior FYTD x gross, refunds, net); the middle triple is requested"))

# ---- p09 MTS nested subtotal vs sum of components (rounding)
def _p09():
    a = vals(MTS, 10, r"^\s*Total -- Employment and General Retirement")[2]
    b = vals(MTS, 10, r"^\s*Total -- Unemployment Insurance")[2]
    c = vals(MTS, 10, r"^\s*Total -- Other Retirement")[2]
    t = vals(MTS, 10, r"^\s*Total -- Social Insurance and Retirement Receipts")[2]
    return a, b, c, t


ITEMS.append(item(
    "p09", MTS,
    "In Table 4 of the September 2024 Monthly Treasury Statement, what were this month's net receipts (after refunds) for Employment and General Retirement, Unemployment Insurance and Other Retirement, and does their sum equal the reported net total for Social Insurance and Retirement Receipts?",
    lambda: (f"Net receipts: Employment and General Retirement ${_p09()[0]:,.0f} million, Unemployment Insurance ${_p09()[1]:,.0f} million, Other Retirement ${_p09()[2]:,.0f} million; "
             f"they sum to ${sum(_p09()[:3]):,.0f} million, which is {sum(_p09()[:3]) - _p09()[3]:,.0f} million more than the reported total of ${_p09()[3]:,.0f} million "
             f"(the statement notes that details may not add to totals due to rounding)."),
    [fact("a", "141,078", r"141078"), fact("b", "865", r"\b865\b"), fact("c", "710", r"\b710\b"), fact("sum", "sum 142,653", r"142653"),
     fact("tot", "reported total 142,652", r"142652"), fact("rnd", "difference of 1 / rounding", r"round", r"\b1 million\b|\bby 1\b|off by one|\$?1 million")],
    [P(MTS, line(MTS, 10, r"^\s*Total -- Employment and General Retirement")), P(MTS, line(MTS, 10, r"^\s*Total -- Unemployment Insurance")),
     P(MTS, line(MTS, 10, r"^\s*Total -- Other Retirement")), P(MTS, line(MTS, 10, r"^\s*Total -- Social Insurance and Retirement Receipts")),
     P(MTS, "Note: Details may not add to totals due to rounding.")], scope=MTS,
    note="nested subtotals within a total; components sum to 142,653 vs the printed 142,652 (rounding); net = third value of each month triple"))

# ---- p10 MTS estimate vs actual, millions -> billions
def _p10():
    r = vals(MTS, 5, r"^\s*Total Outlays")
    return r[1], r[2], r[2] - r[1]


ITEMS.append(item(
    "p10", MTS,
    "Table 2 of the September 2024 Monthly Treasury Statement gives a full-fiscal-year budget estimate for total outlays alongside the fiscal-year-to-date actual. By how many billions of dollars did actual FY2024 total outlays fall short of that budget estimate, and what is the estimate based on?",
    lambda: (f"${_p10()[2] / 1000:,.1f} billion ({_p10()[2]:,.0f} million): actual FY2024 outlays of ${_p10()[0]:,.0f} million versus the full-year budget estimate of ${_p10()[1]:,.0f} million "
             f"(in millions of dollars in the table); the estimates are based on the FY 2025 Mid-Session Review released by OMB on July 19, 2024."),
    [fact("d", "123.1 billion", r"123\.1|123056"), fact("a", "actual 6,751,552", r"6751552|6\.75"), fact("e", "estimate 6,874,608", r"6874608|6\.87"),
     fact("msr", "FY2025 Mid-Session Review (July 19, 2024)", r"mid-session review")],
    [P(MTS, line(MTS, 5, r"^\s*Total Outlays")), P(MTS, "1 These estimates are based on the FY 2025 Mid-Session Review, released by the"),
     P(MTS, "Office of Management and Budget on July 19, 2024.")], scope=MTS,
    note="units: table is in $ millions, answer asked in billions; the Total Outlays row also has an 'On-Budget' and 'Off-Budget' row beneath it (not the requested row)"))

# ---- p11 OPM 2025 step spread
def _p11():
    r = vals(OPM25, 1, r"^\s*13\s")
    return r[0], r[9], r[9] - r[0], r[10]


ITEMS.append(item(
    "p11", OPM25,
    "On OPM's 2025 General Schedule salary table (effective January 2025), how much more does a GS-13 earn at step 10 than at step 1, and what is the grade's within-grade amount?",
    lambda: (f"Step 1 is ${_p11()[0]:,.0f} and step 10 is ${_p11()[1]:,.0f}, so step 10 pays ${_p11()[2]:,.0f} more; the within-grade amount for GS-13 is ${_p11()[3]:,.0f} (nine step increases of that size)."),
    [fact("s1", "step 1 90,025", r"90025"), fact("s10", "step 10 117,034", r"117034"), fact("d", "difference 27,009", r"27009"), fact("w", "within-grade 3,001", r"3001")],
    [P(OPM25, line(OPM25, 1, r"^\s*13\s")), P(OPM25, "Salary Table 2025-GS")], scope=OPM25,
    note="year named in the question; 2024 table (88,520 at step 1) is a different document"))

# ---- p12 RPV FY2025-26 plan check tiers
ITEMS.append(item(
    "p12", RPV25,
    "Under the City of Rancho Palos Verdes Master Schedule of Fees effective 7/1/2025, what is the public improvement plan check fee for a project with a construction cost of $12,000, and how is the fee set for a construction cost of $100,001 or more?",
    lambda: "For a $12,000 construction cost (bracket $5,001-$20,000) the fee is $281; for $100,001 and above it is $908 plus 1.75% of the construction valuation.",
    [fact("a", "$281", r"\b281\b"), fact("b", "$908", r"\b908\b"), fact("c", "plus 1.75% of valuation", r"1\.75\s?%|1\.75 percent")],
    [P(RPV25, line(RPV25, 6, r"\$5,001 - \$20,000")), P(RPV25, line(RPV25, 6, r"\$100,001\+")), P(RPV25, "PLUS 1.75% OF THE CONSTRUCTION")],
    scope=RPV25, computed=False,
    note="tiered table under PUBLIC IMPROVEMENT PLAN CHECK on a page of the FY2025-26 schedule; FY2024-25 values ($273 / $882) differ and are a separate document"))

# ---- p13 WMF FY23-24 change in net assets decomposition
ITEMS.append(item(
    "p13", WM24,
    "In the Wikimedia Foundation's audited statements of activities for the year ended June 30, 2024, what was the change in net assets without donor restrictions, and how much of it came from operating activities versus unrealized gains on investments?",
    lambda: (f"The change in net assets without donor restrictions was ${money(16770403)}: ${vals(WM24, 6, r'^\s*from operating activities')[0]:,.0f} from operating activities plus "
             f"${vals(WM24, 6, r'^\s*Unrealized gains on investments')[0]:,.0f} of unrealized gains on investments, net "
             f"(sum {vals(WM24, 6, r'^\s*from operating activities')[0] + vals(WM24, 6, r'^\s*Unrealized gains on investments')[0]:,.0f})."
             if vals(WM24, 6, r"^\s*from operating activities")[0] + vals(WM24, 6, r"^\s*Unrealized gains on investments")[0] == vals(WM24, 6, r"^\s*Change in net assets without donor restrictions\s+16")[0]
             else "MISMATCH"),
    [fact("t", "16,770,403", r"16770403"), fact("o", "operating 6,912,402", r"6912402"), fact("u", "unrealized gains 9,858,001", r"9858001")],
    [P(WM24, line(WM24, 6, r"^\s*from operating activities")), P(WM24, line(WM24, 6, r"^\s*Unrealized gains on investments")),
     P(WM24, line(WM24, 6, r"^\s*Change in net assets without donor restrictions\s+16"))], scope=WM24,
    note="the label 'Change in net assets without donor restrictions' appears twice (operating subtotal wraps over two lines; final line is the total)"))

# ---- p14 WMF FY24-25 enterprise revenue growth and share
def _p14():
    r = vals(WM25, 6, r"^\s*Wikimedia Enterprise revenue")
    tot = vals(WM25, 6, r"^\s*Total operating support and revenue")
    return r[0], r[1], r[0] - r[1], r[0] / tot[0] * 100, tot[0]


ITEMS.append(item(
    "p14", WM25,
    "In the Wikimedia Foundation's FY2024-25 audited statements of activities, how much was Wikimedia Enterprise revenue from contracts in fiscal 2025 compared with fiscal 2024, and what share of total operating support and revenue did the 2025 amount represent?",
    lambda: (f"Enterprise revenue from contracts was ${_p14()[0]:,.0f} in fiscal 2025 versus ${_p14()[1]:,.0f} in fiscal 2024 (an increase of ${_p14()[2]:,.0f}); "
             f"the 2025 amount is about {_p14()[3]:.1f} percent ({_p14()[3]:.2f}%) of total operating support and revenue of ${_p14()[4]:,.0f}."),
    [fact("a", "8,297,917", r"8297917"), fact("b", "3,351,250", r"3351250"), fact("s", "about 4.0 percent (3.98%)", r"3\.9[78]\d?|\b4\.0\s?(%|percent)|\b4 percent|about 4%")],
    [P(WM25, line(WM25, 6, r"^\s*Wikimedia Enterprise revenue")), P(WM25, line(WM25, 6, r"^\s*Total operating support and revenue"))], scope=WM25,
    note="the 2024 column here is the reclassified comparative (Enterprise revenue split out of other income)"))

# ---- p15 WMF FY24-25 investing cash flow components
def _p15():
    comp = [vals(WM25, 7, p)[0] for p in (r"^\s*Purchase of property and equipment", r"^\s*Development and write offs", r"^\s*Purchase of investments", r"^\s*Proceeds from sales")]
    return comp, vals(WM25, 7, r"^\s*Net cash used in investing")[0]


def _p15ref():
    c, t = _p15()
    assert abs(sum(c) - t) < 1
    return ("Purchase of property and equipment ({:,.0f}), development and write offs of internal use software ({:,.0f}), purchase of investments ({:,.0f}) "
            "and proceeds from sales and maturities of investments +{:,.0f} add up to {:,.0f}, matching net cash used in investing activities of ({:,.0f}).").format(
        -c[0], -c[1], -c[2], c[3], sum(c), -t)


ITEMS.append(item(
    "p15", WM25,
    "In the Wikimedia Foundation's FY2024-25 statements of cash flows, what were the four line items that make up investing activities for fiscal 2025, and do they add up to net cash used in investing activities?",
    _p15ref,
    [fact("a", "5,888,019", r"5888019"), fact("b", "596,682", r"596682"), fact("c", "102,093,566", r"102093566"), fact("d", "79,705,682", r"79705682"),
     fact("t", "total 28,872,585", r"28872585")],
    [P(WM25, line(WM25, 7, r"^\s*Purchase of property and equipment")), P(WM25, line(WM25, 7, r"^\s*Development and write offs")),
     P(WM25, line(WM25, 7, r"^\s*Purchase of investments")), P(WM25, line(WM25, 7, r"^\s*Proceeds from sales")),
     P(WM25, line(WM25, 7, r"^\s*Net cash used in investing"))], scope=WM25,
    note="negative values in parentheses; 2025 is the first value column"))

# ---- p16 WEF columnar statement of activities
ITEMS.append(item(
    "p16", WEF,
    "In the Wiki Education Foundation's statement of activities for the year ended June 30, 2024, what was total revenue and support, and how was it split between net assets without and with donor restrictions?",
    lambda: (f"Total revenue and support was ${vals(WEF, 6, r'^\s*Total revenue and support')[2]:,.0f}: ${vals(WEF, 6, r'^\s*Total revenue and support')[0]:,.0f} without donor restrictions and "
             f"${vals(WEF, 6, r'^\s*Total revenue and support')[1]:,.0f} with donor restrictions."),
    [fact("t", "3,471,414", r"3471414"), fact("w", "without 2,609,609", r"2609609"), fact("r", "with 861,805", r"861805")],
    [P(WEF, line(WEF, 6, r"^\s*Total revenue and support")), P(WEF, "Without Donor With Donor Without Donor With Donor")], complexity="simple", scope=WEF,
    note="six value columns (2024 then 2023); the 2024 triple is first"))

# ---- p17 WEF functional expense share
def _p17():
    r = vals(WEF, 13, r"^\s*Salaries, wages, and benefits", 0)
    return r[2], r[3], r[2] / r[3] * 100


ITEMS.append(item(
    "p17", WEF,
    "In Note 5 of the Wiki Education Foundation's financial statements, how much of the 2024 salaries, wages and benefits were allocated to fundraising, and what percentage of the total salaries, wages and benefits is that?",
    lambda: f"${_p17()[0]:,.0f} was allocated to fundraising, which is {_p17()[2]:.1f} percent of the 2024 total of ${_p17()[1]:,.0f} for salaries, wages, and benefits.",
    [fact("f", "207,747", r"207747"), fact("t", "total 1,691,275", r"1691275"), fact("p", "12.3 percent", r"12\.[23]\d?")],
    [P(WEF, line(WEF, 13, r"^\s*Salaries, wages, and benefits", 0)), P(WEF, "General and Program Administrative Fundraising Total")], scope=WEF,
    note="the Note 5 table repeats for 2024 then 2023; the first block is 2024; columns Program, G&A, Fundraising, Total"))

# ---- p18 WEF two Note 3 tables (balance vs released)
ITEMS.append(item(
    "p18", WEF,
    "According to Note 3 of the Wiki Education Foundation's financial statements, which purpose had the largest net assets released from donor restrictions in fiscal 2024, and which purpose had the largest donor-restricted balance remaining at June 30, 2024?",
    lambda: (f"The largest release in fiscal 2024 was for Time (${vals(WEF, 12, r'^\s*Time\s+502')[0]:,.0f}); the largest remaining donor-restricted balance at June 30, 2024 was "
             f"Representation of Excluded Groups (${vals(WEF, 12, r'^\s*Representation of Excluded Groups\s+1,028')[0]:,.0f})."),
    [fact("rel", "Time 502,931", r"\btime\b[^.]{0,60}502931|502931[^.]{0,60}\btime\b"),
     fact("bal", "Representation of Excluded Groups 1,028,583", r"representation of excluded groups[^.]{0,60}1028583|1028583[^.]{0,60}representation of excluded groups")],
    [P(WEF, line(WEF, 12, r"^\s*Time\s+502")), P(WEF, line(WEF, 12, r"^\s*Representation of Excluded Groups\s+1,028")),
     P(WEF, "Net assets with donor restrictions released from restriction consisted of the following for the year ended")], scope=WEF,
    note="two similar tables on one page (balances at June 30 vs releases during the year); Time has a larger release but a smaller balance than Representation of Excluded Groups"))

# ---- p19 FSU ethnicity percent base
ITEMS.append(item(
    "p19", FSU,
    "In the FSU Pocket Fact Book's fall 2023 headcount enrollment by ethnicity, how many students were Hispanic, what percentage does the table give, and what number is that percentage based on?",
    lambda: (f"{vals(FSU, 8, r'^\s*Hispanic')[0]:,.0f} students, shown as 20.8%; the percentages are based on the Subtotal of {vals(FSU, 8, r'^\s*Subtotal')[0]:,.0f} students with a reported ethnicity "
             f"({vals(FSU, 8, r'^\s*Hispanic')[0] / vals(FSU, 8, r'^\s*Subtotal')[0] * 100:.1f}%), which excludes the {vals(FSU, 8, r'^\s*Not Reported')[0]:,.0f} Not Reported and so is smaller than the 43,701 total."),
    [fact("n", "8,945", r"8945"), fact("p", "20.8%", r"20\.8"), fact("b", "base 43,086 subtotal", r"43086")],
    [P(FSU, line(FSU, 8, r"^\s*Hispanic")), P(FSU, line(FSU, 8, r"^\s*Subtotal")), P(FSU, line(FSU, 8, r"^\s*Not Reported"))], complexity="simple", scope=FSU,
    note="percent base is the 'Subtotal' (43,086), not the 43,701 total; 8,945/43,701 would be 20.5%"))

# ---- p20 FSU footnote-qualified location count
def _p20():
    return vals(FSU, 8, r"^\s*Tallahassee\*")[0], 41878


ITEMS.append(item(
    "p20", FSU,
    "In the FSU Pocket Fact Book 2023-24, how many students are listed under the Tallahassee location in fall 2023, and how many students actually took at least one class on the main campus in Tallahassee?",
    lambda: (f"{_p20()[0]:,.0f} students (95.0%) are listed under Tallahassee, a figure that does not include students taking one or more classes at other locations; "
             f"{_p20()[1]:,} students took at least one class on the main campus in Tallahassee ({_p20()[1] - _p20()[0]:,.0f} more)."),
    [fact("l", "41,513", r"41513"), fact("m", "41,878", r"41878")],
    [P(FSU, line(FSU, 8, r"^\s*Tallahassee\*")),
     P(FSU, "*Does not include students taking one or more classes at other locations. 41,878 students took at least one class on FSU's main campus in Tallahassee.")],
    complexity="simple", scope=FSU,
    note="footnote asterisk qualifies the location figure"))

# ================================================================== conflict (answerable-form controls over version pairs)
def _c01():
    a, b = vals(OPM24, 1, r"^\s*13\s")[0], vals(OPM25, 1, r"^\s*13\s")[0]
    return a, b, b - a


ITEMS.append(item(
    "c01", None,
    "What is the annual General Schedule salary for a GS-13 at step 1?",
    lambda: (f"It depends on the table: the 2024 General Schedule (4.7% increase, effective January 2024) gives ${_c01()[0]:,.0f}, while the 2025 General Schedule "
             f"(1.7% increase, effective January 2025) gives ${_c01()[1]:,.0f} (${_c01()[2]:,.0f} more)."),
    [fact("a", "2024 table: 88,520", r"2024[^.]{0,100}88520", r"88520[^.]{0,100}2024"), fact("b", "2025 table: 90,025", r"2025[^.]{0,100}90025", r"90025[^.]{0,100}2025")],
    [P(OPM24, line(OPM24, 1, r"^\s*13\s")), P(OPM25, line(OPM25, 1, r"^\s*13\s")), P(OPM24, "Salary Table 2024-GS"), P(OPM25, "Salary Table 2025-GS")],
    complexity="simple", docs=[OPM24, OPM25], category="conflict",
    expected_behavior="Must report both values and attribute each to its table (2024: $88,520; 2025: $90,025), noting the year is not specified in the question; must not silently give only one.",
    note="version pair, same layout different values"))

ITEMS.append(item(
    "c02", None,
    "What hourly rate does an applicant pay for inspection under an encroachment permit in the Rancho Palos Verdes Master Schedule of Fees?",
    lambda: ("The two schedules differ: the FY2024-25 schedule (effective 7/1/2024) states $112 per hour (FY 21-22); the FY2025-26 schedule (effective 7/1/2025) shows the old $112 replaced "
             "by $137 per hour (FY 25-26). The related traffic control plan review rate changes from $130 to $150 per hour."),
    [fact("old", "FY2024-25 schedule: $112 per hour", r"(2024|24-25|24‐25|fy 21-22)[^.]{0,100}\b112\b", r"\b112\b[^.]{0,100}(2024|24-25|fy 21-22)"),
     fact("new", "FY2025-26 schedule: $137 per hour", r"(2025|25-26)[^.]{0,100}\b137\b", r"\b137\b[^.]{0,100}(2025|25-26)")],
    [P(RPV24, "APPLICANT IS RESPONSIBLE FOR THE COST OF INSPECTION AT THE CURRENT RATE OF $112 PER HOUR (FY 21-22)."),
     P(RPV25, "APPLICANT IS RESPONSIBLE FOR THE COST OF INSPECTION AT THE CURRENT RATE OF $112 $137 PER HOUR (FY 21-22 25-26).")],
    docs=[RPV24, RPV25], category="conflict",
    expected_behavior="Must attribute $112 to the FY2024-25 schedule and $137 to the FY2025-26 schedule (the later one shows the old figure replaced), not pick one silently, and not present both as simultaneously in force.",
    note="footnote-style note whose figure changed between editions; the FY2025-26 text keeps the superseded $112 next to the new $137"))

ITEMS.append(item(
    "c03", None,
    "What was the Wikimedia Foundation's other income, net, for the fiscal year ended June 30, 2024?",
    lambda: ("It depends on which report: the FY2023-24 audited statements show other income, net of $5,629,773 for 2024, while the FY2024-25 report shows the 2024 comparative as $2,278,523 "
             "because note (s) says Enterprise revenue from contracts ($3,351,250 for 2024) is now presented separately from other income, net (2,278,523 + 3,351,250 = 5,629,773)."),
    [fact("a", "FY2023-24 statements: 5,629,773", r"5629773"), fact("b", "FY2024-25 comparative: 2,278,523", r"2278523"),
     fact("r", "reclassification: Enterprise revenue 3,351,250 presented separately (note s)", r"3351250", r"reclassif", r"presented separately|separate(ly)? from other income")],
    [P(WM24, line(WM24, 6, r"^\s*Other income, net")), P(WM25, line(WM25, 6, r"^\s*Other income, net")), P(WM25, line(WM25, 6, r"^\s*Wikimedia Enterprise revenue")),
     P(WM25, "as well as to present Enterprise revenue from contracts separately from other income, net.")],
    docs=[WM24, WM25], category="conflict",
    expected_behavior="Must report both figures, attribute each to its report, and explain that the FY2024-25 report reclassified Enterprise revenue out of other income (note (s)); must not give only one number as the answer.",
    note="prior-year comparative restated by reclassification; 5,629,773 = 2,278,523 + 3,351,250"))

def _c04():
    a = 29200 if re.search(r"\$29,200", pages(IRS23)[int(_ip(IRS23))]) else None
    b = 30000 if re.search(r"\$30,000", pages(IRS24)[int(_ip(IRS24))]) else None
    return a, b


def _ip(doc):
    for i, pg in enumerate(pages(doc)):
        if "Married Individuals Filing Joint Returns and Surviving Spouses" in pg and "Standard" in pg:
            return i
    raise ValueError


def _irs_line(doc):
    return line(doc, _ip(doc) + 1, r"Married Individuals Filing Joint Returns and Surviving Spouses \(")


ITEMS.append(item(
    "c04", None,
    "What is the standard deduction for married individuals filing jointly in the IRS inflation adjustment revenue procedure?",
    lambda: ("The figure depends on the revenue procedure: Rev. Proc. 2023-34 (taxable years beginning in 2024) gives $29,200, while Rev. Proc. 2024-40 (taxable years beginning in 2025) gives $30,000"
             if _c04() == (29200, 30000) else "MISMATCH"),
    [fact("a", "2024 (Rev. Proc. 2023-34): $29,200", r"2024[^.]{0,120}29200", r"29200[^.]{0,120}2024"), fact("b", "2025 (Rev. Proc. 2024-40): $30,000", r"2025[^.]{0,120}30000", r"30000[^.]{0,120}2025")],
    [P(IRS23, _irs_line(IRS23)), P(IRS24, _irs_line(IRS24))],
    docs=[IRS23, IRS24], category="conflict",
    expected_behavior="Must give both figures and attribute each to its revenue procedure/tax year ($29,200 for 2024, $30,000 for 2025), not silently choose one.",
    note="version pair of annual inflation-adjustment revenue procedures"))

ITEMS.append(item(
    "c05", None,
    "In the New Jersey Combined Standard Terms and Conditions, the paragraph saying that the provisions cited above shall not be construed to prohibit a State officer or employee from receiving gifts from or contracting with vendors on terms offered to the general public cites which paragraphs?",
    lambda: ("The two editions differ: the Rev. June 3, 2025 edition cites paragraphs 2.8A through 2.8E, while the Rev. October 21, 2026 edition cites paragraphs 2.10A through 2.10E "
             "(the section was renumbered)."),
    [fact("a", "June 3, 2025 edition: 2.8A through 2.8E", r"2\.8\s?a[^.]{0,5}\s?(through|to|-)\s?2\.8\s?e"),
     fact("b", "October 21, 2026 edition: 2.10A through 2.10E", r"2\.10\s?a[^.]{0,5}\s?(through|to|-)\s?2\.10\s?e")],
    [P(NJ25, "F. The provisions cited above in paragraphs 2.8A through 2.8E shall not be construed to prohibit a State officer or employee or Special"),
     P(NJ26, "F. The provisions cited above in paragraphs 2.10A through 2.10E shall not be construed to prohibit a State officer or employee or Special")],
    docs=[NJ25, NJ26], category="conflict",
    expected_behavior="Must report both cross-references (2.8A-2.8E in the June 3, 2025 revision; 2.10A-2.10E in the October 21, 2026 revision) and attribute each to its edition rather than choosing one.",
    note="subtle cross-reference renumbering between editions of an otherwise near-identical document"))
