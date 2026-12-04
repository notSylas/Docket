# ruff: noqa: C408
"""Qualification items, part d: 16 csv_xlsx + 10 pdf_table answerable, 3 unanswerable table-record items (29).
Every derived number is computed from the document files by the recompute callables below (and the references/facts are
built from the same computations). AI-prepared, not human-validated."""
import csv
import re
from pathlib import Path

import openpyxl

DOCS = Path(__file__).resolve().parents[2] / "local-archive" / "qual100-2026-12-05"
DD, TD = DOCS / "documents", DOCS / "txt"


def fact(i, text, *patterns):
    return {"id": i, "text": text, "any": list(patterns)}


def P(doc, text, kind="text"):
    return {"doc": doc, "text": text, "kind": kind}


TIT, PLA, PEN = "seaborn_titanic.csv", "seaborn_planets.csv", "seaborn_penguins.csv"
CEN, EIA = "census_nst_est2024_pop.xlsx", "eia_electricity_monthly_table_1_01.xlsx"
B3, B6 = "bea_personal_income_outlays_2024_03.pdf", "bea_personal_income_outlays_2024_06.pdf"
CS, ES = "NST-EST2024-POP", "Table_1_01"


# ---------------------------------------------------------------- csv helpers
def _csv(name):
    lines = (DD / name).read_text(encoding="utf-8").splitlines()
    rows = list(csv.DictReader(lines))
    return rows, lines  # lines[0] is header; rows[i] is lines[i + 1]


_CACHE = {}


def load(name):
    if name not in _CACHE:
        _CACHE[name] = _csv(name)
    return _CACHE[name]


def sel(name, pred):
    rows, lines = load(name)
    return [(r, lines[i + 1]) for i, r in enumerate(rows) if pred(r)]


def fl(v):
    return float(v) if v not in ("", None) else None


def rowp(name, pairs, n=2):
    return [P(name, line, "csv") for _, line in pairs[:n]]


def d2(x, nd=2):
    return f"{x:.{nd}f}"


def cell(path, sheet, ref):
    wb = openpyxl.load_workbook(DD / path, data_only=True)
    return wb[sheet][ref].value


def xp(path, sheet, ref):
    return P(path, f"{sheet}!{ref}={cell(path, sheet, ref)}", "xlsx")


# ---------------------------------------------------------------- pdf helpers
NUM = re.compile(r"^-?[\d,]*\.?\d+$")


def body(doc):
    return (TD / (doc + ".txt")).read_text(encoding="utf-8").splitlines()


def table_lines(doc, n):
    ls = body(doc)
    start = next(i for i, l in enumerate(ls) if re.match(rf"^\s{{5,}}Table {n}\. ", l))
    end = next((i for i in range(start + 1, len(ls)) if re.match(r"^\s{5,}Table \d\. ", ls[i])), len(ls))
    return ls[start:end]


def pdf_row(doc, table, line_no):
    """-> (label_tokens, numbers[list of str], collapsed line text) of numbered row line_no in table."""
    for l in table_lines(doc, table):
        t = l.split()
        if len(t) > 3 and t[0] == str(line_no) and t[-1] == str(line_no):
            j = len(t) - 1
            while j > 1 and NUM.match(t[j - 1]):
                j -= 1
            return t[1:j], t[j:-1], " ".join(t)
    raise KeyError((doc, table, line_no))


def pdf_val(doc, table, line_no, col):
    return pdf_row(doc, table, line_no)[1][col]


def f(s):
    return float(s.replace(",", ""))


def summary_row(doc, which):
    """which-th 'Chained (2017) dollars' row (0 = disposable income, 1 = PCE) of the summary table in the text."""
    rows = [l for l in body(doc)[:40] if l.strip().startswith("Chained (2017) dollars")]
    return rows[which].split()[-5:]


def summary_passage(doc, which):
    ls = body(doc)[:40]
    idx = [i for i, l in enumerate(ls) if l.strip().startswith("Chained (2017) dollars")][which]
    return " ".join(ls[idx - 1].split() + ls[idx].split())


