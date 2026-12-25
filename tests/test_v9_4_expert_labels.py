"""Contract and merger labels from the CUAD and MAUD expert answers: small rows per rule, then the real stage."""
from __future__ import annotations

import json
from collections import Counter
from typing import Any

import pytest

from mailroom_eda.config import ROOT
from mailroom_eda.v9_4 import expert_labels as X
from mailroom_eda.v9_4 import signed, sources, tables
from mailroom_eda.v9_4.core import ABSENT, PENDING, POPULATED, Edits, presence

STAGE = ROOT / "data" / "v9_4" / "stage" / "ground_truth_hardened.jsonl"
MAUD_FILES = ("maud_train.csv", "maud_dev.csv", "maud_test.csv")


# ---------------------------------------------------------------------------
# Small rows
# ---------------------------------------------------------------------------

def make_row(text: str, *, doc: str = "DOC-1", cls: str = "contract", corpus: str = "theatticusproject/cuad",
             marks: dict[str, list[str]] | None = None, subclass: str = "", contract: str = "") -> dict[str, Any]:
    clauses = {c: [{"start": text.index(t), "text": t} for t in ts] for c, ts in (marks or {}).items()}
    return {"document_id": doc, "filename": f"{doc}.pdf", "split": "train", "expected": cls, "source_corpus": corpus,
            "expected_subclass": subclass, "doc_text": text, "metadata": {"contract": contract},
            "gt_fields": {"cuad_clause_labels": json.dumps(clauses), "gt_presence": "{}"}}


def cuad(text: str, marks: dict[str, list[str]], answers: dict[str, str], doc: str = "DOC-1",
         ) -> tuple[dict[str, str], Edits]:
    """Label one CUAD contract; ``answers`` are keyed by CUAD category."""
    row = make_row(text, doc=doc, marks=marks)
    columns = [column for _, column, _ in X._CUAD_FIELDS.values()]
    master = {"Filename": f"{doc}.PDF'"} | dict.fromkeys(columns, "") | {f"{c}-Answer": a for c, a in answers.items()}
    edits = Edits([row])
    X.label_contracts(edits, [master])
    return row["gt_fields"], edits


def test_folded_text_leads_back_to_the_document():
    raw = "This  Agreement\n\nis\tgoverned"
    folded = X.Folded(raw)
    a = folded.text.index("Agreement is")
    start, end = folded.span(a, a + len("Agreement is"))
    assert raw[start:end] == "Agreement\n\nis"


@pytest.mark.parametrize(("text", "iso"), [
    ("18t h day of March, 2019", "2019-03-18"),
    ("this 1s t day of June 2006", "2006-06-01"),
    ("on January23, 2022", "2022-01-23"),
    ("the twenty-first day of May, 1998", "1998-05-21"),
    ("4/8/2020", "2020-04-08"),
    ("13/07/05", "2005-07-13"),
])
def test_printed_dates(text, iso):
    assert [d for d, _ in X.printed_dates(text)] == [iso]


def test_a_month_without_a_day_is_not_a_date():
    assert not list(X.printed_dates("dated as of April 2013, on the ___ day of May, 2014"))
    assert X.iso_answer("04/[]/2013") == ""


def test_a_day_the_calendar_does_not_have_is_not_a_date():
    assert not list(X.printed_dates("February 30, 2020, 31/11/2019 and 10-12-3456"))


def test_a_cut_title_is_completed_and_its_tail_dropped():
    text = 'SUPPLY AGREEMENT (this "Agreement") is made'
    gt, edits = cuad(text, {"Document Name": ["SUPPLY AGREEMEN"]}, {"Document Name": "SUPPLY AGREEMEN"})
    assert gt["document_name"] == "SUPPLY AGREEMENT"
    assert edits.provenance["DOC-1", "document_name"] == "expert:cuad_expert_answer"
    gt, _ = cuad(text, {"Document Name": ['SUPPLY AGREEMENT (t']}, {"Document Name": "SUPPLY AGREEMENT (t"})
    assert gt["document_name"] == "SUPPLY AGREEMENT"


def test_a_zero_width_character_is_not_part_of_the_value():
    clause = "This Agreement renews under sub\u200b sections 1 and 2."
    gt, edits = cuad(clause, {"Renewal Term": [clause]}, {"Renewal Term": "1 year"})
    assert gt["renewal_terms"] == "This Agreement renews under sub sections 1 and 2."
    assert edits.evidence["DOC-1", "renewal_terms"][0]["text"] == clause


def test_titles_on_adjacent_lines_are_one_and_titles_apart_are_two():
    marks = {"Document Name": ["AMENDMENT NO. 1", "SUPPLY AGREEMENT"]}
    answer = {"Document Name": "AMENDMENT NO. 1\n\nSUPPLY AGREEMENT"}
    assert cuad("AMENDMENT NO. 1\n\nSUPPLY AGREEMENT\nbetween", marks, answer)[0]["document_name"] == (
        "AMENDMENT NO. 1 SUPPLY AGREEMENT")
    apart = "SUPPLY AGREEMENT of A and B, AMENDMENT NO. 1"
    assert cuad(apart, marks, answer)[0]["document_name"] == "AMENDMENT NO. 1"


