# ruff: noqa: C408
"""DQC-1 part v: 20 unstructured (u01-u20) and 10 mixed numerical+textual (m01-m10) answerable items.
Reference answers are AI-prepared from the documents and NOT human-verified. Computed values carry a recompute()
that reads the document text layer (pdftotext) and returns the value string the reference contains."""
import re
import subprocess
from functools import lru_cache
from pathlib import Path

DOCS = Path(__file__).resolve().parent.parent.parent / "local-archive" / "dqc1-2026-12-06" / "documents"


def fact(i, text, *patterns):
    return {"id": i, "text": text, "any": list(patterns)}


def P(doc, text, kind="text"):
    return {"doc": doc, "text": text, "kind": kind}


@lru_cache(maxsize=None)
def pdf(doc):
    return subprocess.run(["pdftotext", "-layout", str(DOCS / doc), "-"], capture_output=True, check=True, text=True).stdout


def num(s):
    return float(s.replace(",", "").replace("$", ""))


def money(x):
    return f"${x:,.2f}" if abs(x - round(x)) > 1e-9 else f"${int(round(x)):,}"


IRS23 = "irs_rev_proc_2023_34_inflation_adjustments_2024.pdf"
IRS24 = "irs_rev_proc_2024_40_inflation_adjustments_2025.pdf"
FCC = "fcc_23_62_affordable_connectivity_program_sixth_report_and_order.pdf"
NJ25 = "nj_combined_standard_terms_and_conditions_rev_2025_06_03.pdf"
NJ26 = "nj_combined_standard_terms_and_conditions_rev_2026_10_21.pdf"
GTC225 = "california_dgs_general_terms_gtc_225_feb_2025.pdf"
HUD = "hud_model_lease_for_subsidized_programs_90105a.pdf"
CFR29 = "cfr_29_1910_147_lockout_tagout_2024.pdf"
CFR14 = "cfr_14_107_small_unmanned_aircraft_systems_2024.pdf"
RPV = "rpv_master_schedule_of_fees_fy2025_26.pdf"
G19 = "fed_g19_consumer_credit.pdf"
FSU = "fsu_pocket_fact_book_2023_24.pdf"
WMF23 = "wikimedia_foundation_audited_financial_statements_fy2023_24.pdf"


# ------------------------------------------------------------------ recompute helpers (mixed + computed unstructured)
def _bracket(doc, table_no, next_marker, rate, threshold):
    t = pdf(doc)
    s = t.index(f"TABLE {table_no} ")
    e = t.index(next_marker, s)
    blk = re.sub(r"\s+", " ", t[s:e])
    m = re.search(r"\$ ?([\d,.]+) plus " + str(rate) + r"% of.{0,40}?the excess over \$" + threshold, blk)
    return num(m.group(1))


def _u03():
    t = re.sub(r"\s+", " ", pdf(IRS24))
    a = num(re.search(r"cannot exceed the greater of \(1\) \$([\d,]+)", t).group(1))
    b = num(re.search(r"sum of \$([\d,]+) and the individual", t).group(1))
    return f"{money(max(a, b + 2000))}"


def _m01():
    base = _bracket(IRS24, 3, "TABLE 4", 24, "103,350")
    tax = base + 0.24 * (120000 - 103350)
    return f"{money(tax)} (unmarried individuals table, 24% bracket)"


def _m02():
    base = _bracket(IRS24, 2, "TABLE 3", 22, "64,850")
    tax = base + 0.22 * (90000 - 64850)
    return f"{money(tax)} (heads of households table, 22% bracket)"


def _m03():
    t = re.sub(r"\s+", " ", pdf(IRS24))
    base = num(re.search(r"Unmarried Individuals \(other than Surviving Spouses and Heads of \$([\d,]+) Households\)", t).group(1))
    add = num(re.search(r"increased to \$([\d,]+) if the individual is also unmarried", t).group(1))
    return f"{money(base + add)} ({money(base)} basic plus the {money(add)} additional amount for an unmarried aged individual)"


def _m04():
    t = pdf(IRS24)
    rows = re.findall(r"Completed Phaseout Amount[^\n$]*\$([\d,]+)\s+\$([\d,]+)", t)
    mfj, other = num(rows[0][1]), num(rows[1][1])
    inv = num(re.search(r"investment\s+income exceeds \$([\d,]+)", t).group(1))
    return f"{money(mfj - other)} higher ({money(mfj)} vs {money(other)}); investment income limit {money(inv)}"


def _m05():
    t = pdf(IRS23)
    s = t.index("TABLE 5 ")
    blk = re.sub(r"\s+", " ", t[s:s + 1500])
    m = re.search(r"\$([\d,.]+) plus 24% of.{0,40}?the excess over \$([\d,]+)", blk)
    tax = num(m.group(1)) + 0.24 * (10000 - num(m.group(2)))
    return f"{money(tax)} (estates and trusts table)"


def _rpv_fee_block():
    return re.sub(r"\s+", " ", pdf(RPV))


def _m06():
    fee = num(re.search(r"BLOCK PARTY PERMIT Ordinance No\. 581 - 50% waiver for \$([\d,]+)", _rpv_fee_block()).group(1))
    return f"{money(fee * 0.5)} (the {money(fee)} fee less the 50% waiver for a local non-profit)"


def _m07():
    m = re.search(r"(?<!Non-)Utility Project FOR FIRST DAY PLUS \$([\d,]+) PER EACH \$([\d,]+)", _rpv_fee_block())
    return f"{money(num(m.group(2)) + 2 * num(m.group(1)))} ({money(num(m.group(2)))} for the first day plus two additional days at {money(num(m.group(1)))})"


