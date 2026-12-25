"""Email labels are what the header prints; a thread is only what the texts themselves show."""
from __future__ import annotations

import json
from collections import defaultdict

import pytest

from mailroom_eda.config import DATA_DIR
from mailroom_eda.v9_4.core import ABSENT, PENDING, POPULATED, Edits, gt, presence
from mailroom_eda.v9_4.email_labels import THREADS_JSON, apply_threads, label_headers, parse_header

STAGE = DATA_DIR / "v9_4" / "stage" / "parquet"
X500 = "</O=ENRON/OU=NA/CN=RECIPIENTS/CN=X>"


def text_of(sender="Tana Jones", to="", x_to="", cc="", x_cc="", subject="Hello", body="Body.",
            date="Tue, 20 Mar 2001 22:33:00 -0800 (PST)"):
    return (f"Date: {date}\nFrom: a@enron.com\nTo: {to}\nCc: {cc}\nX-From: {sender}\nX-To: {x_to}\n"
            f"X-cc: {x_cc}\n\nSubject: {subject}\n\n{body}")


def make_row(doc_id="DOC-1", filename="jones-t/inbox/1.", text=None, **over):
    row = {"document_id": doc_id, "filename": filename, "split": "train", "expected": "correspondence",
           "doc_text": text if text is not None else text_of(),
           "gt_fields": {"relationships": "[]", "related_document_ids": "[]", "gt_presence": "{}"},
           "matter_id": "", "matter_construction": "", "group_id": "", "group_role": "",
           "relationships": [], "related_document_ids": [], "thread_position": "", "thread_size": "",
           "thread_evidence": ""}
    return {**row, **over}


def names(line):
    return [n.text for n in line.names]


def to_names(x_to, to=""):
    return names(parse_header(text_of(x_to=x_to, to=to)).to)


@pytest.mark.parametrize(("printed", "name"), [
    ("Rick Johnson", "Rick Johnson"),
    (f"Foust, L. Michelle {X500}", "Foust, L. Michelle"),
    (f"Winfree, O'Neal D. {X500}", "Winfree, O'Neal D."),
    ('"Louis Potempa" <potempa@kingwoodcable.com>@ENRON', "Louis Potempa"),
    ('"Kao, Linda" <L@smu.edu>@ENRON <IMCEANOTES-+22Kao+2C@ENRON.com>', "Kao, Linda"),
    ("'nikki cole <-nikole@excite.com>@ENRON' <IMCEANOTES-nikki@ENRON.com>", "nikki cole"),
    ("AWagner@kayescholer.COM@ENRON", "AWagner@kayescholer.COM"),
    ("<Ariel.Sandin@bus.utexas.edu>@ENRON", "Ariel.Sandin@bus.utexas.edu"),
    ("webmaster@cera.com", "webmaster@cera.com"),
    ("Kelly Kimberly@Enron Communications", "Kelly Kimberly"),
    ("jpelti@lsumc.edu (Peltier, Jacques C)@ENRON", "Peltier, Jacques C"),
    ("John Ale/HOU/AZURIX@ENRON", "John Ale"),
    ("Schuler, Lance (Legal) " + X500, "Schuler, Lance (Legal)"),
    ("Gary Roush (E-mail) <groush@dttus.com>", "Gary Roush"),
    ('"LNG/C Hoegh Galleon - Master" <master.amar@hoegh.no>', "LNG/C Hoegh Galleon - Master"),
    ('"        -         *CFinch@PepcoEnergy.com" <CFinch@PepcoEnergy.com>', "CFinch@PepcoEnergy.com"),
    ("NIEXCHNG-007659   * <cjlargura@nisource.com>", "NIEXCHNG-007659"),
    ("\"':Rhonda.L.Denton@enron.com'\"\t <:Rhonda.L.Denton@enron.com>", "Rhonda.L.Denton@enron.com"),
])
def test_a_name_is_copied_as_printed_without_its_address(printed, name):
    h = parse_header(text_of(sender=printed))
    assert names(h.sender) == [name]
    assert to_names(printed, to="a@b.com") == [name]