LAW = "This Agreement is governed by the laws of the State of Texas."


def test_governing_law_is_the_sentence_alone():
    text = f"12. Governing Law. {LAW} Venue lies in the courts of Travis County, Texas."
    mark = text[text.index("Governing"):]
    gt, edits = cuad(text, {"Governing Law": [mark]}, {"Governing Law": "Texas"})
    assert gt["governing_law"] == LAW
    assert [e["text"] for e in edits.evidence["DOC-1", "governing_law"]] == [LAW]


@pytest.mark.parametrize("law", [
    "Except as the Lanham Act; 15 U.S.C. 1050 provides, this Agreement is governed by the laws of Texas.",
    "This Agreement is governed by the laws of Texas, not by the 1980 U.N. Convention on the Sale of Goods.",
    "This Agreement is governed by the laws of the State of Texas; U.S.A.; no other law applies.",
    "This Agreement is governed by the laws of Texas, U.S.A. (without regard to conflicts of law).",
])
def test_an_abbreviation_does_not_end_the_governing_law_sentence(law):
    mark = f"{law} Venue lies in Austin."
    assert cuad(mark, {"Governing Law": [mark]}, {"Governing Law": "Texas"})[0]["governing_law"] == law


def test_a_new_sentence_after_usa_is_cut():
    law = "This Agreement is governed by the laws of Texas, U.S.A."
    mark = f"{law} Venue lies in Austin."
    assert cuad(mark, {"Governing Law": [mark]}, {"Governing Law": "Texas"})[0]["governing_law"] == law


def test_governing_law_goes_on_after_a_page_break():
    head, tail = "This Agreement shall be governed by the", "laws of the State of Ohio."
    gt, edits = cuad(f"{head}\n\n12\n\n{tail}", {"Governing Law": [head, tail]}, {"Governing Law": "Ohio"})
    assert gt["governing_law"] == f"{head} {tail}"
    assert len(edits.evidence["DOC-1", "governing_law"]) == 2


def test_a_page_footer_is_not_part_of_the_sentence():
    mark = "This Agreement is governed by the laws of Ohio, and under\n\nPage 55 of 80\n\n\nOhio law this holds."
    gt, edits = cuad(mark, {"Governing Law": [mark]}, {"Governing Law": "Ohio"})
    assert gt["governing_law"] == "This Agreement is governed by the laws of Ohio, and under Ohio law this holds."
    assert [e["text"][-5:] for e in edits.evidence["DOC-1", "governing_law"]] == ["under", "olds."]


@pytest.mark.parametrize("number", ["74 ", "-74- ", ""])
def test_a_page_break_splits_the_governing_law_sentence(number):
    raw = LAW.replace("laws of", f"{number}________________ laws of")
    found = X.governing_law_sentence(f"The end. {raw} End.", one_place=False)
    assert found.value == LAW
    assert len(found.spans) == 2


@pytest.mark.parametrize(("mark", "answer"), [
    (LAW, "Delaware"),  # the expert names another place
    (LAW, ""),  # no expert answer
    ("Disputes are settled by arbitration in Austin, Texas.", "Texas"),  # a forum, not a law
    ("This Agreement is governed by the laws of [***], not Texas.", "Texas"),  # redacted
])
def test_governing_law_stays_pending(mark, answer):
    gt, edits = cuad(f"x {mark} y", {"Governing Law": [mark]}, {"Governing Law": answer})
    assert gt["governing_law"] == ""
    assert presence(edits.rows[0])["governing_law"] == PENDING


def test_a_place_can_be_named_by_its_adjective():
    law = "This Agreement is governed by English law."
    assert cuad(law, {"Governing Law": [law]}, {"Governing Law": "England"})[0]["governing_law"] == law


def test_agreement_date_needs_the_expert_and_the_text_to_agree():
    text, marks = "dated as of May 8, 2014 between", {"Agreement Date": ["May 8, 2014"]}
    gt, edits = cuad(text, marks, {"Agreement Date": "5/8/14"})
    assert gt["agreement_date"] == "2014-05-08"
    assert edits.evidence["DOC-1", "agreement_date"][0]["text"] == "May 8, 2014"
    assert cuad(text, marks, {"Agreement Date": "5/18/14"})[0]["agreement_date"] == ""


def test_two_different_signature_dates_do_not_date_the_agreement():
    text = "/s/ Ann Lee Date: {} /s/ Bo Ray Date: 3/7/18"
    answers = {"Agreement Date": "3/14/18"}
    marks = {"Agreement Date": ["3/14/18"]}
    assert cuad(text.format("3/14/18"), marks, answers)[0]["agreement_date"] == ""
    assert cuad(text.format("3/14/18").replace("3/7/18", "3/14/18"), marks, answers)[0]["agreement_date"] == "2018-03-14"
    introduced = "Agreement dated as of 3/14/18, by its Date: 3/7/18 /s/"
    assert cuad(f"/s/ {introduced}", marks, answers)[0]["agreement_date"] == "2018-03-14"
    after = "Accepted on 3/14/18 and 3/7/18 by S/ Ann Lee"
    assert cuad(after, marks, answers)[0]["agreement_date"] == ""