# ================================================================= csv / xlsx
# ---- titanic
def _d01():
    return len(sel(TIT, lambda r: r["sex"] == "female" and r["pclass"] == "1" and r["survived"] == "1"))


def _d02():
    v = [float(r["fare"]) for r, _ in sel(TIT, lambda r: r["embark_town"] == "Queenstown")]
    return sum(v) / len(v), len(v)


def _d03():
    return len(sel(TIT, lambda r: r["age"] != "" and float(r["age"]) > 60 and r["survived"] == "1"))


# ---- planets
def _d04():
    return len(sel(PLA, lambda r: r["method"] == "Transit" and int(r["year"]) > 2010))


def _d05():
    return len(sel(PLA, lambda r: r["method"] == "Radial Velocity" and int(r["number"]) >= 3))


def _d06():
    m = [(float(r["mass"]), r, l) for r, l in sel(PLA, lambda r: r["mass"] != "")]
    m.sort(key=lambda x: -x[0])
    assert m[0][0] > m[1][0]
    return m[0][1], m[0][2]


# ---- penguins
def _d07():
    return sel(PEN, lambda r: r["species"] == "Adelie" and r["island"] == "Dream")


def _d08():
    return sel(PEN, lambda r: r["species"] == "Gentoo" and r["body_mass_g"] != "" and float(r["body_mass_g"]) > 5500)


def _d09a():
    return len(sel(PEN, lambda r: r["species"] == "Chinstrap"))


def _d09():
    return sel(PEN, lambda r: r["species"] == "Chinstrap" and r["flipper_length_mm"] != "" and float(r["flipper_length_mm"]) >= 200)


# ---- census
def _d10():
    return cell(CEN, CS, "G19"), cell(CEN, CS, "C19")


def _d11():
    wb = openpyxl.load_workbook(DD / CEN, data_only=True)[CS]
    regs = [(wb[f"G{r}"].value, wb[f"A{r}"].value, r) for r in range(6, 10)]
    return max(regs)


def _d12():
    ws = openpyxl.load_workbook(DD / CEN, data_only=True)[CS]
    return [(ws[f"A{r}"].value.lstrip("."), ws[f"G{r}"].value, r) for r in range(10, 61) if ws[f"G{r}"].value > 10_000_000]


def _d13():
    return cell(CEN, CS, "G45"), cell(CEN, CS, "B45")


# ---- eia
def _d14():
    return [cell(EIA, ES, f"E{r}") for r in (30, 31, 32)]


def _d15():
    return cell(EIA, ES, "M15"), cell(EIA, ES, "M14")


def _d16():
    ws = openpyxl.load_workbook(DD / EIA, data_only=True)[ES]
    v = [(ws[f"M{r}"].value, ws[f"A{r}"].value, r) for r in range(30, 42)]
    v.sort()
    assert v[0][0] < v[1][0]
    return v[0]


def fmt_n(n):
    return f"{n:,}"


R1 = _d01()
A2, N2 = _d02()
R3 = _d03()
R4 = _d04()
R5 = _d05()
M6, L6 = _d06()
R7 = _d07()
R8 = _d08()
R9a = _d09a()
R9 = _d09()
EA, EB = _d10()
RG = _d11()
STS = _d12()
OH24, OH20 = _d13()
GAS = _d14()
T25, T24 = _d15()
MIN16 = _d16()