def test_every_name_stands_at_its_span():
    text = text_of(x_to=f'Lay, Kenneth {X500}, "Kevin Rhodes" <k@mgltd.com> @ ENRON', to="a@b.c, d@e.f")
    for n in parse_header(text).to.names:
        assert text[slice(*n.span)] == n.text


def test_a_comma_inside_a_name_does_not_divide_the_list():
    # Exchange: Last, First <address>, mixed with bare addresses the To line may not repeat.
    assert to_names(f"acomnes@enron.com, Lay, Kenneth {X500}, 'k@x.com', Shelk, John {X500}", "a@b.c") == [
        "acomnes@enron.com", "Lay, Kenneth", "k@x.com", "Shelk, John"]
    # Notes: First Last with no address, one person per comma.
    assert to_names('Tana Jones, "Rhodes, Kevin" <k@m.com> @ ENRON, Beth Apollo', "a@b.c, d@e.f, g@h.i") == [
        "Tana Jones", "Rhodes, Kevin", "Beth Apollo"]
    # A full name before a named address is a person, not a surname.
    assert to_names("Kay Mann, jo@x.com <jo@x.com>", "a@b.c, jo@x.com") == ["Kay Mann", "jo@x.com"]
    # Quoted with single quotes, and a comma inside a comment.
    assert to_names("'Davis, Phil' <p@k.com>, 'Eng,Larry' <e@n.com>, x@l.edu (Peltier, Jacques)@ENRON") == [
        "Davis, Phil", "Eng,Larry", "Peltier, Jacques"]
    # A one-part Exchange name leaves its first name empty.
    assert to_names(f"Global CounterParty, {X500}, Moran, Tom {X500}") == ["Global CounterParty", "Moran, Tom"]


def test_a_list_that_does_not_show_its_people_stays_unread():
    assert parse_header(text_of(x_to="Hillis, Kimberly", to="kimberly.hillis@enron.com")).to.problem
    assert not parse_header(text_of(x_to="Hillis, Kimberly", to="hillis@enron.com, kim@enron.com")).to.problem
    for hidden in ("(Recipient list suppressed)", "undisclosed-recipients:;@ENRON", '"FT.com Users":,',
                   "<Undisclosed-Recipient:@mailman.enron.com;>", "Undisclosed.Recipients@mailman.enron.com"):
        assert "does not show the recipient list" in parse_header(text_of(x_to=hidden)).to.problem
    for garbled in ("gustin.Ros@NERA.com, raniere.1@osu.edu <G>", "david_Weekley@DWHOMES> <<>, a@b.com"):
        assert "garbled" in parse_header(text_of(x_to=garbled)).to.problem
    assert parse_header(text_of(to="a@b.c")).to.problem, "an address with no name is not an empty To line"
    assert parse_header(text_of(sender="@ENRON")).sender.problem
    assert parse_header(text_of(sender='""')).sender.problem


def test_the_header_ends_where_the_body_starts():
    text = text_of(subject="Re: Lunch", body="To: Someone Else\nHi")
    h = parse_header(text)
    assert h.lines["Subject"].text == "Re: Lunch"
    assert text[h.end:].strip() == "To: Someone Else\nHi"
    assert h.date == "2001-03-20", "the printed day, not the UTC day"
    assert parse_header("Hello\nFrom: x").lines == {}
    assert parse_header("To: a@b.c\nX-To: Ann Lee\nTo: Someone Else").lines["To"].text == "a@b.c", "a second To is body"