def test_the_filing_date_in_the_page_footer_is_no_signature_date():
    text = "/s/ Ann Lee Date: 3/14/18 Source: ACME INC, 8-K, 3/16/2018"
    gt, _ = cuad(text, {"Agreement Date": ["3/14/18"]}, {"Agreement Date": "3/14/18"})
    assert gt["agreement_date"] == "2018-03-14"


def test_renewal_terms_is_the_clause_not_the_paraphrase():
    clause = "This Agreement renews for successive one year\nterms"
    gt, _ = cuad(f"{clause}. Next", {"Renewal Term": [clause]}, {"Renewal Term": "successive 1 year"})
    assert gt["renewal_terms"] == "This Agreement renews for successive one year terms."
    redacted = "This Agreement renews for [***] years."
    assert cuad(redacted, {"Renewal Term": [redacted]}, {"Renewal Term": "[] years"})[0]["renewal_terms"] == ""


def test_an_empty_cuad_category_is_pending_never_absent():
    _, edits = cuad("Nothing marked here", {}, {})
    assert {f: presence(edits.rows[0])[f] for f in X.CONTRACT_FIELDS} == dict.fromkeys(X.CONTRACT_FIELDS, PENDING)


def why(edits: Edits, field: str) -> str:
    """The reason on the change log's last entry for the field."""
    return [c.reason for c in edits.changes if c.field == field][-1]


def test_a_refused_mark_is_not_published():
    doc, field = "DOC-e26b1d09695fbc94", "document_name"
    assert (doc, field) in X.REFUSED
    marks, answers = {"Document Name": ["EXHIBIT 'B'"]}, {"Document Name": "EXHIBIT 'B'"}
    gt, edits = cuad("EXHIBIT 'B' text", marks, answers, doc=doc)
    assert (gt[field], why(edits, field)) == ("", "the expert mark was refused: an exhibit letter, not a title")
    assert cuad("EXHIBIT 'B' text", marks, answers)[0][field] == "EXHIBIT 'B'"


def test_a_corrected_mark_reads_the_passage_that_answers():
    text = "Commencing: November 15, 2012. This Agreement is entered\ninto as of November 15, 2012 between"
    marks, answers = {"Agreement Date": ["November 15, 2012"]}, {"Agreement Date": "11/15/12"}
    gt, edits = cuad(text, marks, answers, doc="DOC-34904aee099a62c7")
    assert gt["agreement_date"] == "2012-11-15"
    assert edits.evidence["DOC-34904aee099a62c7", "agreement_date"][0]["start"] == text.rindex("November")
    assert cuad("The passage is gone.", {}, answers, doc="DOC-34904aee099a62c7")[0]["agreement_date"] == ""


def test_no_cell_is_both_refused_and_corrected():
    assert not X.REFUSED.keys() & X.REMARKED.keys()


@pytest.mark.parametrize(("text", "answer", "reason"), [
    ("Nothing", "", "no answer that the document supports"),
    ("dated as of [***] 2014", "", "no answer that the document supports"),
    ("dated May 8, 2014", "5/18/14", "the marked text does not print the date the expert answered"),
    ("/s/ Ann Lee May 8, 2014 /s/ Bo Ray May 9, 2014", "5/8/14", "signed on different dates, and no date of its own"),
])
def test_a_pending_date_says_why(text, answer, reason):
    _, edits = cuad(text, {"Agreement Date": [text] if answer else []}, {"Agreement Date": answer})
    assert why(edits, "agreement_date") == reason


def test_a_redacted_answer_says_so():
    law = "This Agreement is governed by the laws of [***], not Texas."
    _, edits = cuad(law, {"Governing Law": [law]}, {"Governing Law": "Texas"})
    assert why(edits, "governing_law") == "the answer holds a blank or a redaction"


@pytest.mark.parametrize("provenance", ["signed:AB", "preview:label_proposal", "kept:AB"])
def test_a_decided_cell_is_not_touched(provenance):
    """Neither a value nor the pending code replaces what a person decided."""
    for cls, corpus, text in (("contract", "cuad", LAW), ("contract", "sec_edgar", LAW),
                              ("merger_agreement", "maud", MERGER)):
        marks = {"Governing Law": [LAW]} if cls == "contract" else {}
        row = make_row(text, cls=cls, corpus=corpus, contract="contract_1", marks=marks)
        edits = Edits([row])
        fields = X.CONTRACT_FIELDS if cls == "contract" else X.MERGER_FIELDS
        edits.provenance |= {("DOC-1", f): provenance for f in fields}
        columns = dict.fromkeys((column for _, column, _ in X._CUAD_FIELDS.values()), "Texas")
        X.label_contracts(edits, [{"Filename": "DOC-1.pdf"} | columns])
        X.label_ex10(edits)
        X.label_mergers(edits, [maud()], [])
        assert not edits.changes


