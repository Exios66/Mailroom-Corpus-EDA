"""Contract and merger labels from the CUAD and MAUD expert answers: small rows per rule, then the real stage."""
from __future__ import annotations

import csv
import json
from collections import Counter
from typing import Any

import pytest

from mailroom_eda.config import ROOT
from mailroom_eda.v9_4 import expert_labels as X
from mailroom_eda.v9_4 import sources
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


def test_a_refused_mark_is_not_published():
    doc, field = "DOC-e26b1d09695fbc94", "document_name"
    assert (doc, field) in X.REFUSED
    marks, answers = {"Document Name": ["EXHIBIT 'B'"]}, {"Document Name": "EXHIBIT 'B'"}
    assert cuad("EXHIBIT 'B' text", marks, answers, doc=doc)[0][field] == ""
    assert cuad("EXHIBIT 'B' text", marks, answers)[0][field] == "EXHIBIT 'B'"


def test_a_contract_missing_from_the_master_file_raises():
    with pytest.raises(ValueError, match="not in the CUAD master clauses"):
        X.label_contracts(Edits([make_row("text")]), [])


def test_ex10_governing_law():
    def label(text: str) -> str:
        row = make_row(text, corpus="sec_edgar")
        X.label_ex10(Edits([row]))
        assert presence(row)["document_name"] == PENDING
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


def merger(text: str = MERGER, subclass: str = "all_cash", answer: str = "All Cash", tmp=None,
           proposals: tuple[dict[str, str], ...] = (), decide: tuple[str, str] | None = None) -> tuple[dict[str, str], Edits]:
    row = make_row(text, cls="merger_agreement", corpus="maud", subclass=subclass, contract="contract_1")
    edits = Edits([row])
    if decide:
        edits.set_top(row, "expected_subclass", decide[0], rule="label_proposal", reason="r", basis=decide[1],
                      signer="AB" if decide[1] == "signed" else "")
    sheet = tmp / "proposals.csv" if tmp else X.PROPOSALS_CSV
    if tmp:
        with sheet.open("w", encoding="utf-8", newline="") as fh:
            out = csv.DictWriter(fh, ["document_id", "field", "doc_class", "gold_now", "evidence", "decision",
                                      "decided_by"])
            out.writeheader()
            out.writerows({"document_id": "DOC-1", "field": "expected_subclass", "doc_class": "merger_agreement",
                           "evidence": "right to receive $10.00\nin cash"} | p for p in proposals)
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


def test_an_unreadable_merger_sub_voids_the_whole_list():
    second = "(“Merger Sub”), {} a Delaware corporation (“Merger Sub II”), and Small Inc., a"
    two = MERGER.replace("(“Merger Sub”), and Small Inc., a", second)
    assert json.loads(merger(two.format("Tiny Two LLC,"))[0]["merger_sub"]) == ["Tiny Merger Sub, Inc.", "Tiny Two LLC"]
    assert merger(two.format("wholly owned by Parent,"))[0]["merger_sub"] == ""


@pytest.mark.parametrize(("subclass", "answer", "proposals", "published"), [
    ("all_cash", "All Cash", (), "all_cash"),
    ("other", "All Cash", (), ""),
    ("all_stock", "All Cash", (), ""),
    ("all_cash", "All Cash", ({"gold_now": "all_stock"},), ""),
    ("all_cash", "All Cash", ({"gold_now": "all_stock", "decision": "reject"},), ""),
    ("all_cash", "All Cash", ({"gold_now": "all_stock", "decision": "reject", "decided_by": "AB"},), "all_cash"),
])
def test_consideration_needs_the_expert_the_subclass_and_no_open_proposal(tmp_path, subclass, answer, proposals, published):
    gt, _ = merger(subclass=subclass, answer=answer, proposals=proposals, tmp=tmp_path)
    assert gt["merger_consideration"] == published


@pytest.mark.parametrize(("basis", "provenance"), [("signed", "signed:AB"), ("preview", "preview:subclass_decision")])
def test_consideration_follows_a_decided_subclass(tmp_path, basis, provenance):
    proposal = {"gold_now": "all_cash"}
    gt, edits = merger(subclass="all_stock", answer="All Stock", proposals=(proposal,), decide=("all_cash", basis),
                       tmp=tmp_path)
    assert gt["merger_consideration"] == "all_cash"
    assert edits.provenance["DOC-1", "merger_consideration"] == provenance
    assert edits.evidence["DOC-1", "merger_consideration"][0]["text"] == "right to receive $10.00 in cash"
    gt, _ = merger(subclass="all_stock", proposals=(proposal | {"evidence": "not printed anywhere"},),
                   decide=("all_cash", basis), tmp=tmp_path)
    assert gt["merger_consideration"] == ""


def test_maud_answers_carry_the_excerpt_offsets():
    row = make_row(MERGER, cls="merger_agreement", contract="contract_1")
    excerpt = ("6.3 No Solicitation by the Company. <omitted> governed by the laws\n of the  State of Delaware. (Page 9)")
    lost = "a sentence that the document has lost, long enough to count"
    out = X.maud_answer_rows([row], [
        maud(text=excerpt, question="q1", subquestion="s"), maud(text=lost, question="q2"),
        maud(text="x", question="q1", subquestion="s", data_type="abridged", answer="cash"), maud(contract_name="contract_2")])
    assert [(r["question"], r["subquestion"], r["excerpt_found"]) for r in out] == [("q1", "s", True), ("q2", "", False)]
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
              "ex10": X.label_ex10(edits), "mergers": X.label_mergers(edits, answers)}
    return {"edits": edits, "counts": counts, "maud": answers}


def test_real_counts(stage):
    assert stage["counts"]["cuad"] == {
        "document_name": 504, "agreement_date": 382, "governing_law": 419, "renewal_terms": 149}
    assert stage["counts"]["ex10"] == {"governing_law": 69}
    mergers = dict(stage["counts"]["mergers"])
    assert mergers.pop("merger_consideration") > 0  # moves as people decide the proposals
    assert mergers == {
        "document_name": 151, "agreement_date": 151, "governing_law": 148, "acquirer": 124, "target": 130,
        "merger_sub": 130, "outside_date": 121, "parent_termination_fee": 60}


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
    # the expert and the published subclass agree there, but a proposal disputes both
    for doc in ("DOC-45f801408be08af6", "DOC-0a29136832720e65"):
        by = stage["edits"].provenance.get((doc, "expected_subclass"), "")
        assert by or gt[doc]["merger_consideration"] == "" or _decided(doc)


def _decided(doc: str) -> bool:
    row = X._subclass_proposals(X.PROPOSALS_CSV).get(doc)
    return row is None or bool(row["decided_by"].strip())


def test_real_maud_answers(stage):
    out = X.maud_answer_rows(stage["edits"].rows, stage["maud"])
    assert len(out) == 20_484
    keys = {(r["document_id"], r["text_type"], r["question"], r["subquestion"]) for r in out}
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