def test_labels_carry_value_code_and_span():
    text = text_of(x_to="Ann Lee, Bo Ray", to="a@b.c, d@e.f", x_cc="Cy Fox, Bo Ray, Ann Lee", cc="a@b.c, d@e.f, g@h.i")
    e = Edits([make_row(text=text)])
    label_headers(e)
    row = e.rows[0]
    assert {k: gt(row)[k] for k in ("sender", "recipient", "additional_recipients", "communication_date")} == {
        "sender": "Tana Jones", "recipient": "Ann Lee", "additional_recipients": '["Bo Ray", "Cy Fox"]',
        "communication_date": "2001-03-20"}
    assert set(presence(row).values()) == {POPULATED}
    assert [s["text"] for s in e.evidence["DOC-1", "additional_recipients"]] == ["Bo Ray", "Cy Fox"]
    assert e.evidence["DOC-1", "communication_date"][0]["text"] == "Tue, 20 Mar 2001 22:33:00 -0800 (PST)"
    assert {(c.basis, c.rule) for c in e.changes} == {("rule", "email_header")}


def test_a_name_in_another_case_is_the_same_person():
    text = text_of(x_to="Ann Lee, Bo@X.com", to="a@b.c, bo@x.com", x_cc="bo@x.com, ANN LEE, Cy Fox",
                   cc="bo@x.com, a@b.c, g@h.i")
    e = Edits([make_row(text=text)])
    label_headers(e)
    assert gt(e.rows[0])["additional_recipients"] == '["Bo@X.com", "Cy Fox"]'
    assert [s["text"] for s in e.evidence["DOC-1", "additional_recipients"]] == ["Bo@X.com", "Cy Fox"]


def test_an_empty_line_is_absent_and_an_unread_line_is_pending():
    e = Edits([make_row("DOC-1"), make_row("DOC-2", text=text_of(x_to="Bo Ray", to="b@c.d")),
               make_row("DOC-3", text=text_of(x_to="undisclosed-recipients:;", x_cc="Cy Fox", cc="c@d.e")),
               make_row("DOC-4", expected="contract"),
               make_row("DOC-5", text=text_of(body="Dear Members:\nThe game is on Friday."))])
    label_headers(e)
    codes = [(presence(r).get("recipient"), presence(r).get("additional_recipients")) for r in e.rows]
    assert codes == [(ABSENT, ABSENT), (POPULATED, ABSENT), (PENDING, PENDING), (None, None), (PENDING, ABSENT)]
    assert gt(e.rows[2])["additional_recipients"] == "[]"


BODY = ("Please send the signed termination letters to the four counterparties on the list below before "
        "noon on Friday, and call me first about Whirlpool, which may already have paid the full amount.")


def thread(tmp_path, *evidence, removed=()):
    emails = [{"document_id": "DOC-1", "evidence": []}, {"document_id": "DOC-2", "evidence": list(evidence)}]
    path = tmp_path / "threads.json"
    path.write_text(json.dumps({"threads": [{"about": "letters", "emails": emails}],
                                "removed": [{"document_ids": list(removed), "reason": "not a conversation"}]}))
    return path


def pair(subject="Re: Letters", body=f"Done.\n\n> {BODY[:90]}\n> {BODY[90:]}", date="Wed, 21 Mar 2001 08:00:00 -0800"):
    return [make_row("DOC-1", text=text_of(subject="Letters", body=BODY)),
            make_row("DOC-2", "jones-t/inbox/2.", text_of(subject=subject, body=body, date=date))]


def test_a_reply_is_linked_both_ways_and_mirrored(tmp_path):
    e = Edits(pair())
    assert apply_threads(e, thread(tmp_path, "reply_prefix", "quoted_parent")) == {
        "threads": 1, "rows": 2, "responds_to": 1, "removed": 0}
    first, reply = e.rows
    assert (first["relationships"], reply["relationships"]) == ([], ["responds_to"])
    assert (first["related_document_ids"], reply["related_document_ids"]) == (["DOC-2"], ["DOC-1"])
    assert first["matter_id"] == reply["matter_id"] != ""
    assert (reply["thread_position"], reply["thread_size"]) == (1, 2)
    assert reply["thread_evidence"] == "reply_prefix+quoted_parent"
    assert gt(reply)["relationships"] == '["responds_to"]'
    assert gt(reply)["related_document_ids"] == '["DOC-1"]'