def test_a_contract_missing_from_the_master_file_raises():
    with pytest.raises(ValueError, match="not in the CUAD master clauses"):
        X.label_contracts(Edits([make_row("text")]), [])


def test_ex10_governing_law():
    def label(text: str) -> str:
        row = make_row(text, corpus="sec_edgar")
        edits = Edits([row])
        X.label_ex10(edits)
        assert presence(row)["document_name"] == PENDING
        assert why(edits, "document_name") == "not attempted: EX-10 exhibits have no expert answers"
        return row["gt_fields"]["governing_law"]

    assert label(f"The end. 9. Governing Law. {LAW} The parties submit to the courts of Texas.") == LAW
    assert label(f"Terms. {LAW} Exhibit A. {LAW.replace('Texas', 'Ohio')} End.") == ""
    assert label("Terms. The Bond Agreement is governed by the laws of Texas. End.") == ""


# --- mergers ---

MERGER = (
    "AGREEMENT AND PLAN OF MERGER dated as of May 3, 2021 by and among Big Corp., Tiny Merger Sub, Inc. and Small "
    "Inc. TABLE OF CONTENTS 6.3 No Solicitation by the Company 40 " + "9.9 Some Other Heading 77 " * 60 +
    "AGREEMENT AND PLAN OF MERGER, dated as of May 3, "
    "2021, by and among Big Corp., a Delaware corporation (“Parent”), Tiny Merger Sub, Inc., a Delaware corporation "
    "and a wholly owned subsidiary of Parent (“Merger Sub”), and Small Inc., a Nevada corporation (the “Company”). "
    "WHEREAS, the parties agree. Each share shall be converted into the right to receive $10.00 in cash. "
    "6.3 No Solicitation by the Company. The Company shall not solicit any proposal from any other person at all. "
    "This Agreement may be terminated if the Merger has not been consummated on or before December 1, 2021 (the "
    "“Outside Date”); provided that it may be extended to March 1, 2022, and if so extended that date is the “Outside "
    "Date”. In that case Parent shall pay the Company a fee of $5,000,000 (the “Parent Termination Fee”). "
    "This Agreement shall be governed by the laws of the State of Delaware. The end."
)


def maud(answer: str = "All Cash", *, text: str = "converted into the right to receive $10.00 in cash",
         **changes: str) -> dict[str, str]:
    return {"data_type": "main", "contract_name": "contract_1", "text": text, "answer": answer, "label": "0",
            "question": "Type of Consideration-Answer", "subquestion": "<NONE>", "text_type": "Type of Consideration",
            "category": "General Information", "id": "1"} | changes


def merger(text: str = MERGER, subclass: str = "all_cash", answer: str = "All Cash",
           proposals: tuple[dict[str, str], ...] = (), decide: tuple[str, str] | None = None) -> tuple[dict[str, str], Edits]:
    row = make_row(text, cls="merger_agreement", corpus="maud", subclass=subclass, contract="contract_1")
    edits = Edits([row])
    if decide:
        edits.set_top(row, "expected_subclass", decide[0], rule="label_proposal", reason="r", basis=decide[1],
                      signer="AB" if decide[1] == "signed" else "")
    sheet = [{"document_id": "DOC-1", "field": "expected_subclass", "decision": "", "decided_by": "",
              "evidence": "right to receive $10.00\nin cash"} | p for p in proposals]
    X.label_mergers(edits, [maud(answer)], sheet)
    return row["gt_fields"], edits


def test_merger_fields_as_printed():
    gt, edits = merger()
    assert {f: gt[f] for f in X.MERGER_FIELDS} == {
        "document_name": "AGREEMENT AND PLAN OF MERGER", "agreement_date": "2021-05-03",
        "governing_law": "This Agreement shall be governed by the laws of the State of Delaware.",
        "acquirer": "Big Corp.", "target": "Small Inc.", "merger_sub": '["Tiny Merger Sub, Inc."]',
        "outside_date": "2021-12-01", "parent_termination_fee": "5000000.00", "merger_consideration": "all_cash"}
    assert edits.provenance["DOC-1", "acquirer"].startswith("rule:")
    assert edits.provenance["DOC-1", "merger_consideration"].startswith("expert:")
    assert all(edits.evidence["DOC-1", f] for f in X.MERGER_FIELDS)


@pytest.mark.parametrize(("old", "new", "field"), [
    ("on or before December 1, 2021 (the", "within nine months after the date hereof (the", "outside_date"),
    ("on or before December 1, 2021 (the", "on or before December 1, 2020 (the", "outside_date"),
    ("on or before December 1, 2021 (the", "by a date extended to March 1, 2022 (and if so extended, the", "outside_date"),
    ("a fee of $5,000,000", "the lesser of $5,000,000 and $6,000,000", "parent_termination_fee"),
    ("a fee of $5,000,000", "a fee of $5,000,000 or $6,000,000", "parent_termination_fee"),
    ("(“Parent”)", "(“Big”)", "acquirer"),
    ("AGREEMENT AND PLAN OF MERGER dated as of May 3", "AGREEMENT AND PLAN OF MERGER dated as of May 4", "agreement_date"),
    (", and Small Inc.,", ", and,", "target"),
])
def test_merger_fields_that_stay_pending(old, new, field):
    assert old in MERGER
    gt, edits = merger(MERGER.replace(old, new))
    assert gt[field] == ""
    assert presence(edits.rows[0])[field] == PENDING


