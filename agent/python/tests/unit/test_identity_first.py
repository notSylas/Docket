"""Identity-first resolution: what is narrowed, refused and left alone."""

import pytest

from docket.knowledge.documents import identity_first as nd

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


def test_two_documents_named_together_are_both_resolved_and_neither_replaced():
    r = resolve("Under the Supply Agreement with Acme Corporation and the Hosting Agreement with Umbrella Group, "
                "what is agreed?")

    assert r.status == "resolved" and set(r.version_ids) == {"v-acme", "v-host"} and len(r.groups) == 2
    assert "Acme" not in r.query and "Umbrella" not in r.query


def test_two_documents_sharing_a_title_are_told_apart_by_party():
    r = resolve("Compare Acme Corporation under its Supply Agreement with Bolt Industries under its Supply Agreement.")

    assert r.status == "resolved" and set(r.version_ids) == {"v-acme", "v-bolt"}


def test_a_second_document_named_only_once_leaves_the_search_unnarrowed():
    r = resolve("Under the Supply Agreement with Acme Corporation, and for Initech Global Services, which law governs?")

    assert r.status == "none" and r.version_ids == ()


@pytest.mark.parametrize("question", [
    "What law governs the Supply Agreement of Acme Corporation?",
    "What law governs the E-Business Hosting Agreement of Initech Global Services and Umbrella Group Inc?",
])
def test_a_title_joined_to_a_party_by_of_is_read_as_two_names(question):
    r = resolve(question)

    assert r.status == "resolved" and len(r.groups) == 1


def test_two_documents_named_with_of_are_not_reported_missing():
    r = resolve("What law governs the Supply Agreement of Acme Corporation, and what law governs the Hosting "
                "Agreement of Umbrella Group Inc?")

    assert r.status == "resolved" and set(r.version_ids) == {"v-acme", "v-host"}


@pytest.mark.parametrize("question", [
    "Under the Supply Agreement of Globex Systems, which law governs?",
    "Under the Supply Agreement with the University of Acme Widgets, which law governs?",
])
def test_splitting_at_of_never_hides_an_absent_party(question):
    assert resolve(question).version_ids == ()


def test_one_of_two_named_documents_missing_is_refused():
    r = resolve("Compare the Supply Agreement with Acme Corporation and the Hosting Agreement with Globex Systems.")

    assert (r.status, r.version_ids) == ("unknown", ())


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


@pytest.mark.parametrize("question", [
    "Which contracts with Acme Corporation include a Supply Agreement?",
    "How many agreements in my library are with Northwind Traders under a Supply Agreement?",
    "Does every Supply Agreement with Acme Corporation name Ohio?",
])
def test_a_library_question_is_never_narrowed_to_one_document(question):
    assert resolve(question).status == "none"


@pytest.mark.parametrize("question,expected", [
    ("Which contracts are governed by the law of Florida? Name the parties.", True),
    ("Who is the counterparty to Acme Corporation?", True),
    ("Who are the parties to the lease?", True),
    ("Does the agreement give a party a right to audit the other party's records?", False),
    ("How often may a party audit the books?", False),
    ("What is the liability cap?", False),
])
def test_asking_who_the_parties_are_is_told_from_mentioning_a_party(question, expected):
    assert nd.asks_parties(question) is expected


@pytest.mark.parametrize("passage,expected", [
    ("This Agreement is between Acme Corporation and Northwind Traders, Inc.", True),
    ("by and among, on the one hand, Initech, LLC, a limited liability company, and Umbrella", True),
    ("The notice period is between thirty and sixty days.", False),
    ("Acme Corporation supplies widgets.", False),
])
def test_the_passage_naming_parties_is_recognised(passage, expected):
    assert nd.names_parties(passage) is expected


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


# -- refusals need an absent name where the question names the document or a party --------------------------


@pytest.mark.parametrize("question,expected", [
    ("Under the Supply Agreement with Acme Corporation, is a Force Majeure Event defined?", "v-acme"),
    ("Does the E-Business Hosting Agreement between Initech Global Services and Umbrella Group require "
     "compliance with the General Data Protection Regulation?", "v-host"),
    ("Under the Supply Agreement with Acme Corporation, does GDPR apply to Annual Maintenance Services?", "v-acme"),
    ("In the Supply Agreement with Acme Corporation for Annual Maintenance Services, which law governs?", "v-acme"),
])
def test_a_capitalised_phrase_elsewhere_in_the_question_is_not_a_missing_document(question, expected):
    r = resolve(question)

    assert (r.status, r.version_ids) == ("resolved", (expected,))