def test_a_quoted_parent_alone_is_a_reply_and_a_copy_is_not(tmp_path):
    e = Edits(pair(subject="Letters"))
    apply_threads(e, thread(tmp_path, "quoted_parent"))
    assert e.rows[1]["relationships"] == ["responds_to"]
    e = Edits(pair(subject="Letters", body=f"Where: room 5\n{BODY}"))
    apply_threads(e, thread(tmp_path, "same_message"))
    assert e.rows[1]["relationships"] == [] and e.rows[1]["related_document_ids"] == ["DOC-1"]


def test_a_link_the_text_does_not_show_stops_the_build(tmp_path):
    with pytest.raises(ValueError, match="does not show reply_prefix"):
        apply_threads(Edits(pair(subject="Letters")), thread(tmp_path, "reply_prefix"))
    with pytest.raises(ValueError, match="does not show reply_prefix"):
        apply_threads(Edits(pair(subject="Re: Lunch")), thread(tmp_path, "reply_prefix"))
    other = pair(body=BODY)
    other[1]["doc_text"] = other[1]["doc_text"].replace("Tana Jones", "Bo Ray")
    with pytest.raises(ValueError, match="does not show same_message"):
        apply_threads(Edits(other), thread(tmp_path, "same_message"))
    with pytest.raises(ValueError, match="does not show quoted_parent"):
        apply_threads(Edits(pair(body="Done.")), thread(tmp_path, "quoted_parent"))
    with pytest.raises(ValueError, match="does not show quoted_parent"):
        apply_threads(Edits(pair(body=BODY)), thread(tmp_path, "quoted_parent"))
    with pytest.raises(ValueError, match="does not show shared_parent"):
        apply_threads(Edits(pair(body="Done.")), thread(tmp_path, "shared_parent"))
    with pytest.raises(ValueError, match="needs evidence"):
        apply_threads(Edits(pair()), thread(tmp_path))
    with pytest.raises(ValueError, match="order they were sent"):
        apply_threads(Edits(pair(date="Mon, 19 Mar 2001 08:00:00 -0800")), thread(tmp_path, "reply_prefix"))


def test_an_email_stands_in_one_thread_of_at_least_two(tmp_path):
    path = thread(tmp_path, "reply_prefix")
    listing = json.loads(path.read_text())
    path.write_text(json.dumps({**listing, "threads": listing["threads"] * 2}))
    with pytest.raises(ValueError, match="in two threads"):
        apply_threads(Edits(pair()), path)
    listing["threads"][0]["emails"].pop()
    path.write_text(json.dumps(listing))
    with pytest.raises(ValueError, match="fewer than two emails"):
        apply_threads(Edits(pair()), path)


def test_a_published_thread_goes_only_with_a_reason(tmp_path):
    def stale():
        return make_row("DOC-9", "smith-m/inbox/1.", matter_id="MATTER-X", thread_size="3",
                        relationships=["responds_to"], related_document_ids=["DOC-8"])
    with pytest.raises(ValueError, match="DOC-9: its published thread"):
        apply_threads(Edits([*pair(), stale()]), thread(tmp_path, "reply_prefix"))
    e = Edits([*pair(), stale(), {**stale(), "document_id": "DOC-10"}])
    apply_threads(e, thread(tmp_path, "reply_prefix", removed=["DOC-9", "DOC-10"]))
    row = e.rows[2]
    assert row["relationships"] is not e.rows[3]["relationships"], "two rows never share a list"
    assert (row["matter_id"], row["thread_size"], row["relationships"], row["related_document_ids"]) == ("", "", [], [])


# --- the real stage --------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def real():
    if not (STAGE / "default").is_dir():
        pytest.skip("data/v9_4/stage is not built")
    pq = pytest.importorskip("pyarrow.parquet")

    def read(config):
        return [r for f in sorted((STAGE / config).glob("*/*.parquet")) for r in pq.read_table(f).to_pylist()]

    texts = {r["filename"]: r["doc_text"] for r in read("default")}
    rows = [{**r, "doc_text": texts[r["filename"]], "gt_fields": json.loads(r["gt_fields"])}
            for r in read("ground_truth") if r["expected"] == "correspondence"]
    edits = Edits(rows)
    before = {r["document_id"]: r["matter_id"] for r in rows}
    return edits, label_headers(edits), apply_threads(edits), before