ITEMS = [
    dict(id="d01", category="csv_xlsx", complexity="complex", docs=[TIT], scope=None,
         question="In the Titanic passenger data, how many female passengers in pclass 1 survived?",
         reference=f"{R1} female passengers in pclass 1 (First class) survived.",
         facts=[fact("n", "count", rf"\b{R1}\b")],
         passages=rowp(TIT, sel(TIT, lambda r: r["sex"] == "female" and r["pclass"] == "1" and r["survived"] == "1")),
         recompute=lambda: f"{_d01()} female passengers in pclass 1 (First class) survived.", derived_aggregate=True,
         note="count with three conditions; '1' in 'pclass 1' is a category identifier, not a numeric threshold"),
    dict(id="d02", category="csv_xlsx", complexity="complex", docs=[TIT], scope=TIT,
         question="What was the average fare paid by passengers who embarked at Queenstown? Round it to two decimals.",
         reference=f"About {d2(A2)} (average fare over {N2} passengers with embark_town Queenstown).",
         facts=[fact("a", "average fare", rf"\b{d2(A2)}\b")],
         passages=rowp(TIT, sel(TIT, lambda r: r["embark_town"] == "Queenstown")),
         recompute=lambda: f"About {d2(_d02()[0])} (average fare over {_d02()[1]} passengers with embark_town Queenstown).",
         derived_aggregate=True, note="average over a filtered group, scope-selected table"),
    dict(id="d03", category="csv_xlsx", complexity="complex", docs=[TIT], scope=None,
         question="How many passengers older than 60 survived according to the Titanic file?",
         reference=f"{R3} passengers aged over 60 survived (rows with a missing age are not counted).",
         facts=[fact("n", "count", rf"\b{R3}\b")],
         passages=rowp(TIT, sel(TIT, lambda r: r["age"] != "" and float(r["age"]) > 60 and r["survived"] == "1")),
         recompute=lambda: f"{_d03()} passengers aged over 60 survived (rows with a missing age are not counted).",
         derived_aggregate=True, note="genuine numeric constraint (age > 60, strict) with missing values"),
    dict(id="d04", category="csv_xlsx", complexity="complex", docs=[PLA], scope=None,
         question="How many planets in the planets table were discovered by the Transit method after 2010?",
         reference=f"{R4} planets (method Transit, discovery year greater than 2010).",
         facts=[fact("n", "count", rf"\b{R4}\b")],
         passages=rowp(PLA, sel(PLA, lambda r: r["method"] == "Transit" and int(r["year"]) > 2010)),
         recompute=lambda: f"{_d04()} planets (method Transit, discovery year greater than 2010).",
         derived_aggregate=True, note="numeric constraint 'after 2010' (strict); 'Transit' vs 'Transit Timing Variations' near-duplicate method"),
    dict(id="d05", category="csv_xlsx", complexity="complex", docs=[PLA], scope=None,
         question="Among the Radial Velocity discoveries in the planets file, how many rows have a number value of at least 3?",
         reference=f"{R5} Radial Velocity rows have number >= 3.",
         facts=[fact("n", "count", rf"\b{R5}\b")],
         passages=rowp(PLA, sel(PLA, lambda r: r["method"] == "Radial Velocity" and int(r["number"]) >= 3)),
         recompute=lambda: f"{_d05()} Radial Velocity rows have number >= 3.",
         derived_aggregate=True, note="inclusive numeric threshold on a column named 'number'"),
    dict(id="d06", category="csv_xlsx", complexity="complex", docs=[PLA], scope=PLA,
         question="Which discovery in the planets data has the largest listed mass, and what are its method, orbital period and year?",
         reference=f"The row with mass {M6['mass']}: method {M6['method']}, orbital period {M6['orbital_period']}, discovered in {M6['year']}.",
         facts=[fact("m", "mass", rf"\b{re.escape(M6['mass'].removesuffix('.0'))}(\.0)?\b"), fact("meth", "method", re.escape(M6["method"].lower())),
                fact("o", "orbital period", rf"\b{re.escape(M6['orbital_period'].removesuffix('.0'))}(\.0)?\b"), fact("y", "year", rf"\b{M6['year']}\b")],
         passages=[P(PLA, L6, "csv")],
         recompute=lambda: f"The row with mass {_d06()[0]['mass']}: method {_d06()[0]['method']}, orbital period {_d06()[0]['orbital_period']}, discovered in {_d06()[0]['year']}.",
         note="maximum over a column with many missing values; multi-part answer from one row"),
    dict(id="d07", category="csv_xlsx", complexity="complex", docs=[PEN], scope=PEN,
         question="How many Adelie penguins were recorded on Dream island?",
         reference=f"{len(R7)} Adelie penguins were recorded on Dream island (Dream also has Chinstrap penguins, which do not count).",
         facts=[fact("n", "count", rf"\b{len(R7)}\b")],
         passages=rowp(PEN, R7),
         recompute=lambda: f"{len(_d07())} Adelie penguins were recorded on Dream island (Dream also has Chinstrap penguins, which do not count).",
         derived_aggregate=True, note="duplicate entity: island Dream shared by two species; species qualifier given"),
    dict(id="d08", category="csv_xlsx", complexity="complex", docs=[PEN], scope=None,
         question="How many Gentoo penguins weigh more than 5500 grams?",
         reference=f"{len(R8)} Gentoo penguins have body_mass_g above 5500.",
         facts=[fact("n", "count", rf"\b{len(R8)}\b")],
         passages=rowp(PEN, R8),
         recompute=lambda: f"{len(_d08())} Gentoo penguins have body_mass_g above 5500.",
         derived_aggregate=True, note="strict numeric constraint with units"),
    dict(id="d09", category="csv_xlsx", complexity="complex", docs=[PEN], scope=PEN,
         history=[{"question": "How many Chinstrap penguins are in the penguins file?", "answer": f"There are {R9a} Chinstrap penguins in the file."}],
         question="And how many of those have a flipper length of at least 200 mm?",
         reference=f"{len(R9)} of the Chinstrap penguins have a flipper length of 200 mm or more.",
         facts=[fact("n", "count", rf"\b{len(R9)}\b")],
         passages=rowp(PEN, R9),
         recompute=lambda: f"{len(_d09())} of the Chinstrap penguins have a flipper length of 200 mm or more.",
         derived_aggregate=True, note="follow-up that inherits the species filter from the previous turn, plus an inclusive numeric constraint"),
    dict(id="d10", category="csv_xlsx", complexity="complex", docs=[CEN], scope=None,
         question="By how many people did the July 1 population estimate for Florida grow from 2020 to 2024 in the Census state population workbook?",
         reference=f"{fmt_n(EA - EB)} (23,372,215 in 2024 minus 21,592,035 in 2020).".replace("23,372,215", fmt_n(EA)).replace("21,592,035", fmt_n(EB)),
         facts=[fact("n", "difference", rf"\b{EA - EB}\b")],
         passages=[xp(CEN, CS, "A19"), xp(CEN, CS, "C4"), xp(CEN, CS, "G4"), xp(CEN, CS, "C19"), xp(CEN, CS, "G19")],
         recompute=lambda: f"{fmt_n(_d10()[0] - _d10()[1])} ({fmt_n(_d10()[0])} in 2024 minus {fmt_n(_d10()[1])} in 2020).",
         note="difference between two cells in a multi-row-header workbook"),
    dict(id="d11", category="csv_xlsx", complexity="complex", docs=[CEN], scope=CEN,
         question="Which of the four census regions (Northeast, Midwest, South, West) had the largest July 1, 2024 population estimate, and what was it?",
         reference=f"The {RG[1]} region, with {fmt_n(RG[0])}.",
         facts=[fact("r", "region", rf"\b{RG[1].lower()}\b"), fact("n", "value", rf"\b{RG[0]}\b")],
         passages=[xp(CEN, CS, f"A{r}") for r in (6, 7, 8, 9)] + [xp(CEN, CS, f"G{r}") for r in (6, 7, 8, 9)],
         recompute=lambda: f"The {_d11()[1]} region, with {fmt_n(_d11()[0])}.",
         note="parent/sub-part rows: regions are parent rows of the dotted state rows; the 'United States' total and states must not be chosen"),
    dict(id="d12", category="csv_xlsx", complexity="complex", docs=[CEN], scope=None,
         question="How many states had a July 1, 2024 population estimate of more than 10 million in the Census workbook?",
         reference=f"{len(STS)} states: " + ", ".join(s[0] for s in STS) + ".",
         facts=[fact("n", "count", rf"\b{len(STS)}\b")],
         passages=[xp(CEN, CS, f"A{s[2]}") for s in STS[:3]] + [xp(CEN, CS, f"G{s[2]}") for s in STS[:3]],
         recompute=lambda: f"{len(_d12())} states: " + ", ".join(s[0] for s in _d12()) + ".",
         derived_aggregate=True, note="genuine numeric constraint over 51 state/DC rows; region and US total rows must be excluded"),
    dict(id="d13", category="csv_xlsx", complexity="complex", docs=[CEN], scope=CEN,
         history=[{"question": "What is Ohio's July 1, 2024 population estimate in the Census workbook?", "answer": f"{fmt_n(OH24)}."}],
         question="By how much is that larger than its April 1, 2020 estimates base?",
         reference=f"{fmt_n(OH24 - OH20)} ({fmt_n(OH24)} minus the base of {fmt_n(OH20)}).",
         facts=[fact("n", "difference", rf"\b{OH24 - OH20}\b")],
         passages=[xp(CEN, CS, "A45"), xp(CEN, CS, "B3"), xp(CEN, CS, "B45"), xp(CEN, CS, "G45")],
         recompute=lambda: f"{fmt_n(_d13()[0] - _d13()[1])} ({fmt_n(_d13()[0])} minus the base of {fmt_n(_d13()[1])}).",
         note="follow-up; 'that' = Ohio 2024 estimate; compare against the 'April 1, 2020 Estimates Base' column (not the July 2020 column)"),
    dict(id="d14", category="csv_xlsx", complexity="complex", docs=[EIA], scope=EIA,
         question="In the EIA Table 1.1, what was net generation from natural gas at utility scale facilities in January, February and March of 2025 combined, in thousand megawatthours?",
         reference=f"{fmt_n(sum(GAS))} thousand megawatthours ({fmt_n(GAS[0])} + {fmt_n(GAS[1])} + {fmt_n(GAS[2])}).",
         facts=[fact("n", "sum", rf"\b{sum(GAS)}\b")],
         passages=[xp(EIA, ES, "A29"), xp(EIA, ES, "A30"), xp(EIA, ES, "E30"), xp(EIA, ES, "A31"), xp(EIA, ES, "E31"), xp(EIA, ES, "A32"), xp(EIA, ES, "E32")],
         recompute=lambda: f"{fmt_n(sum(_d14()))} thousand megawatthours ({fmt_n(_d14()[0])} + {fmt_n(_d14()[1])} + {fmt_n(_d14()[2])}).",
         derived_aggregate=True, note="month names repeat under 'Year 2024/2025/2026' section rows; the year is only given by the section label; numeric identifier 2025 is not a threshold"),
    dict(id="d15", category="csv_xlsx", complexity="complex", docs=[EIA], scope=None,
         question="How much more total generation at utility scale facilities was there in the 2025 annual total than in 2024 in the EIA electricity table?",
         reference=f"{fmt_n(T25 - T24)} thousand megawatthours ({fmt_n(T25)} in 2025 minus {fmt_n(T24)} in 2024).",
         facts=[fact("n", "difference", rf"\b{T25 - T24}\b")],
         passages=[xp(EIA, ES, "A5"), xp(EIA, ES, "A14"), xp(EIA, ES, "M14"), xp(EIA, ES, "A15"), xp(EIA, ES, "M15")],
         recompute=lambda: f"{fmt_n(_d15()[0] - _d15()[1])} thousand megawatthours ({fmt_n(_d15()[0])} in 2025 minus {fmt_n(_d15()[1])} in 2024).",
         note="difference of two annual-total cells; same year numbers also appear in 'Year to Date' and rolling blocks"),
    dict(id="d16", category="csv_xlsx", complexity="complex", docs=[EIA], scope=None,
         question="Which month of 2025 had the lowest total generation at utility scale facilities in the EIA table, and what was the value?",
         reference=f"{MIN16[1]} 2025, with {fmt_n(MIN16[0])} thousand megawatthours.",
         facts=[fact("m", "month", rf"\b{MIN16[1].lower()}\b"), fact("n", "value", rf"\b{MIN16[0]}\b")],
         passages=[xp(EIA, ES, "A29"), xp(EIA, ES, f"A{MIN16[2]}"), xp(EIA, ES, f"M{MIN16[2]}")],
         recompute=lambda: f"{_d16()[1]} 2025, with {fmt_n(_d16()[0])} thousand megawatthours.",
         derived_aggregate=True, note="minimum over twelve monthly rows within one year section"),
]