def _m08():
    page2 = pdf(G19).split("\f")[1]
    tot = re.search(r"^Total\s+(.*)$", page2, re.M).group(1).split()
    fed = re.search(r"^\s*Federal government7\s+(.*)$", page2, re.M).group(1).split()
    share = num(fed[4]) / num(tot[4]) * 100
    t = re.sub(r"\s+", " ", pdf(G19))
    fn = re.search(r"7\. Includes (student loans originated by the Department of Education under the Federal Direct Loan Program and the Perkins Loan Program)", t).group(1)
    return f"{share:.1f} percent ({fed[4]} of {tot[4]} billion dollars); the category includes {fn}"


def _m09():
    t = re.sub(r"\s+", " ", pdf(FSU))
    rate = num(re.search(r"Undergraduate \$([\d,.]+) \$721\.10", t).group(1))
    fee = num(re.search(r"does not include \$([\d,]+) per semester student affairs", t).group(1))
    return f"tuition {money(rate * 12)}, {money(rate * 12 + fee)} with the {money(fee)} fee"


def _m10():
    t = re.sub(r"\s+", " ", pdf(WMF23))
    a = num(re.search(r"transferred \$([\d,]+) donor-designated gifts", t).group(1))
    b = num(re.search(r"and \$([\d,]+) Foundation gifts to the Wikimedia Endowment", t).group(1))
    owed = num(re.search(r"the Foundation owed the Wikimedia Endowment \$([\d,]+)", t).group(1))
    assert "Donations that are donor-specified for the Wikimedia Endowment are not recognized as revenue" in t
    return f"{money(a + b)} transferred ({money(a)} donor-designated plus {money(b)} Foundation gifts); {money(owed)} owed at June 30, 2024; donor-specified gifts are not recognized as revenue"


