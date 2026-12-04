# ruff: noqa: C408
"""qual100 part e: 12 answerable multi_doc items (complex), each needing facts from exactly two documents, no scope.
Reference answers were prepared by an AI assistant and verified by code / verify_items.py; NOT independently human-validated."""
import re
import subprocess
from pathlib import Path

CORPUS = Path(__file__).resolve().parent.parent.parent / "local-archive" / "qual100-2026-12-05" / "documents"


def fact(i, text, *patterns):
    return {"id": i, "text": text, "any": list(patterns)}


def P(doc, text, kind="text"):
    return {"doc": doc, "text": text, "kind": kind}


def _pdf(name):
    return subprocess.run(["pdftotext", str(CORPUS / name), "-"], capture_output=True, check=True, text=True).stdout


def _flat(name):
    return re.sub(r"\s+", " ", _pdf(name))


MPL, EPL, AGPL = "mozilla_public_license_2_0.txt", "eclipse_public_license_2_0.txt", "gnu_agpl_3_0.txt"
F23_02, F23_12, F24_05 = "fomc_minutes_2023_02.pdf", "fomc_minutes_2023_12.pdf", "fomc_minutes_2024_05.pdf"
B03, B06 = "bea_personal_income_outlays_2024_03.pdf", "bea_personal_income_outlays_2024_06.pdf"
WS, JWT = "rfc6455_websocket.txt", "rfc7519_jwt.txt"


def _e07():
    a = float(re.search(r"primary credit rate to ([\d.]+) percent, effective February 2, 2023", _flat(F23_02)).group(1))
    b = float(re.search(r"primary credit rate at the existing level of ([\d.]+) percent, effective December 14, 2023", _flat(F23_12)).group(1))
    return (f"The primary credit rate was {a:g} percent (raised effective February 2, 2023, February 2023 minutes) and "
            f"{b:g} percent (December 14, 2023, December 2023 minutes), so the December 2023 rate is {b - a:.2f} percentage point higher.")


def _e08():
    a = float(re.search(r"stood at ([\d.]+) percent in November", _flat(F23_12)).group(1))
    b = float(re.search(r"unemployment rate ticked down to ([\d.]+) percent in March", _flat(F24_05)).group(1))
    hi = "May 2024" if b > a else "December 2023"
    return (f"The staff review in the May 2024 minutes cites {b:g} percent (March) versus {a:g} percent (November) in the December 2023 minutes; "
            f"the {hi} figure is higher by {abs(b - a):.1f} percentage point.")


def _e10():
    a = float(re.search(r"Personal saving was \$([\d.]+) billion in March", _flat(B03)).group(1))
    b = float(re.search(r"Personal saving was \$([\d.]+) billion in June", _flat(B06)).group(1))
    return (f"Personal saving was ${a:.1f} billion in March 2024 and ${b:.1f} billion in June 2024, so June was ${b - a:.1f} billion higher; "
            f"the personal saving rate rose from 3.2 percent to 3.4 percent.")


def _e11():
    a = float(re.search(r"Personal income increased \$([\d.]+) billion \(0\.5 percent at a monthly rate\) in March", _flat(B03)).group(1))
    b = float(re.search(r"Personal income increased \$([\d.]+) billion \(0\.2 percent at a monthly rate\) in June", _flat(B06)).group(1))
    return (f"In the June 2024 release personal income increased ${b:.1f} billion (0.2 percent) versus ${a:.1f} billion (0.5 percent) in March, "
            f"so the March increase was ${a - b:.1f} billion larger.")