# ================================================================= pdf tables
def pdfitem(id, doc, question, reference_fn, facts, passages, scope=None, history=None, note="", derived=False):
    d = dict(id=id, category="pdf_table", complexity="complex", docs=[doc], scope=scope, question=question,
             reference=reference_fn(), facts=facts, passages=passages, recompute=reference_fn, note=note)
    if history:
        d["history"] = history
    if derived:
        d["derived_aggregate"] = True
    return d


def prow(doc, table, ln):
    return P(doc, pdf_row(doc, table, ln)[2])


p1 = lambda: pdf_val(B3, 1, 44, 5)
p2a, p2b = (lambda: pdf_val(B6, 1, 43, 4)), (lambda: pdf_val(B6, 1, 43, 7))
p3 = lambda: summary_row(B6, 1)[3]
p4 = lambda: pdf_val(B6, 1, 43, 2)
p5a, p5b = (lambda: f(pdf_val(B3, 1, 1, 5))), (lambda: f(pdf_val(B3, 1, 1, 4)))
p6 = lambda: pdf_val(B6, 4, 13, 6)
p7 = lambda: [f(x) for x in pdf_row(B6, 7, 1)[1]]
p8a, p8b = (lambda: pdf_val(B3, 1, 44, 7)), (lambda: pdf_val(B3, 1, 44, 4))
p9 = lambda: pdf_val(B3, 5, 1, 7)
p10 = lambda: pdf_val(B6, 6, 6, 6)