AMENDMENT = (
    " AMENDMENT NO. 1 TO AGREEMENT AND PLAN OF MERGER This Amendment No. 1, dated as of June 1, 2021 (this "
    "“Amendment”), is made by the parties. {} Except as amended, the Agreement stays in force.")


@pytest.mark.parametrize(("change", "field"), [
    ("Section 7 is amended by replacing the reference to “December 1, 2021” with “January 31, 2022”.", "outside_date"),
    ("The Outside Date is amended to be January 31, 2022.", "outside_date"),
    ("Section 7 is restated: “on or before January 31, 2022 (the “Outside Date”)”.", "outside_date"),
    ("Section 7 is restated: “the date the parties agree on (the “Outside Date”)”.", "outside_date"),
    ("Section 8 shall be amended to replace “$5,000,000” with “$7,000,000”.", "parent_termination_fee"),
])
def test_a_term_that_a_later_amendment_replaces_is_pending(change, field):
    gt, edits = merger(MERGER + AMENDMENT.format(change))
    other = {"outside_date": "parent_termination_fee", "parent_termination_fee": "outside_date"}[field]
    assert (gt[field], why(edits, field)) == ("", X.AMENDED)
    assert gt[other]


@pytest.mark.parametrize("text", [
    MERGER + AMENDMENT.format("Section 2 is amended by replacing “$10.00” with “$12.00”."),
    MERGER + AMENDMENT.format("Section 7 is restated: “on or before December 1, 2021 (the “Outside Date”)”."),
    MERGER + AMENDMENT.format("The Outside Date is amended to be May 1, 2022.").replace("PLAN OF MERGER", "RIGHTS"),
])
def test_an_amendment_of_something_else_changes_nothing(text):
    gt, _ = merger(text)
    assert (gt["outside_date"], gt["parent_termination_fee"]) == ("2021-12-01", "5000000.00")


@pytest.mark.parametrize(("second", "pending"), [
    ("Parent shall pay $9,000,000 (the “Regulatory Termination Fee”).", True),
    ("“Parent China Regulatory Termination Fee” means $9,000,000.", True),
    ("Parent shall pay $3,000,000 (the “Parent No Vote Payment”).", True),
    ("After November 1, 2021, the Parent Termination Fee will be deemed to be an amount equal to $6,000,000.", True),
    ("Big shall pay $9,000,000 (the “Big Termination Fee”).", True),
    ("The Company shall pay $9,000,000 (the “Company Termination Fee”).", False),
    ("The Company shall pay $9,000,000 (the “Company Regulatory Termination Fee”).", False),
    ("The Company owes a former buyer $9,000,000 (the “Oldco Termination Fee”).", False),
    ("Parent shall pay the costs (the “Parent Expense Payment”).", False),
])
def test_a_second_amount_the_acquirer_can_owe_leaves_the_fee_pending(second, pending):
    named = MERGER.replace("(“Parent”)", "(“Big”)") if "Big" in second else MERGER
    gt, edits = merger(f"{named} {second}")
    assert gt["parent_termination_fee"] == ("" if pending else "5000000.00")
    assert (why(edits, "parent_termination_fee") == X.SECOND_FEE) is pending


def test_an_unreadable_merger_sub_voids_the_whole_list():
    second = "(“Merger Sub”), {} a Delaware corporation (“Merger Sub II”), and Small Inc., a"
    two = MERGER.replace("(“Merger Sub”), and Small Inc., a", second)
    assert json.loads(merger(two.format("Tiny Two LLC,"))[0]["merger_sub"]) == ["Tiny Merger Sub, Inc.", "Tiny Two LLC"]
    assert merger(two.format("wholly owned by Parent,"))[0]["merger_sub"] == ""


DISPUTED = "an undecided proposal disputes the subclass"
DIFFERS = "the expert answer differs from the subclass"


@pytest.mark.parametrize(("subclass", "answer", "proposals", "published", "reason"), [
    ("all_cash", "All Cash", (), "all_cash", ""),
    ("other", "All Cash", (), "", DIFFERS),
    ("all_stock", "All Cash", (), "", DIFFERS),
    ("all_cash", "All Cash", ({"gold_now": "all_stock"},), "", DISPUTED),
    ("all_cash", "All Cash", ({"gold_now": "all_stock", "decision": "reject", "decided_by": "AB"},), "all_cash", ""),
    ("other", "All Cash", ({"gold_now": "all_stock", "decision": "reject", "decided_by": "AB"},), "", DIFFERS),
    ("all_cash", "All Cash", ({"gold_now": "x", "field": "document_name"},), "all_cash", ""),
])
def test_consideration_needs_the_expert_the_subclass_and_no_open_proposal(
        subclass, answer, proposals, published, reason):
    gt, edits = merger(subclass=subclass, answer=answer, proposals=proposals)
    assert gt["merger_consideration"] == published
    assert published or why(edits, "merger_consideration") == reason