ITEMS = [
    # ====================================================================== unstructured (20)
    dict(id="u01", category="unstructured", complexity="simple", docs=[IRS24], scope=IRS24,
         question="For 2025, at what modified adjusted gross income does the adoption credit begin to phase out, and at what income is it completely phased out?",
         reference="The adoption credit begins to phase out for modified adjusted gross income in excess of $259,190 and is completely phased out at $299,190 or more (Rev. Proc. 2024-40 section 2.04).",
         facts=[fact("start", "phase-out begins above $259,190", r"259190"), fact("end", "completely phased out at $299,190", r"299190")],
         passages=[P(IRS24, "begins to phase out under § 23(b)(2)(A) for taxpayers with modified adjusted gross income in excess of $259,190 and is completely phased out for taxpayers with modified adjusted gross income of $299,190 or more.")],
         answerable=True, absent=[], variations=[], note="stated thresholds in a prose paragraph; the same figures recur in section 2.19 (adoption assistance)"),
    dict(id="u02", category="unstructured", complexity="complex", docs=[IRS24], scope=IRS24,
         question="Does Rev. Proc. 2024-40 apply the annual gift tax exclusion to taxable years beginning in 2025 or to events in calendar year 2025, and what is the general rule for the other items?",
         reference="The annual exclusion for gifts (section 2.43) falls under the calendar year rule of section 3.02: the procedure applies to transactions or events occurring in calendar year 2025. The general rule in section 3.01 is that, except as provided in section 3.02, the procedure applies to taxable years beginning in 2025.",
         facts=[fact("cal", "gift exclusion follows calendar year 2025 events", r"calendar year"), fact("sec", "section 3.02 calendar year rule", r"3\.02"),
                fact("gen", "general rule: taxable years beginning in 2025", r"taxable years? beginning in 2025")],
         passages=[P(IRS24, ".01 General Rule. Except as provided in section 3.02 of this revenue procedure, this revenue procedure applies to taxable years beginning in 2025."),
                   P(IRS24, "Calendar Year Rule. This revenue procedure applies to transactions or events occurring in calendar year 2025 for purposes of sections 2.08"),
                   P(IRS24, "2.42 (valuation of qualified real property in decedent’s gross estate), 2.43 (annual exclusion for gifts), 2.44 (tax on arrow shafts)")],
         answerable=True, absent=[], variations=[], note="effective-date rule with a long enumerated exception list and cross-references to section numbers"),
    dict(id="u03", category="unstructured", complexity="complex", docs=[IRS24], scope=IRS24,
         question="For 2025, a dependent child with $2,000 of earned income files a return. What is the most the child's standard deduction can be?",
         reference=f"The dependent's standard deduction cannot exceed the greater of $1,350 or the sum of $450 and the individual's earned income. With $2,000 earned income the sum is $2,450, so the limit is {_u03()}.",
         facts=[fact("v", "$2,450", r"2450")],
         passages=[P(IRS24, "cannot exceed the greater of (1) $1,350, or (2) the sum of $450 and the individual’s earned income.")],
         answerable=True, absent=[], variations=[], recompute=_u03, note="greater-of rule with two branches; the lower branch ($1,350) is a distractor"),
    dict(id="u04", category="unstructured", complexity="simple", docs=[IRS23], scope=IRS23,
         question="For 2024, what annual deductible range and out-of-pocket cap define a high deductible health plan for self-only coverage?",
         reference="For self-only coverage the annual deductible must be not less than $2,800 and not more than $4,150, and annual out-of-pocket expenses (other than premiums) may not exceed $5,550.",
         facts=[fact("lo", "$2,800 minimum deductible", r"2800"), fact("hi", "$4,150 maximum deductible", r"4150"), fact("oop", "$5,550 out-of-pocket limit", r"5550")],
         passages=[P(IRS23, "has an annual deductible that is not less than $2,800 and not more than $4,150, and under which the annual out-of-pocket expenses required to be paid (other than for premiums) for covered benefits do not exceed $5,550.")],
         answerable=True, absent=[], variations=[], note="version-pair document: 2025 figures differ ($2,850 / $4,300 / $5,700), scoped to the 2024 revenue procedure"),
    dict(id="u05", category="unstructured", complexity="simple", docs=[FCC], scope=FCC,
         question="When does the FCC's Sixth Report and Order on the Affordable Connectivity Program take effect?",
         reference="It is effective thirty (30) days after publication of the text or summary in the Federal Register; the Part 54 rule amendments in Appendix A are likewise effective thirty days after publication.",
         facts=[fact("d", "30 days after Federal Register publication", r"(30|thirty)[^.]*(after|following)[^.]*publication", r"federal register")],
         passages=[P(FCC, "this Sixth Report and Order, IS ADOPTED and shall be effective thirty (30) days after publication of the text or summary thereof in the Federal Register.")],
         answerable=True, absent=[], variations=[], note="ordering clause; adopted August 3 2023 and released August 4 2023 are distractor dates"),
    dict(id="u06", category="unstructured", complexity="complex", docs=[FCC], scope=FCC,
         question="Can a household that is eligible for both the high-cost area benefit and the Tribal lands benefit receive both under the order, and what is the cap?",
         reference="No. The enhanced benefits are not cumulative: a participating provider can offer and seek reimbursement for only one ACP enhanced benefit, either the qualifying Tribal land benefit or the high-cost area benefit, per eligible household, up to the maximum of $75 per month, not both.",
         facts=[fact("no", "not both / not cumulative", r"\bnot both\b", r"not cumulative", r"\bno\b"), fact("cap", "$75 per month maximum", r"\$?75")],
         passages=[P(FCC, "the ACP enhanced benefits are not cumulative and thus, a participating provider can only offer and seek reimbursement for one ACP enhanced benefit to eligible households in such situations."),
                   P(FCC, "up to the maximum benefit amount of $75 per month, not both.")],
         answerable=True, absent=[], variations=[], note="interaction of two benefits; standard benefit ($30) is a distractor"),
    dict(id="u07", category="unstructured", complexity="complex", docs=[FCC], scope=FCC,
         question="If a provider approved for the ACP high-cost area benefit fails to submit its renewal by the deadline, when must it notify affected households, and what must the notices say?",
         reference="It must give written notice to its ACP households receiving the high-cost area benefit at least 30 days before the last date it is approved to offer the benefit and a second notice at least 15 days before that date. The notices must state: (1) that the provider will no longer offer the high-cost benefit; (2) the effective date of the loss; (3) that after that date the ACP-supported service will no longer be discounted at the higher subsidy amount; and (4) the amount the household will be expected to pay if it continues purchasing the service.",
         facts=[fact("n30", "first notice at least 30 days before", r"30 days"), fact("n15", "second notice at least 15 days before", r"15 days"),
                fact("c1", "will no longer offer the high-cost benefit", r"no longer (be )?offer"), fact("c2", "effective date of the loss", r"effective date"),
                fact("c3", "no longer discounted at the higher subsidy amount", r"(no longer|not) (be )?discounted|higher subsidy"), fact("c4", "amount the household will be expected to pay", r"amount[^.]*(pay|expected)")],
         passages=[P(FCC, "the provider shall provide written notice to its ACP households receiving the high-cost area benefit at least 30 days prior to the last date that the provider is approved to offer the high-cost area benefit and a second notice at least 15 days before the last date that the provider is approved to offer the high-cost area benefit."),
                   P(FCC, "(1) a statement that the provider will no longer be offering the high-cost benefit; (2) the effective date of the loss of the high-cost area benefit; (3) a statement that upon the effective date of the loss of the high-cost area benefit, the ACP-supported service purchased by the household will no longer be discounted at the higher subsidy amount; and (4) the amount the household will be expected to pay if it continues purchasing the service from the provider after the high-cost area benefit is no longer available.")],
         answerable=True, absent=[], variations=[], note="two timing facts plus a four-element content list; the same process also applies when USAC finds the provider no longer qualifies"),
    dict(id="u08", category="unstructured", complexity="complex", docs=[NJ25], scope=NJ25,
         question="Under the New Jersey standard terms revised June 3, 2025, how quickly must a contractor report a cybersecurity incident to the State, and what applies when the contract specifies no notification period?",
         reference="Contractors with access to or hosting the State's networks, systems, applications or information must report Cybersecurity Incidents to NJ OHSP within 72 hours of when they reasonably believe an incident has occurred. If the Waivered Contracts Supplement is not part of the contract and no notification period is specified in the Scope of Work, the contractor must notify the Using Agency as soon as practicable, but no less than one business day, after it reasonably believes an incident has occurred.",
         facts=[fact("h72", "72 hours to NJ OHSP", r"72 hours"), fact("ohsp", "report to NJ OHSP", r"ohsp|homeland security"),
                fact("fall", "otherwise notify the Using Agency as soon as practicable (one business day)", r"as soon as practicable", r"one business day|1 business day")],
         passages=[P(NJ25, "shall report Cybersecurity Incidents to the New Jersey Office of Homeland Security and Preparedness (NJ OHSP) at https://www.cyber.nj.gov/report/ within 72 hours of when the Contractor reasonably believes that a Cybersecurity Incident has occurred."),
                   P(NJ25, "the Contractor shall give notice of the Cybersecurity Incident to the Using Agency as soon as practicable, but no less than one business day, after the Contractor reasonably believes that a Cyber Security Incident has occurred.")],
         answerable=True, absent=[], variations=[], note="conditional with a fallback branch; the fallback sentence is on the following page"),
    dict(id="u09", category="unstructured", complexity="complex", docs=[NJ25], scope=NJ25,
         question="In the New Jersey standard terms revised June 3, 2025, what is the minimum automobile liability limit a contractor must carry, and when does the State have to be named as an additional insured?",
         reference="Automobile liability limits for bodily injury and property damage may not be less than $1,000,000 per occurrence as a combined single limit. The State must be named as an Additional Insured, with a blanket additional insured endorsement or equivalent, when the services being procured involve vehicle use on the State's behalf or on State controlled property.",
         facts=[fact("lim", "$1,000,000 per occurrence combined single limit", r"1000000"), fact("cond", "when services involve vehicle use on the State's behalf or State controlled property", r"vehicle use", r"state controlled property|state's behalf")],
         passages=[P(NJ25, "Automobile Liability Insurance which shall be written to cover any automobile used by the insured."),
                   P(NJ25, "and property damage shall not be less than $1,000,000 per occurrence as a combined single limit. The State must be named as an “Additional Insured” and a blanket additional insured endorsement or its equivalent must be provided when the services being procured involve vehicle use on the State’s behalf or on State controlled property;")],
         answerable=True, absent=[], variations=[], note="condition on the additional-insured requirement; other coverages also carry $1,000,000 limits"),
    dict(id="u10", category="unstructured", complexity="complex", docs=[NJ25], scope=NJ25,
         question="What notice periods does the New Jersey standard terms (revised June 3, 2025) set for the Director to terminate a contract for convenience and for cause, and can they be shortened?",
         reference="For convenience: no less than 30 days written notice to the contractor. For cause (failure to perform or comply, or continued poor performance): ten (10) days' notice with an opportunity to respond. In cases of emergency the Director may shorten the notice periods and may dispense with the opportunity to respond.",
         facts=[fact("conv", "30 days for convenience", r"30 days"), fact("cause", "ten days with opportunity to respond for cause", r"\b10\b|ten"), fact("emerg", "emergency: shorten periods / dispense with opportunity to respond", r"emergenc")],
         passages=[P(NJ25, "the Director may terminate this contract at any time, in whole or in part, for the convenience of the State, upon no less than 30 days written notice to the contractor;"),
                   P(NJ25, "the Director may terminate the contract, in whole or in part, upon ten (10) days’ notice to the contractor with an opportunity to respond;"),
                   P(NJ25, "In cases of emergency the Director may shorten the time periods of notification and may dispense with an opportunity to respond;")],
         answerable=True, absent=[], variations=[], note="lettered subsections A-D with a nested exception; two different notice periods"),
    dict(id="u11", category="unstructured", complexity="simple", docs=[CFR14], scope=CFR14,
         question="Under 14 CFR 107.9, within how many days must a remote pilot in command report an operation that caused serious injury or loss of consciousness?",
         reference="No later than 10 calendar days after the operation, the remote pilot in command must report to the FAA any operation involving at least serious injury to any person or any loss of consciousness.",
         facts=[fact("d", "10 calendar days", r"\b10\b|ten"), fact("faa", "report to the FAA", r"faa")],
         passages=[P(CFR14, "No later than 10 calendar days after an operation that meets the criteria of either paragraph (a) or (b) of this section, a remote pilot in command must report to the FAA, in a manner acceptable to the Administrator, any operation of the small unmanned aircraft involving at least:")],
         answerable=True, absent=[], variations=[], note="deadline lookup in a two-column CFR; the $500 property threshold is a distractor"),
    dict(id="u12", category="unstructured", complexity="simple", docs=[NJ25], scope=NJ25,
         question="In section 2.10 of the New Jersey standard terms revised June 3, 2025, what does paragraph F say about gifts, and which paragraphs does it cite?",
         reference="Paragraph F says the provisions cited in paragraphs 2.8A through 2.8E shall not be construed to prohibit a State officer or employee or Special State officer or employee from receiving gifts from or contracting with vendors under the same terms and conditions as are offered or made available to members of the general public, subject to any guidelines the State Ethics Commission may promulgate under paragraph 3c of Executive Order No. 189.",
         facts=[fact("ref", "cites paragraphs 2.8A through 2.8E", r"2\.8a (through|to|-) ?2\.8e"), fact("gift", "not prohibited if same terms as the general public", r"general public")],
         passages=[P(NJ25, "F. The provisions cited above in paragraphs 2.8A through 2.8E shall not be construed to prohibit a State officer or employee or Special State officer or employee from receiving gifts from or contracting with vendors under the same terms and conditions as are offered or made available to members of the general public subject to any guidelines the Executive Commission on Ethical Standards, now known as the State Ethics Commission may promulgate under paragraph 3c of Executive Order No. 189.")],
         answerable=True, absent=[], variations=[], note="version-pair document: the 2026-10-21 revision cites 2.10A through 2.10E here; scoped to the 2025 revision"),
    dict(id="u13", category="unstructured", complexity="simple", docs=[NJ26], scope=NJ26,
         question="In the New Jersey standard terms revised October 21, 2026, the audit notice and dispute resolution clause says no audit right is created; which section of the Supplement does it refer to?",
         reference="Section 5.15 of the Supplement: in the event the contractor's proposal or Standard Form Agreement does not permit audits of the State's usage of Contractor Intellectual Property, Section 5.15 of this Supplement shall not be interpreted to provide such an audit right.",
         facts=[fact("sec", "Section 5.15", r"5\.15")],
         passages=[P(NJ26, "State’s usage of Contractor Intellectual Property, Section 5.15 of this Supplement shall not be interpreted to provide such an audit right.")],
         answerable=True, absent=[], variations=[], note="version-pair document: the 2025 revision says Section 5.19 in this sentence; scoped to the 2026 revision (subtle cross-reference change)"),
    dict(id="u14", category="unstructured", complexity="complex", docs=[GTC225], scope=GTC225,
         question="In California's General Terms and Conditions GTC 02/2025, what contract dollar amounts trigger the Child Support Compliance Act clause and the priority hiring clause?",
         reference="The Child Support Compliance Act clause (clause 16) applies to any Agreement in excess of $100,000. The priority hiring considerations clause (clause 18) applies if the Contract includes services in excess of $200,000, requiring priority consideration in filling vacancies in positions funded by the Contract to qualified recipients of aid under Welfare and Institutions Code Section 11200.",
         facts=[fact("cs", "child support clause over $100,000", r"100000"), fact("ph", "priority hiring clause over $200,000", r"200000")],
         passages=[P(GTC225, "16. CHILD SUPPORT COMPLIANCE ACT: For any Agreement in excess of $100,000, the contractor acknowledges in accordance with Public Contract Code 7110, that:"),
                   P(GTC225, "18. PRIORITY HIRING CONSIDERATIONS: If this Contract includes services in excess of $200,000, the Contractor shall give priority consideration in filling vacancies in positions funded by the Contract to qualified recipients of aid under Welfare and Institutions Code Section 11200")],
         answerable=True, absent=[], variations=[], note="two thresholds in different numbered clauses; one applies to the Agreement and the other to the services"),
    dict(id="u15", category="unstructured", complexity="complex", docs=[GTC225], scope=GTC225,
         question="If a contractor committed to DVBE participation, what must it report after final payment under the GTC 02/2025 terms, and by when?",
         reference="Within 60 days of receiving final payment (or within such other time period as may be specified elsewhere in the Contract), the contractor must certify in a report to the awarding department: (1) the total amount the prime Contractor received under the Contract; (2) the name and address of the DVBE(s) that participated; (3) the amount each DVBE received from the prime Contractor; (4) that all payments under the Contract have been made to the DVBE; and (5) the actual percentage of DVBE participation achieved.",
         facts=[fact("t", "within 60 days of final payment", r"60 days"), fact("i1", "total amount the prime contractor received", r"total amount"), fact("i2", "name and address of the DVBEs", r"name and address"),
                fact("i3", "amount each DVBE received", r"amount each dvbe"), fact("i4", "all payments have been made to the DVBE", r"all payments"), fact("i5", "actual percentage of DVBE participation achieved", r"actual percentage")],
         passages=[P(GTC225, "If for this Contract Contractor made a commitment to achieve disabled veteran business enterprise (DVBE) participation, then Contractor must within 60 days of receiving final payment under this Contract (or within such other time period as may be specified elsewhere in this Contract) certify in a report to the awarding department: (1) the total amount the prime Contractor received under the Contract; (2) the name and address of the DVBE(s) that participated in the performance of the Contract; (3) the amount each DVBE received from the prime Contractor; (4) that all payments under the Contract have been made to the DVBE; and (5) the actual percentage of DVBE participation that was achieved.")],
         answerable=True, absent=[], variations=[], note="five-element list under a conditional; the small business paragraph (a) has a similar deadline but a single reported item"),
    dict(id="u16", category="unstructured", complexity="complex", docs=[CFR29], scope=CFR29,
         question="Under 29 CFR 1910.147, how often must the energy control procedure be inspected, who may perform the inspection, and what must the employer certify?",
         reference="The employer must conduct a periodic inspection of the energy control procedure at least annually. It must be performed by an authorized employee other than the one(s) using the procedure being inspected. The employer must certify that the inspections were performed; the certification identifies the machine or equipment on which the procedure was used, the date of the inspection, the employees included in the inspection, and the person performing the inspection.",
         facts=[fact("f", "at least annually", r"annual"), fact("who", "authorized employee other than those using the procedure", r"other than"), fact("c1", "machine or equipment", r"machine or equipment"), fact("c2", "date of the inspection", r"date"),
                fact("c3", "employees included", r"employees included|included in the inspection"), fact("c4", "person performing the inspection", r"person performing")],
         passages=[P(CFR29, "(6) Periodic inspection. (i) The employer shall conduct a periodic inspection of the energy control procedure at least annually to ensure that the procedure and the requirements of this standard are being followed."),
                   P(CFR29, "(A) The periodic inspection shall be perfomed by an authorized employee other than the ones(s) utilizing the energy control procedure being inspected."),
                   P(CFR29, "The certification shall identify the machine or equipment on which the energy control procedure was being utilized, the date of the inspection, the employees included in the inspection, and the person performing the inspection.")],
         answerable=True, absent=[], variations=[], note="paragraph (c)(6) with nested lettered sub-items; the source text contains the typo 'perfomed'"),
    dict(id="u17", category="unstructured", complexity="complex", docs=[HUD], scope=HUD,
         question="In the HUD model lease, what increase in household income must the tenant report between regular recertifications, and what can the landlord do if the tenant does not report interim changes?",
         reference="The tenant must advise the landlord immediately if the household's income cumulatively increases by $200 or more a month (also if a household member moves out, or an unemployed adult member obtains employment). If the tenant does not advise the landlord of these interim changes, the landlord may increase the tenant's rent to the HUD-approved market rent, only in accordance with the time frames and administrative procedures in HUD's regulations, handbooks and instructions.",
         facts=[fact("amt", "$200 or more a month cumulative increase", r"200"), fact("rem", "landlord may raise rent to the HUD-approved market rent", r"market rent")],
         passages=[P(HUD, "(3) The household's income cumulatively increases by $200 or more a month."),
                   P(HUD, "c. If the Tenant does not advise the Landlord of these interim changes, the Landlord may increase the Tenant's rent to the HUD-approved market rent.")],
         answerable=True, absent=[], variations=[], note="paragraph 16 sub-items a and c; decreases may be reported voluntarily under 16b (distractor)"),
    dict(id="u18", category="unstructured", complexity="complex", docs=[HUD], scope=HUD,
         question="When a landlord terminates a HUD model lease for other good cause, how far in advance must the notice be given and how is it delivered, and what must every termination notice tell the tenant about discussing the termination?",
         reference="For termination for other good cause the notice must be mailed to the Tenant and hand-delivered to the dwelling unit in the manner required by HUD at least 30 days before the date the Tenant must move, in accordance with State law requirements. All termination notices must advise the Tenant that he/she has 10 days within which to discuss the proposed termination with the Landlord; the 10-day period begins on the earlier of the date the notice was hand-delivered to the unit or the day after the date the notice is mailed.",
         facts=[fact("n30", "30 days before the move date", r"30 days"), fact("del", "mailed and hand-delivered", r"hand-?delivered"), fact("d10", "10 days to discuss", r"10 days|10-day"), fact("start", "10 days start on earlier of hand-delivery or the day after mailing", r"earlier")],
         passages=[P(HUD, "the termination notice must be mailed to the Tenant and hand- delivered to the dwelling unit in the manner required by HUD at least 30 days before the date the Tenant will be required to move from the unit and in accordance with State law requirements."),
                   P(HUD, "advise the Tenant that he/she has 10 days within which to discuss the proposed termination of tenancy with the Landlord. The 10-day period will begin on the earlier of the date the notice was hand-delivered to the unit or the day after the date the notice is mailed.")],
         answerable=True, absent=[], variations=[], note="paragraph 23 with nested lettering and a page break between the two required sentences; hyphenated 'hand- delivered'"),
    dict(id="u19", category="unstructured", complexity="complex", docs=[CFR29], scope=CFR29,
         question="Under 29 CFR 1910.147(c)(4), when may an employer skip documenting the energy control procedure for a particular machine?",
         reference="The employer need not document the procedure when all of the following exist: (1) the machine has no potential for stored or residual energy or reaccumulation of stored energy after shut down which could endanger employees; (2) it has a single energy source which can be readily identified and isolated; (3) isolation and locking out of that source will completely deenergize and deactivate the machine; (4) the machine is isolated from that source and locked out during servicing or maintenance; (5) a single lockout device will achieve a locked-out condition; (6) the lockout device is under the exclusive control of the authorized employee performing the servicing; (7) the servicing does not create hazards for other employees; and (8) the employer, in utilizing this exception, has had no accidents involving the unexpected activation or reenergization of the machine during servicing or maintenance.",
         facts=[fact("all", "all eight elements must exist", r"all of the following|all eight|all 8"), fact("src", "single readily identified energy source", r"single energy source"), fact("lock", "a single lockout device achieves locked-out condition", r"single lockout device"),
                fact("ctl", "exclusive control of the authorized employee", r"exclusive control"), fact("oth", "no hazards to other employees", r"other employees"), fact("acc", "no accidents with unexpected activation or reenergization", r"no accidents")],
         passages=[P(CFR29, "NOTE: Exception: The employer need not document the required procedure for a particular machine or equipment, when all of the following elements exist: (1) The machine or equipment has no potential for stored or residual energy or reaccumulation of stored energy after shut down which could endanger employees; (2) the machine or equipment has a single energy source which can be readily identified and isolated; (3) the isolation and locking out of that energy source will completely deenergize and deactivate the machine or equipment; (4) the machine or equipment is isolated from that energy source and locked out during servicing or maintenance; (5) a single lockout device will achieve a locked-out condition; (6) the lockout device is under the exclusive control of the authorized employee performing the servicing or maintenance; (7) the servicing or maintenance does not create hazards for other employees; and (8) the employer, in utilizing this exception, has had no accidents involving the unexpected activation or reenergization of the machine or equipment during servicing or maintenance.")],
         answerable=True, absent=[], variations=[], note="eight cumulative conditions in a NOTE; a partial list should not pass because all eight are required"),
    dict(id="u20", category="unstructured", complexity="complex", docs=[CFR14], scope=CFR14,
         question="What are the groundspeed, altitude and visibility limits in 14 CFR 107.51, and is there any exception to the 400 foot altitude limit?",
         reference="Groundspeed may not exceed 87 knots (100 miles per hour). Altitude cannot be higher than 400 feet above ground level, unless the aircraft is flown within a 400-foot radius of a structure and does not fly higher than 400 feet above the structure's immediate uppermost limit. Minimum flight visibility, as observed from the control station, must be no less than 3 statute miles.",
         facts=[fact("spd", "87 knots (100 mph)", r"87 knots", r"100 miles per hour|100 mph"), fact("alt", "400 feet above ground level", r"400[- ]f(ee|oo)t|400 feet"), fact("exc", "exception within 400-foot radius of a structure, not above 400 feet over its uppermost limit", r"structure"),
                fact("vis", "3 statute miles flight visibility", r"3 statute miles|three statute miles")],
         passages=[P(CFR14, "(a) The groundspeed of the small unmanned aircraft may not exceed 87 knots (100 miles per hour). (b) The altitude of the small unmanned aircraft cannot be higher than 400 feet above ground level, unless the small unmanned aircraft: (1) Is flown within a 400-foot radius of a structure; and (2) Does not fly higher than 400 feet above the structure’s immediate uppermost limit. (c) The minimum flight visibility, as observed from the location of the control station must be no less than 3 statute miles.")],
         answerable=True, absent=[], variations=[], note="lettered paragraphs with a two-part exception; cloud distances in (d) are not asked"),
    # ====================================================================== mixed numerical + textual (10)
    dict(id="m01", category="mixed", complexity="complex", docs=[IRS24], scope=IRS24,
         question="For tax year 2025, an unmarried individual who is not a surviving spouse or head of household has $120,000 of taxable income. What is the regular income tax under the Rev. Proc. 2024-40 rate tables?",
         reference=f"The unmarried-individuals table (Table 3, section 1(j)(2)(C)) applies. Taxable income of $120,000 is over $103,350 but not over $197,300, so the tax is $17,651 plus 24% of the excess over $103,350: $17,651 + 0.24 x $16,650 = {_m01()}.",
         facts=[fact("tax", "$21,647", r"21647"), fact("tbl", "unmarried individuals table / 24% bracket", r"unmarried", r"24 ?%|24 percent")],
         passages=[P(IRS24, "TABLE 3 - Section 1(j)(2)(C) – Unmarried Individuals (other than Surviving Spouses and Heads of Households)"),
                   P(IRS24, "Over $103,350 but $17,651 plus 24% of not over $197,300 the excess over $103,350")],
         answerable=True, absent=[], variations=[], recompute=_m01, note="choose the right filing-status table from heading text, then the bracket, then compute; the HoH and MFJ tables are distractors"),
    dict(id="m02", category="mixed", complexity="complex", docs=[IRS24], scope=IRS24,
         question="For 2025, how much regular tax does a head of household owe on $90,000 of taxable income according to Rev. Proc. 2024-40?",
         reference=f"The heads of households table (Table 2, section 1(j)(2)(B)) applies. $90,000 is over $64,850 but not over $103,350, so the tax is $7,442 plus 22% of the excess over $64,850: $7,442 + 0.22 x $25,150 = {_m02()}.",
         facts=[fact("tax", "$12,975", r"12975"), fact("tbl", "heads of households table / 22% bracket", r"head", r"22 ?%|22 percent")],
         passages=[P(IRS24, "TABLE 2 - Section 1(j)(2)(B) – Heads of Households"),
                   P(IRS24, "Over $64,850 but $7,442 plus 22% of not over $103,350 the excess over $64,850")],
         answerable=True, absent=[], variations=[], recompute=_m02, note="same structure as m01 with a different status table and bracket"),
    dict(id="m03", category="mixed", complexity="complex", docs=[IRS24], scope=IRS24,
         question="For 2025, what is the full standard deduction for an unmarried 68-year-old who cannot be claimed as a dependent and is not a surviving spouse?",
         reference=f"The basic standard deduction for unmarried individuals is $15,000. The additional standard deduction for the aged or the blind is $1,600, increased to $2,000 if the individual is also unmarried and not a surviving spouse. So the total is $15,000 + $2,000 = {_m03()}.",
         facts=[fact("tot", "$17,000", r"17000"), fact("add", "additional amount $2,000 for unmarried", r"2000")],
         passages=[P(IRS24, "Unmarried Individuals (other than Surviving Spouses and Heads of $15,000 Households) (§ 1(j)(2)(C))"),
                   P(IRS24, "(3) Aged or blind. For taxable years beginning in 2025, the additional standard deduction amount under § 63(f) for the aged or the blind is $1,600. The additional standard deduction amount is increased to $2,000 if the individual is also unmarried and not a surviving spouse.")],
         answerable=True, absent=[], variations=[], recompute=_m03, note="table value plus a conditional prose amount; $1,600 is the distractor for a person who is not unmarried"),
    dict(id="m04", category="mixed", complexity="complex", docs=[IRS24], scope=IRS24,
         question="For 2025, for a taxpayer with two qualifying children, how much higher is the completed earned income credit phaseout amount for married filing jointly than for other filing statuses, and what investment income level makes the credit unavailable?",
         reference=f"With two qualifying children the completed phaseout amount is $64,430 for married filing jointly and $57,310 for all other filing statuses, so the joint amount is {_m04()}. Under section 32(i), the earned income credit is not allowed if the aggregate amount of certain investment income exceeds $11,950.",
         facts=[fact("diff", "$7,120 higher", r"7120"), fact("mfj", "MFJ $64,430", r"64430"), fact("oth", "other statuses $57,310", r"57310"), fact("inv", "investment income limit $11,950", r"11950")],
         passages=[P(IRS24, "Completed Phaseout Amount $57,554 $64,430 $68,675 $26,214"),
                   P(IRS24, "Completed Phaseout Amount (All $50,434 $57,310 $61,555 $19,104"),
                   P(IRS24, "the earned income tax credit is not allowed under § 32(i) if the aggregate amount of certain investment income exceeds $11,950.")],
         answerable=True, absent=[], variations=[], recompute=_m04, note="two rows of a column-by-children table (take the Two column) and a separate prose limit; Three-or-more and None columns are distractors"),
    dict(id="m05", category="mixed", complexity="complex", docs=[IRS23], scope=IRS23,
         question="For 2024, what is the regular tax for an estate with $10,000 of taxable income under Rev. Proc. 2023-34?",
         reference=f"The estates and trusts table (Table 5, section 1(j)(2)(E)) applies. $10,000 is over $3,100 but not over $11,150, so the tax is $310 plus 24% of the excess over $3,100: $310 + 0.24 x $6,900 = {_m05()}.",
         facts=[fact("tax", "$1,966", r"1966"), fact("tbl", "estates and trusts table", r"estate")],
         passages=[P(IRS23, "TABLE 5 - Section 1(j)(2)(E) – Estates and Trusts"),
                   P(IRS23, "Over $3,100 but $310 plus 24% of not over $11,150 the excess over $3,100")],
         answerable=True, absent=[], variations=[], recompute=_m05, note="2024 figures (2025 table in the sister revenue procedure differs: $3,150 / $315); estates and trusts have only four brackets"),
    dict(id="m06", category="mixed", complexity="simple", docs=[RPV], scope=RPV,
         question="Under the Rancho Palos Verdes master schedule of fees effective 7/1/2025, what would a local non-profit pay for a block party permit?",
         reference=f"The block party permit fee is $483, and the note (Ordinance No. 581) provides a 50% waiver for a local non-profit (and 100% for an RPV HOA and free speech events). A local non-profit therefore pays {_m06()}.",
         facts=[fact("amt", "$241.50", r"241\.5"), fact("fee", "base fee $483", r"483"), fact("w", "50% waiver", r"50 ?%|half")],
         passages=[P(RPV, "BLOCK PARTY PERMIT Ordinance No. 581 - 50% waiver for $483 local non-profit, 100% waiver for RPV HOA and free speech events")],
         answerable=True, absent=[], variations=[], recompute=_m06, note="fee in the Fee column and the waiver condition in the Notes column of the same row; distractor: the separate $483 'BLOCK PARTY/PRIVATE EVENT' rows with other fees"),
    dict(id="m07", category="mixed", complexity="simple", docs=[RPV], scope=RPV,
         question="What is the traffic control inspection fee for a utility project that lasts three consecutive days, according to the Rancho Palos Verdes fee schedule effective 7/1/2025?",
         reference=f"For a utility project the fee is $536 for the first day plus $260 for each additional day. Three days means the first day plus two additional days: $536 + 2 x $260 = {_m07()}.",
         facts=[fact("tot", "$1,056", r"1056"), fact("first", "$536 first day", r"536"), fact("add", "$260 each additional day", r"260")],
         passages=[P(RPV, "Utility Project FOR FIRST DAY PLUS $260 PER EACH $536 ADDITIONAL DAY")],
         answerable=True, absent=[], variations=[], recompute=_m07, note="Notes column gives the per-day add-on and Fee column the first-day amount; Non-Utility ($268 + $130) and Street Closure rows are distractors"),
    dict(id="m08", category="mixed", complexity="complex", docs=[G19], scope=G19,
         question="In the Fed's G.19 consumer credit release, what share of total consumer credit outstanding at the end of 2025 (not seasonally adjusted) was held by the federal government, and what loans does that category include?",
         reference=f"Federal government holdings were 1,578.0 billion dollars out of total consumer credit of 5,098.8 billion dollars, i.e. {_m08()}, plus Federal Family Education Program loans that the government purchased under the Ensuring Continued Access to Student Loans Act (footnote 7).",
         facts=[fact("sh", "about 30.9 percent", r"30\.9"), fact("sl", "includes student loans (Direct Loan and Perkins)", r"student loans", r"direct loan|perkins")],
         passages=[P(G19, "Total 4,512.7 4,858.4 4,988.2 4,947.2 5,098.8"),
                   P(G19, "Federal government7 1,436.4 1,487.3 1,462.2 1,518.0 1,578.0"),
                   P(G19, "7. Includes student loans originated by the Department of Education under the Federal Direct Loan Program and the Perkins Loan Program, as well as Federal Family Education Program loans that the government purchased under the Ensuring Continued Access to Student Loans Act.")],
         answerable=True, absent=[], variations=[], recompute=_m08, note="2025 annual column of the levels table plus footnote 7; the 'Major types of credit' section repeats Federal government (nonrevolving) with the same value"),
    dict(id="m09", category="mixed", complexity="complex", docs=[FSU], scope=FSU,
         question="At FSU in 2023-24, what is the standard tuition for a Florida undergraduate taking 12 credit hours in a semester, and does that figure include the student affairs fee?",
         reference=f"Standard tuition for a Florida undergraduate is $215.55 per credit hour, so 12 credit hours is $2,586.60. The charge does not include the $25 per semester student affairs facility use/FSUCard fee, so with that fee the total would be $2,611.60: {_m09()}.",
         facts=[fact("t", "$2,586.60", r"2586\.6"), fact("fee", "does not include the $25 per semester fee", r"not include|excludes?|plus", r"\b25\b")],
         passages=[P(FSU, "Standard tuition charges for one credit hour in 2023-24 (does not include $25 per semester student affairs facility use/FSUCard fee; Medical is block tuition"),
                   P(FSU, "Undergraduate $215.55 $721.10")],
         answerable=True, absent=[], variations=[], recompute=_m09, note="per-credit rate in a Florida/Non-Florida table and an exclusion in the lead-in text; the Non-Florida rate ($721.10) is a distractor"),
    dict(id="m10", category="mixed", complexity="complex", docs=[WMF23], scope=WMF23,
         question="In Wikimedia Foundation's FY2023-24 audited statements, how much did the Foundation transfer to the Wikimedia Endowment during the year, how much did it still owe the Endowment at June 30, 2024, and are donor-specified gifts recognized as Foundation revenue?",
         reference=f"The Foundation transferred {_m10()}. Donations that are not donor-specified for the Endowment are recognized both as contributions revenue and awards and grants expense.",
         facts=[fact("tr", "$11,330,949 transferred", r"11330949"), fact("owe", "$525,607 owed at June 30, 2024", r"525607"), fact("rev", "donor-specified gifts are not recognized as revenue", r"not recognized")],
         passages=[P(WMF23, "Donations payable to Wikimedia Endowment 525,607 5,274,448"),
                   P(WMF23, "The Foundation transferred $10,706,812 donor-designated gifts and $624,137 Foundation gifts to the Wikimedia Endowment during the year ended June 30, 2024."),
                   P(WMF23, "Donations that are donor-specified for the Wikimedia Endowment are not recognized as revenue to the Foundation, whereas donations that are not donor-specified for the Wikimedia Endowment are recognized both as contributions revenue and awards and grants expense to the Foundation.")],
         answerable=True, absent=[], variations=[], recompute=_m10, note="balance sheet payable (table) plus a sum of two figures and an accounting-treatment rule in Note 10 prose; the 2024 column of the sister FY2024-25 report may be reclassified"),
]