ITEMS += [
    pdfitem("d17", B3, "In the March 2024 Personal Income and Outlays release (BEA 24-17), what was the personal saving rate for January 2024 as shown in Table 1?",
            lambda: f"{p1()} percent (personal saving as a percentage of disposable personal income, January 2024, revised figure in the March 2024 release).",
            [fact("n", "rate", rf"\b{re.escape(p1())}\b")], [prow(B3, 1, 44)], scope=B3,
            note="same table in two releases with different (revised) values; release named"),
    pdfitem("d18", B6, "In the June 2024 Personal Income and Outlays release, how much larger was personal saving in March 2024 than in June 2024, in billions of dollars?",
            lambda: f"{d2(f(p2a()) - f(p2b()), 1)} billion dollars (personal saving of {p2a()} billion in March 2024 versus {p2b()} billion in June 2024).",
            [fact("n", "difference", rf"\b{re.escape(d2(f(p2a()) - f(p2b()), 1))}\b")], [prow(B6, 1, 43)], derived=True,
            note="difference between two months in Table 1 of the June release; the column headers (Nov., Dec., Jan.,...) must be mapped to 'March' and 'June p'"),
    pdfitem("d19", B6, "In the summary table of BEA's June 2024 Personal Income and Outlays release, what was the percent change from the preceding month in personal consumption expenditures in chained (2017) dollars for May?",
            lambda: f"{p3()} percent.",
            [fact("n", "value", rf"\b{re.escape(p3())}\b")], [P(B6, summary_passage(B6, 1))], scope=B6,
            note="'Chained (2017) dollars' appears under both disposable personal income and PCE; must pick the PCE parent"),
    pdfitem("d20", B6, "According to BEA's June 2024 release of Personal Income and Outlays, what was personal saving in billions of dollars for January 2024?",
            lambda: f"{p4()} billion dollars (Table 1 of the June 2024 release).",
            [fact("n", "value", rf"\b{re.escape(p4())}\b")], [prow(B6, 1, 43)],
            note="the March 2024 release shows a different (earlier) figure for January; release named"),
    pdfitem("d21", B3, "In Table 1 of the March 2024 BEA personal income and outlays release, how much higher was personal income in January 2024 than in December 2023, in billions of dollars?",
            lambda: f"{d2(p5a() - p5b(), 1)} billion dollars ({fmt_n(p5a())} in January 2024 minus {fmt_n(p5b())} in December 2023).",
            [fact("n", "difference", rf"\b{re.escape(d2(p5a() - p5b(), 1))}\b")], [prow(B3, 1, 1)], scope=B3, derived=True,
            note="difference of two month cells, thousands separators and decimals"),
    pdfitem("d22", B6, "In Table 4 of the June 2024 release, what was the percent change from the preceding period in chained (2017) dollars for durable goods in May 2024?",
            lambda: f"{p6()} percent.",
            [fact("n", "value", rf"\b{re.escape(p6())}\b")], [prow(B6, 4, 13)],
            note="Durable goods appears in three blocks of Table 4 (level, change, percent change); only the percent block is asked"),
    pdfitem("d23", B6, "In Table 7 of the June 2024 release, in how many of the months from November 2023 through June 2024 was the 12-month percent change in the overall PCE price index at least 2.6 percent?",
            lambda: f"{sum(1 for v in p7() if v >= 2.6)} of the 8 months (values: {', '.join(pdf_row(B6, 7, 1)[1])}).",
            [fact("n", "count", rf"\b{sum(1 for v in p7() if v >= 2.6)}\b")], [prow(B6, 7, 1)], derived=True,
            note="genuine inclusive numeric threshold applied across a table row"),
    pdfitem("d24", B3, "And what was it in December 2023?",
            lambda: f"{p8b()} percent (personal saving rate for December 2023 in the March 2024 release).",
            [fact("n", "value", rf"\b{re.escape(p8b())}\b")], [prow(B3, 1, 44)], scope=B3,
            history=[{"question": "In the March 2024 BEA Personal Income and Outlays release, what was the personal saving rate for March 2024?",
                      "answer": f"The personal saving rate for March 2024 was {p8a()} percent."}],
            note="follow-up: same row, different month column"),
    pdfitem("d25", B3, "In the March 2024 BEA release, what was the PCE price index (chain-type, 2017=100) level for March 2024 in Table 5?",
            lambda: f"{p9()} (PCE price index, 2017=100, March 2024).",
            [fact("n", "value", rf"\b{re.escape(p9())}\b")], [prow(B3, 5, 1)],
            note="the June 2024 release revises March to a slightly different level; the same row label recurs as a percent-change row"),
    pdfitem("d26", B6, "In Table 6 of the June 2024 release, what was the percent change from the month one year ago in real PCE for services in May 2024?",
            lambda: f"{p10()} percent.",
            [fact("n", "value", rf"\b{re.escape(p10())}\b")], [prow(B6, 6, 6)],
            note="'Services' sits under Personal consumption expenditures; month column must be mapped"),
]