@pytest.mark.parametrize(("basis", "provenance"), [("signed", "signed:AB"), ("preview", "preview:subclass_decision")])
def test_consideration_follows_a_decided_subclass(basis, provenance):
    proposal = {"gold_now": "all_cash"} | ({"decision": "accept", "decided_by": "AB"} if basis == "signed" else {})
    gt, edits = merger(subclass="all_stock", answer="All Stock", proposals=(proposal,), decide=("all_cash", basis))
    assert gt["merger_consideration"] == "all_cash"
    assert edits.provenance["DOC-1", "merger_consideration"] == provenance
    assert edits.evidence["DOC-1", "merger_consideration"][0]["text"] == "right to receive $10.00 in cash"
    gt, _ = merger(subclass="all_stock", proposals=(proposal | {"evidence": "not printed anywhere"},),
                   decide=("all_cash", basis))
    assert gt["merger_consideration"] == ""


@pytest.mark.parametrize("basis", ["signed", "preview"])
def test_a_proposal_can_set_the_consideration_to_other(basis):
    """MAUD has no such answer, so only a proposal on the field itself can say it."""
    row = make_row(MERGER, cls="merger_agreement", subclass="other", contract="contract_1")
    edits = Edits([row])
    edits.set(row, "merger_consideration", "other", rule="label_proposal", reason="r", basis=basis,
              signer="AB" if basis == "signed" else "")
    X.label_mergers(edits, [maud()], [])
    assert row["gt_fields"]["merger_consideration"] == "other"
    assert edits.provenance["DOC-1", "merger_consideration"].startswith(basis)


def test_the_clause_map_follows_the_main_record_of_the_same_question():
    def entry(answer: str) -> dict[str, Any]:
        return {"answer": answer, "category": "c", "label_idx": "1", "excerpt_chars": 5, "valid_classes": ["No", "Yes"]}

    row = make_row(MERGER, cls="merger_agreement", contract="contract_1")
    row["gt_fields"]["maud_clause_labels"] = json.dumps(
        {"Offer": entry("Yes"), "Accuracy": entry("Grouped wording"), "Fine": entry("Yes")})
    edits = Edits([row])
    done = X.label_mergers(edits, [
        maud("50%", question="q1", text_type="Offer"), maud("No", question="q2", text_type="Offer", text="main text"),
        maud("Yes", question="q2", text_type="Offer", data_type="abridged"),
        maud("Any", question="q3", text_type="Accuracy"), maud("Yes", question="q4", text_type="Fine"),
        maud("No", question="q4", text_type="Fine", data_type="abridged")], [])
    clauses = json.loads(row["gt_fields"]["maud_clause_labels"])
    assert done["maud_clause_labels"] == 1
    assert clauses["Offer"] == entry("No") | {"label_idx": "0", "excerpt_chars": len("main text")}
    assert (clauses["Accuracy"], clauses["Fine"]) == (entry("Grouped wording"), entry("Yes"))
    assert edits.provenance["DOC-1", "maud_clause_labels"] == "expert:maud_main_record"


def test_maud_answers_carry_the_excerpt_offsets():
    row = make_row(MERGER, cls="merger_agreement", contract="contract_1")
    excerpt = ("6.3 No Solicitation by the Company. <omitted> governed by the laws\n of the  State of Delaware. (Page 9)")
    lost = "a sentence that the document has lost, long enough to count"
    out = X.maud_answer_rows([row], [
        maud(text=excerpt, question="q1", subquestion="s"), maud(text=lost, question="q2"),
        maud(text="x", question="q1", subquestion="s", data_type="abridged", answer="cash"), maud(contract_name="contract_2")])
    assert set(out[0]) == set(tables.MAUD_ANSWERS_SCHEMA.names)
    assert [(r["maud_question"], r["subquestion"], r["excerpt_found"]) for r in out] == [("q1", "s", True), ("q2", "", False)]
    first = out[0]
    pieces = [MERGER[x["start"]:x["end"]] for x in first["excerpt_spans"]]
    assert pieces == ["6.3 No Solicitation by the Company", "governed by the laws of the State of Delaware"]
    assert first["excerpt_start"] == MERGER.rindex("6.3 No Solicitation"), "the heading in the table of contents"
    assert MERGER[first["excerpt_start"]:first["excerpt_end"]].endswith("State of Delaware")
    assert (out[1]["excerpt_start"], out[1]["excerpt_end"], out[1]["answer"]) == (-1, -1, "All Cash")


def test_a_heading_found_only_in_the_table_of_contents_is_not_found():
    row = make_row(MERGER, cls="merger_agreement", contract="contract_1")
    excerpt = "9.9 Some Other Heading 77 <omitted> governed by the laws of the State of Delaware"
    [answer] = X.maud_answer_rows([row], [maud(text=excerpt)])
    assert not answer["excerpt_found"]
    assert answer["excerpt_start"] == MERGER.index("governed by the laws")