ITEMS = [
    dict(id="e01", category="multi_doc", complexity="complex", docs=[MPL, EPL], scope=None,
         question="If I sue someone for patent infringement, do I lose my rights under the Mozilla license and under the Eclipse Public License 2.0, and which kinds of lawsuits are carved out in each?",
         reference=("Mozilla Public License 2.0 (Section 5.2): if You initiate litigation asserting a patent infringement claim alleging that a Contributor Version infringes any patent, "
                    "the rights granted to You by all Contributors under Section 2.1 terminate, but declaratory judgment actions, counter-claims and cross-claims are excluded. "
                    "EPL 2.0 (Section 7): if Recipient institutes patent litigation alleging that the Program itself infringes the Recipient's patent(s), the Recipient's rights under Section 2(b) terminate "
                    "as of the date the litigation is filed; cross-claims and counterclaims are included, and only combinations of the Program with other software or hardware are excluded."),
         facts=[fact("mpl_excl", "MPL excludes declaratory judgment, counter-claims, cross-claims", r"declaratory judgment"),
                fact("mpl_rights", "MPL: rights under 2.1 from all Contributors terminate", r"2\.1"),
                fact("epl_incl", "EPL includes cross-claims/counterclaims", r"cross-?claim"),
                fact("epl_comb", "EPL excludes combinations with other software or hardware", r"combination"),
                fact("epl_2b", "EPL: rights under Section 2(b) terminate when litigation is filed", r"2\(b\)")],
         passages=[P(MPL, "5.2. If You initiate litigation against any entity by asserting a patent infringement claim (excluding declaratory judgment actions, counter-claims, and cross-claims) alleging that a Contributor Version directly or indirectly infringes any patent, then the rights granted to You by any and all Contributors for the Covered Software under Section 2.1 of this License shall terminate."),
                   P(EPL, "If Recipient institutes patent litigation against any entity (including a cross-claim or counterclaim in a lawsuit) alleging that the Program itself (excluding combinations of the Program with other software or hardware) infringes such Recipient's patent(s), then such Recipient's rights granted under Section 2(b) shall terminate as of the date such litigation is filed.")],
         answerable=True, variations=[],
         note="Document identified by description; opposite treatment of cross-claims; condition/exception must be kept from each document."),
    dict(id="e02", category="multi_doc", complexity="complex", docs=[MPL, EPL], scope=None,
         question="Which licenses count as a 'Secondary License' in mozilla_public_license_2_0.txt compared with eclipse_public_license_2_0.txt?",
         reference=("In the Mozilla Public License 2.0, Secondary License means the GNU General Public License, Version 2.0, the GNU Lesser General Public License, Version 2.1, "
                    "the GNU Affero General Public License, Version 3.0, or any later versions of those licenses. In the Eclipse Public License 2.0 it means only the GNU General Public License, "
                    "Version 2.0, or any later versions of that license, including any exceptions or additional permissions identified by the initial Contributor."),
         facts=[fact("mpl_gpl", "MPL includes GPL 2.0", r"general public license,? version 2\.0|gpl.{0,10}2\.0"),
                fact("mpl_lgpl", "MPL includes LGPL 2.1", r"lesser general public license,? version 2\.1|lgpl.{0,10}2\.1"),
                fact("mpl_agpl", "MPL includes AGPL 3.0", r"affero general public license,? version 3\.0|agpl.{0,10}3"),
                fact("epl_gpl", "EPL: GPL 2.0 or later, incl. exceptions or additional permissions identified by the initial Contributor", r"exceptions or additional permissions|initial contributor")],
         passages=[P(MPL, '1.12. "Secondary License" means either the GNU General Public License, Version 2.0, the GNU Lesser General Public License, Version 2.1, the GNU Affero General Public License, Version 3.0, or any later versions of those licenses.'),
                   P(EPL, '"Secondary License" means either the GNU General Public License, Version 2.0, or any later versions of that license, including any exceptions or additional permissions as identified by the initial Contributor.')],
         answerable=True, variations=[],
         note="Two documents named by exact file-like names; defined-term lists that differ (superset vs single item)."),
    dict(id="e03", category="multi_doc", complexity="complex", docs=[AGPL, MPL], scope=None,
         question="Does the AGPL 3.0 require a modified version to offer source code to people who only use it over a network, and does the Mozilla Public License 2.0 have the same requirement?",
         reference=("Only the AGPL has it: AGPL 3.0 Section 13 requires that, if you modify the Program, your modified version must prominently offer all users interacting with it remotely through a computer network "
                    "(if your version supports such interaction) an opportunity to receive the Corresponding Source at no charge. The Mozilla Public License 2.0 has no such network-use clause: its source "
                    "obligations are triggered by distribution (Section 3.1, distribution of Source Code Form; Section 3.2, distribution of Executable Form)."),
         facts=[fact("agpl_yes", "AGPL Section 13 requires offering source to remote network users of a modified version", r"section 13|remote(ly)? .{0,40}network|network.{0,40}(interact|users)"),
                fact("mod", "applies when you modify the Program", r"modif"),
                fact("mpl_no", "MPL has no such requirement; triggered by distribution", r"(mozilla|mpl).{0,160}(not|no |only|distribut)|(not|no |only|distribut).{0,160}(mozilla|mpl)|distribut")],
         passages=[P(AGPL, "if you modify the Program, your modified version must prominently offer all users interacting with it remotely through a computer network (if your version supports such interaction) an opportunity to receive the Corresponding Source of your version"),
                   P(MPL, "If You distribute Covered Software in Executable Form then: (a) such Covered Software must also be made available in Source Code Form"),
                   P(MPL, "All distribution of Covered Software in Source Code Form, including any Modifications that You create or to which You contribute, must be under the terms of this License.")],
         answerable=True, variations=[],
         note="Fact present in only one of the two documents; answer must state the other does not have it, supported by the distribution-triggered clauses."),
    dict(id="e04", category="multi_doc", complexity="complex", docs=[MPL, AGPL], scope=None,
         question="After I stop violating the license, how long does the copyright holder have to notify me before my rights come back for good, and is there a shorter cure window after a first notice - is that the same in the AGPL and in the Mozilla license?",
         reference=("Yes, they agree. Mozilla Public License 2.0 (Section 5.1): grants are reinstated on an ongoing basis if the Contributor fails to notify You of the non-compliance by some reasonable means prior to 60 days after You have come back into compliance; "
                    "also reinstated if the first notice of non-compliance from that Contributor is received and You become compliant prior to 30 days after receipt of the notice. "
                    "GNU AGPL 3.0 (Section 8): the license is reinstated permanently if the copyright holder fails to notify of the violation prior to 60 days after the cessation; and also if it is the first notice from that holder and you cure the violation prior to 30 days after receipt of the notice."),
         facts=[fact("d60", "60 days", r"\b60\b|sixty"),
                fact("d30", "30 days after first notice", r"\b30\b|thirty"),
                ],
         passages=[P(MPL, "on an ongoing basis, if such Contributor fails to notify You of the non-compliance by some reasonable means prior to 60 days after You have come back into compliance."),
                   P(MPL, "this is the first time You have received notice of non-compliance with this License from such Contributor, and You become compliant prior to 30 days after Your receipt of the notice."),
                   P(AGPL, "permanently, if the copyright holder fails to notify you of the violation by some reasonable means prior to 60 days after the cessation."),
                   P(AGPL, "received notice of violation of this License (for any work) from that copyright holder, and you cure the violation prior to 30 days after your receipt of the notice.")],
         answerable=True, variations=[],
         note="Documents agree; numeric periods from both; first-notice condition must be kept."),
    dict(id="e05", category="multi_doc", complexity="complex", docs=[EPL, MPL], scope=None,
         question="In the EPL 2.0 and the Mozilla license, who has to indemnify whom, and what is excluded or limited?",
         reference=("EPL 2.0 (Section 4): a Contributor who includes the Program in a commercial product offering (a Commercial Contributor) must defend and indemnify every other Contributor against losses from third-party claims "
                    "caused by its acts or omissions in that commercial offering; this does not apply to claims or Losses relating to any actual or alleged intellectual property infringement, and the indemnified Contributor must promptly notify the Commercial Contributor in writing and allow it to control the defense. "
                    "Mozilla Public License 2.0 (Section 3.5): a person who chooses to offer warranty, support, indemnity or liability obligations (for a fee) may do so only on its own behalf, not on behalf of any Contributor, "
                    "and agrees to indemnify every Contributor for any liability the Contributor incurs as a result of the terms offered."),
         facts=[fact("epl_cc", "EPL: Commercial Contributor indemnifies other Contributors", r"commercial contributor"),
                fact("epl_ip", "EPL excludes intellectual property infringement claims", r"intellectual property infringement|infringement"),
                fact("mpl_you", "MPL: the person offering warranty/indemnity terms indemnifies every Contributor", r"indemnify every contributor|every contributor|any contributor"),
                fact("mpl_own", "MPL: only on own behalf, not on behalf of any Contributor", r"own behalf|\byou alone\b|alone")],
         passages=[P(EPL, '("Commercial Contributor") hereby agrees to defend and indemnify every other Contributor ("Indemnified Contributor") against any losses, damages and costs (collectively "Losses") arising from claims, lawsuits and other legal actions brought by a third party against the Indemnified Contributor to the extent caused by the acts or omissions of such Commercial Contributor in connection with its distribution of the Program in a commercial product offering.'),
                   P(EPL, "The obligations in this section do not apply to any claims or Losses relating to any actual or alleged intellectual property infringement."),
                   P(MPL, "However, You may do so only on Your own behalf, and not on behalf of any Contributor."),
                   P(MPL, "You hereby agree to indemnify every Contributor for any liability incurred by such Contributor as a result of warranty, support, indemnity or liability terms You offer.")],
         answerable=True, variations=[],
         note="Abbreviated name 'EPL 2.0' plus description; exceptions in one document and a reversed indemnity direction in the other."),
    dict(id="e06", category="multi_doc", complexity="complex", docs=[F23_12, F24_05], scope=None,
         question="Did the target range for the federal funds rate change between the December 2023 FOMC minutes and the May 2024 minutes?",
         reference="No. In the December 2023 minutes (meeting of December 12-13, 2023) the Committee decided to maintain the target range at 5¼ to 5½ percent, and in the May 2024 minutes (April 30-May 1, 2024) it again maintained the target range at 5¼ to 5½ percent, so it did not change.",
         facts=[fact("rng", "target range 5 1/4 to 5 1/2 percent", r"5\s?¼\s*(to|-|–)\s*5\s?½|5\.25\s*(to|-|–)\s*5\.5|5 1/4"),
                fact("same", "unchanged between the two", r"\bno\b|unchanged|did not change|same|maintain")],
         passages=[P(F23_12, "members agreed to maintain the target range for the federal funds rate at 5¼ to 5½ percent."),
                   P(F24_05, "members agreed to maintain the target range for the federal funds rate at 5¼ to 5½ percent.")],
         answerable=True, variations=[],
         note="Documents named by date; the two documents agree; near-duplicate documents (three FOMC minutes)."),
    dict(id="e07", category="multi_doc", complexity="complex", docs=[F23_02, F23_12], scope=None,
         question="How much higher was the primary credit rate in the December 2023 FOMC minutes than in the February 2023 minutes?",
         reference=_e07(), recompute=_e07,
         facts=[fact("a", "4.75 percent in Feb 2023", r"4\.75"),
                fact("b", "5.5 percent in Dec 2023", r"5\.5\b"),
                fact("d", "difference 0.75 percentage point", r"0\.75|three[- ]quarters|¾")],
         passages=[P(F23_02, "primary credit rate to 4.75 percent, effective February"),
                   P(F23_12, "primary credit rate at the existing level of 5.5 percent, effective December 14, 2023.")],
         answerable=True, variations=[],
         note="Difference of two stated figures from two documents named by date; computed by code."),
    dict(id="e08", category="multi_doc", complexity="complex", docs=[F23_12, F24_05], scope=None,
         question="Which was higher: the unemployment rate cited in the staff review of the economic situation in the minutes of December 2023, or the one in the May 2024 minutes, and by how much?",
         reference=_e08(), recompute=_e08,
         facts=[fact("dec", "3.7 percent in November (December 2023 minutes)", r"3\.7"),
                fact("may", "3.8 percent in March (May 2024 minutes)", r"3\.8"),
                fact("which", "May 2024 is higher", r"may 2024.{0,40}higher|higher.{0,60}may 2024|may.{0,60}higher"),
                fact("diff", "by 0.1 percentage point", r"0\.1")],
         passages=[P(F23_12, "stood at 3.7 percent in November"),
                   P(F24_05, "The unemployment rate ticked down to 3.8")],
         answerable=True, variations=[],
         note="Two figures with different reference months; a 'which is higher and by how much' comparison."),
    dict(id="e09", category="multi_doc", complexity="complex", docs=[WS, JWT], scope=None,
         question="I'm building a WebSocket service that authenticates clients with JWTs. What is the maximum payload length of a control frame in RFC 6455, and what does RFC 7519 say about the current time and the exp claim when I process a token?",
         reference=("RFC 6455: all control frames MUST have a payload length of 125 bytes or less and MUST NOT be fragmented. "
                    "RFC 7519: the \"exp\" claim identifies the expiration time on or after which the JWT MUST NOT be accepted for processing; the current date/time MUST be before the expiration date/time listed in the \"exp\" claim."),
         facts=[fact("c125", "control frame payload 125 bytes or less", r"\b125\b"),
                fact("nofrag", "control frames must not be fragmented", r"not be fragmented|no(t)? fragment|unfragmented|never fragment"),
                fact("exp", "current time must be before exp; on or after exp not accepted", r"before the expiration|must not be accepted|not be accepted|before .{0,30}exp")],
         passages=[P(WS, "All control frames MUST have a payload length of 125 bytes or less and MUST NOT be fragmented."),
                   P(JWT, 'The "exp" (expiration time) claim identifies the expiration time on or after which the JWT MUST NOT be accepted for processing. The processing of the "exp" claim requires that the current date/time MUST be before the expiration date/time listed in the "exp" claim.')],
         answerable=True, variations=[],
         note="Documents identified by RFC number; one fact from each; combined practical question."),
    dict(id="e10", category="multi_doc", complexity="complex", docs=[B03, B06], scope=None,
         question="Compare personal saving in bea_personal_income_outlays_2024_03.pdf and bea_personal_income_outlays_2024_06.pdf: how many billion dollars more was it in June, and what were the saving rates?",
         reference=_e10(), recompute=_e10,
         facts=[fact("m", "March 2024 saving $671.0 billion", r"671"),
                fact("j", "June 2024 saving $703.0 billion", r"703"),
                fact("d", "June higher by $32.0 billion", r"\b32(\.0)?\b"),
                fact("r", "saving rates 3.2 and 3.4 percent", r"3\.2"),
                fact("r2", "June saving rate 3.4 percent", r"3\.4")],
         passages=[P(B03, "Personal saving was $671.0 billion in March and the personal saving rate—personal saving as a percentage of disposable personal income—was 3.2 percent (table 1)."),
                   P(B06, "Personal saving was $703.0 billion in June and the personal saving rate—personal saving as a percentage of disposable personal income—was 3.4 percent")],
         answerable=True, variations=[],
         note="Two near-identical BEA releases told apart by exact file names; computed difference; two-part answer."),
    dict(id="e11", category="multi_doc", complexity="complex", docs=[B03, B06], scope=None,
         question="And in the BEA release for June 2024, how big was the monthly increase in personal income, and how does it compare with March?",
         history=[{"question": "In the BEA Personal Income and Outlays release for March 2024, how much did personal income increase in March?",
                   "answer": "Personal income increased $122.0 billion (0.5 percent at a monthly rate) in March 2024."}],
         reference=_e11(), recompute=_e11,
         facts=[fact("j", "June 2024: $50.4 billion (0.2 percent)", r"50\.4"),
                fact("jp", "June 0.2 percent", r"0\.2"),
                fact("m", "March: $122.0 billion (0.5 percent)", r"122(\.0)?"),
                fact("d", "March larger by $71.6 billion", r"71\.6")],
         passages=[P(B03, "Personal income increased $122.0 billion (0.5 percent at a monthly rate) in March"),
                   P(B06, "Personal income increased $50.4 billion (0.2 percent at a monthly rate) in June")],
         answerable=True, variations=[],
         note="Follow-up with history that names the second document ('BEA release for June 2024'); computed difference."),
    dict(id="e12", category="multi_doc", complexity="complex", docs=[F23_02, F24_05], scope=None,
         question="When was the next FOMC meeting scheduled to be held according to the minutes of the January 31-February 1, 2023 meeting, versus the minutes of the April 30-May 1, 2024 meeting?",
         reference=("The January 31-February 1, 2023 minutes say the next meeting would be held on Tuesday-Wednesday, March 21-22, 2023; "
                    "the April 30-May 1, 2024 minutes say the next meeting would be held on Tuesday-Wednesday, June 11-12, 2024."),
         facts=[fact("a", "March 21-22, 2023", r"march 21\D{1,4}22,? 2023"),
                fact("b", "June 11-12, 2024", r"june 11\D{1,4}12,? 2024")],
         passages=[P(F23_02, "It was agreed that the next meeting of the Committee would be held on Tuesday–Wednesday, March 21–22, 2023."),
                   P(F24_05, "It was agreed that the next meeting of the Committee would be held on Tuesday–Wednesday, June 11–12, 2024.")],
         answerable=True, variations=[],
         note="Documents identified by meeting dates inside the question, not by file name; two near-identical document types."),
]