@pytest.mark.parametrize("question", [
    "What does the memo say about Paid Time Off and the Remote Working Policy?",
    "Does the Harbor Street warehouse follow Occupational Safety Standards?",
    "How does Annual Leave Entitlement affect Sick Pay Rules?",
])
def test_unrelated_capitalised_phrases_never_cause_a_refusal(question):
    assert resolve(question).status in ("none", "resolved")


@pytest.mark.parametrize("question", [
    "Under the Franchise Disclosure Statement with Acme Corporation, which law governs?",
    "Under the Supply Agreement with Acme Corporation and Globex Systems, which law governs?",
    "What did the agreement between Zorg Holdings and Quux Systems say?",
    "Under the Supply Agreement with the Globex Systems group, which law governs?",
])
def test_an_absent_title_or_party_in_a_reference_is_still_refused(question):
    r = resolve(question)

    assert (r.status, r.version_ids) == ("unknown", ())


def test_shared_words_that_are_not_a_reference_are_not_called_ambiguous():
    twins = dict(LIBRARY, acme2=("AcmeCorp_Supply Agreement (2).pdf", LIBRARY["acme"][1] + " Revised."))
    LIBRARY.update(twins), BODIES.update(acme2="Governed by the laws of Iowa.")
    try:
        r = resolve("Which Supply Agreement terms mention Acme Corporation?", tuple(twins))
        assert (r.status, r.version_ids) == ("none", ())
    finally:
        del LIBRARY["acme2"], BODIES["acme2"]


# -- party citations ----------------------------------------------------------------------------------------

PARTIES = ("This Agreement is made between Acme Corporation, a Delaware corporation, and Axiometric, LLC, a "
           "limited liability company, and Timothy Cabrera (the 'Consultant'), an individual residing in Ohio.")
LAW = "Governing law. This Agreement is governed by the laws of the State of Delaware."


def cite(answer, cited=(LAW,), passages=(("[a.pdf #p1]", PARTIES),)):
    return nd.cite_party_names(answer, list(cited), list(passages))


@pytest.mark.parametrize("answer", [
    "The parties are Acme Corporation and Axiometric. [a.pdf #law]",
    "The agreement is between Timothy Cabrera and another. [a.pdf #law]",
    "Axiometric, LLC is a party. [a.pdf #law]",
])
def test_a_party_the_cited_text_does_not_show_gets_the_passage_that_names_it(answer):
    out, added = cite(answer)

    assert added == ["[a.pdf #p1]"] and out == answer + " [a.pdf #p1]"


@pytest.mark.parametrize("answer", [
    "It is governed by the law of Delaware. [a.pdf #law]",               # a description, not a party
    "The State of Delaware law applies in Ohio. [a.pdf #law]",
    "The parties are Globex Systems and GopageCorp. [a.pdf #law]",       # no passage introduces them
    "The Supply Agreement says so. [a.pdf #law]",
])
def test_nothing_is_added_for_words_no_passage_introduces_as_a_party(answer):
    assert cite(answer) == (answer, [])


def test_nothing_is_added_when_the_cited_text_already_names_the_party():
    answer = "Acme Corporation signed. [a.pdf #law]"

    assert cite(answer, cited=(LAW, PARTIES)) == (answer, [])


def test_the_citation_goes_on_the_line_that_states_the_name_and_only_once():
    answer = "Parties:\n- Acme Corporation [a.pdf #law]\n- Axiometric [a.pdf #law]\nThe law is Delaware's."

    out, added = cite(answer)

    assert added == ["[a.pdf #p1]"]
    assert out.split("\n")[1] == "- Acme Corporation [a.pdf #law] [a.pdf #p1]"
    assert out.split("\n")[2:] == answer.split("\n")[2:]


def test_names_inside_citation_tags_and_file_names_are_not_claims():
    answer = "See Acme_Corporation.pdf for terms. [Acme Corporation.pdf #law]"

    assert cite(answer) == (answer, [])