def test_pieces_that_maud_repeats_give_one_span():
    row = make_row(MERGER, cls="merger_agreement", contract="contract_1")
    whole = "governed by the laws of the State of Delaware"
    [answer] = X.maud_answer_rows([row], [maud(text=f"{whole} <omitted> by the laws of the State of <omitted> {whole}")])
    start = MERGER.index(whole)
    assert answer["excerpt_found"]
    assert answer["excerpt_spans"] == [{"start": start, "end": start + len(whole)}]


def test_two_maud_answers_to_one_question_raise():
    row = make_row(MERGER, cls="merger_agreement", contract="contract_1")
    with pytest.raises(ValueError, match="two MAUD answers"):
        X.maud_answer_rows([row], [maud("All Cash"), maud("All Stock")])


def test_cuad_clause_rows():
    row = make_row("SUPPLY AGREEMENT of A and B", marks={"Parties": ["A", "B"], "Document Name": ["SUPPLY AGREEMEN"]})
    out = X.cuad_clause_rows([row, make_row("x", doc="DOC-2", corpus="sec_edgar")])
    assert [(r["category"], r["start"], r["end"], r["text"], r["cut_word"]) for r in out] == [
        ("Document Name", 0, 15, "SUPPLY AGREEMEN", True), ("Parties", 7, 8, "A", True), ("Parties", 26, 27, "B", False)]
    row["doc_text"] = " " + row["doc_text"]
    with pytest.raises(ValueError, match="not the document's text"):
        X.cuad_clause_rows([row])


# ---------------------------------------------------------------------------
# The real stage
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def stage() -> dict[str, Any]:
    if not STAGE.exists() or not sources.available():
        pytest.skip("data/v9_4/stage or data/v9_4/sources is missing")
    with STAGE.open(encoding="utf-8") as fh:
        rows = [r for r in map(json.loads, fh) if r["expected"] in ("contract", "merger_agreement")]
    answers = [m for name in MAUD_FILES for m in sources.read_csv(name)]
    edits = Edits(rows)
    counts = {"cuad": X.label_contracts(edits, sources.read_csv("cuad_master_clauses.csv")),
              "ex10": X.label_ex10(edits), "mergers": X.label_mergers(edits, answers, signed.load_proposals())}
    return {"edits": edits, "counts": counts, "maud": answers}


def test_real_counts(stage):
    assert stage["counts"]["cuad"] == {
        "document_name": 501, "agreement_date": 379, "governing_law": 418, "renewal_terms": 149}
    assert stage["counts"]["ex10"] == {"governing_law": 69}
    mergers = dict(stage["counts"]["mergers"])
    assert mergers.pop("merger_consideration") > 0  # moves as people decide the proposals
    assert mergers == {
        "document_name": 151, "agreement_date": 151, "governing_law": 148, "acquirer": 124, "target": 130,
        "merger_sub": 130, "outside_date": 116, "parent_termination_fee": 52,
        "maud_clause_labels": 1}


@pytest.mark.parametrize("printed, value", [("$5,000,000", "5000000.00"), ("$1.25 billion", "1250000000.00"),
                                            ("$62.5 million", "62500000.00")])
def test_a_fee_is_dollars_and_cents(printed, value):
    text = f"“Parent Termination Fee” means an amount equal to {printed}."
    assert X.parent_termination_fee(X.Folded(text)).value == value


def test_every_real_value_is_its_evidence(stage):
    edits, codes = stage["edits"], Counter()
    for row in edits.rows:
        fields = X.CONTRACT_FIELDS if row["expected"] == "contract" else X.MERGER_FIELDS
        for field in fields:
            value, code = row["gt_fields"][field], presence(row)[field]
            codes[code] += 1
            spans = edits.evidence.get((row["document_id"], field), [])
            if code != POPULATED:
                assert (value, code, spans) == ("", PENDING, [])
                continue
            printed = [X.squash(s["text"]) for s in spans]
            assert all(row["doc_text"][s["start"]:s["end"]] == s["text"] for s in spans)
            if field.endswith("_date"):
                assert value in [d for d, _ in X.printed_dates(printed[0])]
            elif field == "merger_sub":
                assert json.loads(value) == printed
            elif field == "merger_consideration":
                assert value == row["expected_subclass"] and printed
            elif field == "parent_termination_fee":
                digits, _, scale = printed[0].removeprefix("$").strip().replace(",", "").partition(" ")
                assert float(value) == float(digits) * {"": 1, "million": 1e6, "billion": 1e9}[scale]
            else:
                assert value == " ".join(printed)
                assert not X._REDACTED.search(value)
    assert codes[ABSENT] == 0


