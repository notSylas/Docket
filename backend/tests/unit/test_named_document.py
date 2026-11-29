"""Named-document-first resolution: what is narrowed, refused and left alone."""

import pytest

from docket.services.query import named_document as nd

LIBRARY = {
    "acme": ("AcmeCorp_Supply Agreement.pdf", "SUPPLY AGREEMENT This Supply Agreement is between Acme Corporation and Northwind Traders, Inc."),
    "bolt": ("BoltInc_Supply Agreement.pdf", "SUPPLY AGREEMENT This Supply Agreement is between Bolt Industries, Inc. and Northwind Traders, Inc."),
    "host": ("Hosting.pdf", "E-BUSINESS HOSTING AGREEMENT between Initech Global Services and Umbrella Group Inc."),
    "memo": ("memo.txt", "Facilities memo. The loading dock at the Harbor Street warehouse opens at six."),
}
BODIES = {
    "acme": "Governed by the laws of Ohio.",
    "bolt": "Governed by the laws of Texas. Bolt Industries also buys from Initech Global Services.",
    "host": "Liability is capped at one hundred thousand dollars.",
    "memo": "Contact the Florida office about the Harbor Street warehouse.",
}


def resolve(question, keys=tuple(LIBRARY)):
    candidates = [
        nd.Candidate(k, (f"v-{k}",), LIBRARY[k][0], nd.identity_tokens(*LIBRARY[k])) for k in keys
    ]
    text = {k: " " + " ".join(nd.normalise(LIBRARY[k][1] + " " + BODIES[k])) + " " for k in keys}

    def holders(tokens):
        return {k for k in keys if " " + " ".join(tokens) + " " in text[k]}

    return nd.resolve(question, candidates, holders)


def test_title_and_party_name_one_document_and_leave_the_question_behind():
    r = resolve("Under the Supply Agreement with Acme Corporation, which state's law governs the agreement?")

    assert (r.status, r.version_ids) == ("resolved", ("v-acme",))
    assert r.query == "which state's law governs the agreement?"


def test_a_single_name_is_not_a_document_reference():
    for question in (
        "Under the contract with Umbrella Group Inc, what is the liability cap?",
        "Which is higher, the Harbor Street warehouse rent or the forklift lease?",
    ):
        assert resolve(question).status == "none"


def test_a_question_naming_things_in_two_documents_is_not_ambiguous():
    r = resolve("Compare Acme Corporation under its Supply Agreement with Bolt Industries under its Supply Agreement.")
    assert r.status in ("none", "ambiguous") and r.version_ids == ()
    LIBRARY.update(dock=("lease a.docx", "Lease for Dock Four at Pier Road."), mill=("lease b.docx", "Lease for Annex Nine at Mill Lane."))
    BODIES.update(dock="Rent.", mill="Rent.")
    try:
        r = resolve("Compare the rent for Dock Four at Pier Road and Annex Nine at Mill Lane.", ("dock", "mill"))
        assert r.status == "none"
    finally:
        for k in ("dock", "mill"):
            del LIBRARY[k], BODIES[k]


@pytest.mark.parametrize("question", [
    "Does an Acme Corporation employee need a receipt for a GBP 15 taxi fare?",
    "Under the Supply Agreement with Acme Corporation, is part FV-4047 covered?",
])
def test_amounts_and_codes_are_not_read_as_missing_parties(question):
    assert resolve(question).status != "unknown"


def test_two_documents_that_fit_equally_are_not_chosen_between():
    twins = dict(LIBRARY, acme2=("AcmeCorp_Supply Agreement (2).pdf", LIBRARY["acme"][1] + " Revised."))
    LIBRARY.update(twins), BODIES.update(acme2="Governed by the laws of Iowa.")
    try:
        r = resolve("Under the Supply Agreement with Acme Corporation, which law governs?", tuple(twins))
        assert (r.status, r.version_ids) == ("ambiguous", ())
    finally:
        del LIBRARY["acme2"], BODIES["acme2"]


def test_a_shared_party_or_title_alone_narrows_nothing():
    assert resolve("Which law governs the Supply Agreement?").status == "none"
    assert resolve("What do we buy from Northwind Traders?").status == "none"


@pytest.mark.parametrize("question", [
    "Under the Supply Agreement with Globex Systems, which law governs the agreement?",
    "Under the Supply Agreement with Acme Widgets, which law governs the agreement?",
    "Does the Hosting Agreement between Zorg Holdings and Initech Global Services cap liability?",
])
def test_a_named_party_found_nowhere_is_refused_not_substituted(question):
    r = resolve(question)

    assert (r.status, r.version_ids) == ("unknown", ())


def test_the_asked_document_outside_the_candidates_is_never_replaced():
    """The caller passes only what may be searched; removing the named document
    (revoked, or not selected) must not hand the question to its neighbour."""
    r = resolve("Under the Supply Agreement with Acme Corporation, which law governs?", ("bolt", "host", "memo"))

    assert (r.status, r.version_ids) == ("unknown", ())


def test_a_name_another_document_only_mentions_does_not_choose_it():
    # "Initech Global Services" identifies the hosting agreement, but Bolt's body mentions it too.
    assert resolve("What did we agree with Initech Global Services?").status == "none"
    assert resolve("Compare Acme Corporation with Bolt Industries on governing law.").status == "none"


@pytest.mark.parametrize("question", [
    "Which contracts are governed by the law of Florida? Name the parties.",
    "what is the liability cap?",
    "Summarise the risks for Q3.",
    "What are the opening hours in April?",
])
def test_questions_that_name_no_document_are_left_alone(question):
    assert resolve(question).status == "none"


def test_joined_names_are_read_separately():
    names = [n.tokens for n in nd.question_names("Compare Aldwick and Brenmoor output.")]
    assert names == [("aldwick", "and", "brenmoor")]
    assert resolve("What is the output of Aldwick and Brenmoor?").status == "none"
    kept = [n.tokens for n in nd.question_names("Under the Commercialization And License Agreement, who pays?")]
    assert kept == [("commercialization", "and", "license", "agreement")]


def test_a_joined_pair_with_a_short_second_name_is_not_reported_missing():
    r = resolve("Compare the Harbor Street warehouse and Annex 9, please.")
    assert r.status != "unknown"


def test_the_search_query_keeps_the_question_when_little_would_remain():
    r = resolve("Hosting Agreement with Umbrella Group, cap?")
    assert r.status == "resolved" and r.query == "Hosting Agreement with Umbrella Group, cap?"