def test_real_header_counts(real):
    assert real[1] == {
        "sender:populated": 999, "sender:pending_annotation": 1,
        "recipient:populated": 964, "recipient:schema_documented_absence": 21, "recipient:pending_annotation": 15,
        "additional_recipients:populated": 462, "additional_recipients:schema_documented_absence": 525,
        "additional_recipients:pending_annotation": 13, "communication_date:populated": 1000,
    }


def test_real_values_equal_their_spans(real):
    edits = real[0]
    for row in edits.rows:
        for field in ("sender", "recipient", "additional_recipients"):
            found = [s["text"] for s in edits.evidence.get((row["document_id"], field), [])]
            value = gt(row)[field]
            assert found == (json.loads(value) if field == "additional_recipients" else [value] if value else [])
            assert all(row["doc_text"][s["start"]:s["end"]] == s["text"]
                       for s in edits.evidence.get((row["document_id"], field), []))
        assert "1997-09-23" <= gt(row)["communication_date"] <= "2002-07-12"


@pytest.mark.parametrize(("doc_id", "recipient", "count", "last"), [
    ("DOC-5feb4a34e13ce77a", "acomnes@enron.com", 16, "Hoatson, Tom"),  # To drops 4 of the 17 people
    ("DOC-841103e3c854a802", None, None, "Palazzari, Catherine"),  # Cc splits each name into two addresses
    ("DOC-192ea3aa38d315de", "Saleem, Aftab", 35, "Vander velde, Nikole"),  # one person is listed twice
    ("DOC-616cf38cbd9e228b", "Nate Alvord", 37, "Neel Broker"),
    ("DOC-a8efd6e4c4d49aaf", None, None, "Schrom, Ed"),
])
def test_real_long_lists_read_by_hand(real, doc_id, recipient, count, last):
    g = gt(real[0].by_id[doc_id])
    others = json.loads(g["additional_recipients"])
    assert others[-1] == last
    if recipient:
        assert (g["recipient"], len(others)) == (recipient, count)


def test_real_threads(real):
    edits, _, counts, before = real
    assert counts == {"threads": 16, "rows": 36, "responds_to": 18, "removed": 3}
    groups = defaultdict(list)
    for r in edits.rows:
        related = [str(x) for x in r["related_document_ids"]]
        assert json.loads(gt(r)["related_document_ids"]) == related
        assert json.loads(gt(r)["relationships"]) == list(r["relationships"])
        assert all(r["document_id"] in edits.by_id[x]["related_document_ids"] for x in related)
        assert bool(r["matter_id"]) == bool(related) == bool(r["thread_evidence"])
        if r["matter_id"]:
            groups[r["matter_id"]].append(r)
            assert before[r["document_id"]] in ("", r["matter_id"]), "a kept thread keeps its published id"
    assert sorted(len(g) for g in groups.values()) == [2] * 14 + [3, 5]
    assert [m for m in groups if not m.startswith("MATTER-SUBJ-")] == [
        edits.by_id["DOC-12832a72fb4b9a49"]["matter_id"]], "the one thread whose subject is only 'Re:'"
    assert {i for i, m in before.items() if m and not edits.by_id[i]["matter_id"]} == {
        "DOC-76375ebb4cd91de9", "DOC-f9c71f80170180dc", "DOC-cf33df0934b38188"}


def test_real_labels_are_stable(real):
    edits = real[0]
    n = len(edits.changes)
    label_headers(edits)
    apply_threads(edits)
    assert len(edits.changes) == n


def test_the_thread_list_explains_every_kind_it_uses():
    listing = json.loads(THREADS_JSON.read_text(encoding="utf-8"))
    used = {k for t in listing["threads"] for e in t["emails"] for k in e["evidence"]}
    assert used == set(listing["evidence"])