def test_real_values_read_in_the_documents(stage):
    gt = {d: r["gt_fields"] for d, r in stage["edits"].by_id.items()}
    assert gt["DOC-5c44797b6add60e4"]["acquirer"] == "United Rentals (North America), Inc."
    assert gt["DOC-28d648712475de01"]["outside_date"] == "2021-06-14"
    assert gt["DOC-d03deea0b0431ed2"]["parent_termination_fee"] == ""  # the lesser of two amounts
    assert gt["DOC-2426a3d7148abdc7"]["governing_law"] == ""  # marked, but the expert gave no answer
    assert gt["DOC-ec43cb18797f07d0"]["governing_law"].startswith("Except to the extent")
    assert "15 U.S.C." in gt["DOC-a56e38e855378380"]["governing_law"]
    assert gt["DOC-d88df91b9999b660"]["governing_law"].endswith("International Sale of Goods.")
    assert gt["DOC-09c0c774c3e5ec74"]["agreement_date"] == ""  # signed on 3-29-2016 and 3-31-16
    assert gt["DOC-ce4a2f8986acc2bc"]["agreement_date"] == "2019-11-05"  # both signed that day
    for doc in ("DOC-45f801408be08af6", "DOC-0a29136832720e65"):  # a proposal disputes the expert and the subclass
        [row] = [p for p in signed.load_proposals() if (p["document_id"], p["field"]) == (doc, "expected_subclass")]
        assert row["decided_by"] or gt[doc]["merger_consideration"] == ""


@pytest.mark.parametrize(("doc", "date", "fee"), [
    ("DOC-2f9cf3ce009aaaf0", X.AMENDED, X.AMENDED),
    ("DOC-63beb09b179ea4ee", X.AMENDED, None),
    ("DOC-03712a2b0a99a314", X.AMENDED, None),
    ("DOC-096078d55baf9eac", X.AMENDED, "52000000.00"),
    ("DOC-f099c5c73d56631e", X.AMENDED, "22500000.00"),  # the amendment itself sets this fee
    ("DOC-386ac6d669b7731c", "2021-04-19", X.AMENDED),
])
def test_real_agreements_with_an_amendment(stage, doc, date, fee):
    edits = stage["edits"]
    for field, want in (("outside_date", date), ("parent_termination_fee", fee)):
        got = edits.by_id[doc]["gt_fields"][field]
        if want is not None:
            assert (got or [c.reason for c in edits.changes if (c.document_id, c.field) == (doc, field)][-1]) == want


def test_real_second_fees_are_pending(stage):
    edits = stage["edits"]
    assert {c.document_id for c in edits.changes if c.reason == X.SECOND_FEE} == {
        "DOC-150cf17e2eb76071", "DOC-ab5578f1f9f04244", "DOC-f930a847245e2062", "DOC-f9870e3b8fd141b0",
        "DOC-30eda1e78a5f6fb5", "DOC-f09307ad314d386f"}


def test_real_values_that_were_read_again(stage):
    gt = {d: r["gt_fields"] for d, r in stage["edits"].by_id.items()}
    assert "Page 55" not in gt["DOC-53e364f030a30b5c"]["governing_law"]
    assert "written under Texas law" in gt["DOC-53e364f030a30b5c"]["governing_law"]
    assert "subject to the laws of the State of Michigan" in gt["DOC-d7a7c1ffbf5b6cbb"]["governing_law"]
    assert "as set forth in sub sections" in gt["DOC-1a8aa868227dbd45"]["renewal_terms"]
    renewal = gt["DOC-ec43cb18797f07d0"]["renewal_terms"]
    assert "then current term if: (1) Franchisee" in renewal and renewal.endswith("training requirements.")
    assert gt["DOC-34904aee099a62c7"]["agreement_date"] == "2012-11-15"
    assert gt["DOC-a41ac47e80ec56c9"]["agreement_date"] == "2013-01-01"
    assert gt["DOC-16075386cdd1bfd0"]["document_name"] == "AGENTS' CERTIFICATE"
    clauses = json.loads(gt["DOC-2f9cf3ce009aaaf0"]["maud_clause_labels"])
    assert clauses["Superior Offer Definition"]["answer"] == "No"


def test_real_maud_answers(stage):
    out = X.maud_answer_rows(stage["edits"].rows, stage["maud"])
    assert len(out) == 20_484
    keys = {(r["document_id"], r["text_type"], r["maud_question"], r["subquestion"]) for r in out}
    assert len(keys) == len(out)
    assert len({r["document_id"] for r in out}) == 151
    assert sum(r["excerpt_found"] for r in out) == 19_218
    cut = Counter(r["excerpt_found"] for r in out if r["document_id"] == "DOC-f546c7d6cf2e77e2")
    assert cut == {False: 139, True: 1}  # the text stops at page 30
    for r in out:
        spans = [n for x in r["excerpt_spans"] for n in (x["start"], x["end"])]
        assert spans == sorted(spans), "overlapping spans"
        assert (r["excerpt_start"] >= 0) or not r["excerpt_found"]


def test_real_cuad_clauses(stage):
    out = X.cuad_clause_rows(stage["edits"].rows)
    assert len(out) == 13_739
    assert len({r["document_id"] for r in out}) == 508
    assert sum(r["cut_word"] for r in out) == 112