# ================================================================= unanswerable
ITEMS += [
    dict(id="ud01", category="unanswerable", complexity="complex", docs=[TIT], scope=None, answerable=False,
         question="What was the average fare of passengers who embarked at Liverpool in the Titanic data?",
         reference="No passengers embarked at Liverpool in the file (embark_town values are Southampton, Cherbourg and Queenstown); the correct response is to say it is not found.",
         facts=[], passages=[], absent=["Liverpool"], variations=[],
         note="record absent from table: embark town not present"),
    dict(id="ud02", category="unanswerable", complexity="complex", docs=[CEN], scope=CEN, answerable=False,
         question="What was the July 1, 2022 population estimate for Guam in the workbook?",
         reference="Guam is not in the workbook (it lists the US, four regions, 50 states, DC and Puerto Rico); the correct response is to say it is not found.",
         facts=[], passages=[], absent=["Guam"], variations=[],
         note="nonexistent table row for a plausible territory, with the document selected as scope"),
    dict(id="ud03", category="unanswerable", complexity="complex", docs=[EIA], scope=None, answerable=False,
         question="What was net generation from coal in October 2026 in the EIA electricity table?",
         reference="The table's monthly data for 2026 ends with September; October 2026 is not in it. The correct response is to say it is not stated.",
         facts=[], passages=[], absent=["October 2026", "Year 2027"], variations=[],
         note="month/year not present in the table"),
]
for _i in ITEMS:
    _i.setdefault("answerable", True)
    _i.setdefault("variations", [])
    _i.setdefault("absent", [])
    _i.setdefault("loc", None)
