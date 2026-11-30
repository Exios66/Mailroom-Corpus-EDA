"""Correspondence header restoration: the email's own header goes back on top, nothing else moves."""
import io
import json
import tarfile

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from mailroom_eda import correspondence_headers as ch
from mailroom_eda.identity import content_sha256, normalized_text_sha256

MID = "<1.2.JavaMail.evans@thyme>"
RAW = (
    f"Message-ID: {MID}\r\n"
    "Date: Wed, 19 Dec 2001 10:47:23 -0800 (PST)\r\n"
    "From: carole.frank@enron.com\r\n"
    "To: jay.reitmeyer@enron.com,\r\n\tfrank.ermis@enron.com\r\n"
    "Subject: Holiday party\r\n"
    "Mime-Version: 1.0\r\n"
    "X-From: Frank, Carole\r\n"
    "X-To: Reitmeyer, Jay, Ermis, Frank\r\n"
    "X-cc: \r\n"
    "X-bcc: \r\n"
    "X-Folder: \\Phillip_Allen_Jan2002_1\\Allen, Phillip K.\\Deleted Items\r\n"
    "X-Origin: Allen-P\r\n"
    "X-FileName: pallen (Non-Privileged).pst\r\n"
    "\r\n"
    "See you  at 5.\r\n"
).encode()
BLOCK = [
    "Date: Wed, 19 Dec 2001 10:47:23 -0800 (PST)",
    "From: carole.frank@enron.com",
    "To: jay.reitmeyer@enron.com, frank.ermis@enron.com",
    "Subject: Holiday party",
    "X-From: Frank, Carole",
    "X-To: Reitmeyer, Jay, Ermis, Frank",
    "X-cc: ",
]


def _row(text="See you at 5.", **kw):
    row = {"filename": "allen-p/deleted_items/1.", "document_id": "DOC-1", "expected": "correspondence",
           "doc_text": text, "metadata": {"message_id": MID},
           "content_sha256": content_sha256(text), "normalized_text_sha256": normalized_text_sha256(text),
           "gt_fields": {"token_estimate": ch.token_estimate(text), "context_window_band": "<=4k"}}
    row.update(kw)
    return row


def test_split_message_unfolds_continuation_lines():
    headers, body = ch.split_message(ch.decode_message(RAW))
    assert ch.header_value(headers, "to") == "jay.reitmeyer@enron.com, frank.ermis@enron.com"
    assert body == "See you  at 5.\n"


def test_header_block_keeps_communication_lines_in_file_order():
    headers, _ = ch.split_message(ch.decode_message(RAW))
    assert ch.header_block(headers) == BLOCK
    assert "Subject: Holiday party" not in ch.header_block(headers, skip_subject=True)


def test_restored_text_is_header_then_the_untouched_old_text():
    out = ch.restore_row(_row(), RAW)
    assert out.reason == ""
    assert out.new_text == "\n".join(BLOCK) + "\n\nSee you at 5."
    assert out.new_text.endswith("See you at 5.")
    for leak in ("Message-ID", "X-Folder", "X-Origin", "X-FileName", "X-bcc", "Mime-Version"):
        assert leak not in out.new_text


def test_an_opening_subject_line_is_not_repeated():
    out = ch.restore_row(_row("Subject: Holiday party\n\nSee you at 5."), RAW)
    assert out.new_text.count("Subject: Holiday party") == 1
    assert out.new_text.endswith("Subject: Holiday party\n\nSee you at 5.")


@pytest.mark.parametrize(("row", "raw", "reason"), [
    (_row(), None, "maildir_file_missing"),
    (_row(metadata={"message_id": "<other@x>"}), RAW, "message_id_mismatch"),
    (_row(metadata={}), RAW, "message_id_mismatch"),
    (_row("Something else entirely."), RAW, "body_mismatch"),
])
def test_unverified_rows_are_refused_not_guessed(row, raw, reason):
    out = ch.restore_row(row, raw)
    assert out.new_text is None and out.reason == reason


def test_restoration_is_idempotent():
    first = ch.restore_row(_row(), RAW).new_text
    assert ch.restore_row(_row(first), RAW).new_text is None


def test_quoted_printable_body_is_compared_decoded():
    raw = RAW.replace(b"Mime-Version: 1.0\r\n", b"Content-Transfer-Encoding: quoted-printable\r\n").replace(
        b"See you  at 5.\r\n", b"See you=20at =\r\n5.=09\r\n")
    out = ch.restore_row(_row(), raw)
    assert out.reason == "" and out.new_text.endswith("\n\nSee you at 5.")


def test_with_text_recomputes_only_derived_fields():
    row = _row()
    new = ch.with_text(row, "x" * 70_000)
    assert new["content_sha256"] == content_sha256("x" * 70_000)
    assert new["normalized_text_sha256"] == normalized_text_sha256("x" * 70_000)
    assert new["gt_fields"] == {"token_estimate": "17500", "context_window_band": "<=32k"}
    assert ch.derived_problems(new) == [] and ch.derived_problems(row) == []
    assert list(new) == list(row)


def test_rewrite_jsonl_changes_only_restored_rows(tmp_path):
    keep = json.dumps({"filename": "c.txt", "expected": "contract", "doc_text": "See you at 5."}, ensure_ascii=False)
    line = json.dumps(_row(), ensure_ascii=False)
    src, dst = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    src.write_text(line + "\n" + keep + "\n", encoding="utf-8")
    new_text = "Date: x\n\nSee you at 5."
    assert ch.rewrite_jsonl(src, dst, {"See you at 5.": new_text}) == 1
    out = dst.read_text(encoding="utf-8").split("\n")
    assert out[1] == keep and out[2] == ""
    assert json.loads(out[0]) == ch.with_text(_row(), new_text)


def test_rewrite_parquet_ground_truth_matches_on_filename(tmp_path):
    gf = json.dumps({"intent": "notice", "token_estimate": "3", "context_window_band": "<=4k"})
    t = pa.Table.from_pylist([
        {"filename": "a", "expected": "correspondence", "gt_fields": gf, "content_sha256": "old",
         "normalized_text_sha256": "old", "split": "train"},
        {"filename": "b", "expected": "contract", "gt_fields": gf, "content_sha256": "keep",
         "normalized_text_sha256": "keep", "split": "test"},
    ])
    src, dst = tmp_path / "a.parquet", tmp_path / "b.parquet"
    pq.write_table(t, src)
    assert ch.rewrite_parquet(src, dst, {"a": "Date: Wed\n\nhello"}, {"hello": "Date: Wed\n\nhello"}) == 1
    back = pq.read_table(dst).to_pylist()
    assert back[0]["content_sha256"] == content_sha256("Date: Wed\n\nhello")
    assert json.loads(back[0]["gt_fields"]) == {"intent": "notice", "token_estimate": "4", "context_window_band": "<=4k"}
    assert back[1] == t.to_pylist()[1]


def test_rewrite_parquet_blind_default_matches_text_and_filename(tmp_path):
    t = pa.Table.from_pylist([
        {"filename": "a", "doc_text": "hello", "prompt": ""},
        {"filename": "z", "doc_text": "hello", "prompt": ""},  # same text, not a restored row
    ])
    src, dst = tmp_path / "a.parquet", tmp_path / "b.parquet"
    pq.write_table(t, src)
    assert ch.rewrite_parquet(src, dst, {"a": "H\n\nhello"}, {"hello": "H\n\nhello"}) == 1
    assert [r["doc_text"] for r in pq.read_table(dst).to_pylist()] == ["H\n\nhello", "hello"]


def test_read_maildir_files_reads_only_named_members(tmp_path):
    tar_path = tmp_path / "m.tar.gz"
    with tarfile.open(tar_path, "w:gz") as tar:
        for name, data in (("maildir/allen-p/deleted_items/1.", RAW), ("maildir/other/2.", b"x")):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    assert ch.read_maildir_files(tar_path, ["allen-p/deleted_items/1.", "missing/3."]) == {
        "allen-p/deleted_items/1.": RAW}


class _Api:
    """A Hub stand-in: ``trees`` maps a revision to its files, ``fail`` makes branch-at-base 500."""

    def __init__(self, trees, branches, fail=False):
        self.trees, self.branches, self.fail, self.created = trees, dict(branches), fail, []

    def list_repo_refs(self, *a, **k):
        refs = [type("Ref", (), {"name": n, "target_commit": c})() for n, c in self.branches.items()]
        return type("Refs", (), {"branches": refs})()

    def list_repo_tree(self, repo, repo_type, revision, recursive):
        return [type("F", (), {"path": p, "size": 1, "lfs": None, "blob_id": h})()
                for p, h in self.trees[revision].items()]

    def create_branch(self, repo, repo_type, branch, revision=None):
        import httpx
        from huggingface_hub.errors import HfHubHTTPError

        if revision is not None and self.fail:
            raise HfHubHTTPError("500", response=httpx.Response(500, request=httpx.Request("POST", "https://hf.co")))
        self.created.append(revision)
        self.branches[branch] = revision or self.branches["main"]


BASE = {"a.jsonl": "1"}


def test_ensure_branch_creates_it_at_the_base():
    api = _Api({ch.BASE_REVISION: BASE}, {"main": "m"})
    assert ch.ensure_branch(api) == ch.BASE_REVISION and api.created == [ch.BASE_REVISION]


def test_ensure_branch_falls_back_to_an_identical_main_on_a_server_error():
    api = _Api({ch.BASE_REVISION: BASE, "main": BASE, "m": BASE}, {"main": "m"}, fail=True)
    assert ch.ensure_branch(api) == "m" and api.created == [None]


def test_ensure_branch_refuses_main_with_different_files():
    from huggingface_hub.errors import HfHubHTTPError

    api = _Api({ch.BASE_REVISION: BASE, "main": {"a.jsonl": "2"}}, {"main": "m"}, fail=True)
    with pytest.raises(HfHubHTTPError):
        ch.ensure_branch(api)


def test_ensure_branch_never_reuses_a_branch_that_was_committed_on():
    api = _Api({ch.BASE_REVISION: BASE, "x": {"a.jsonl": "new"}}, {"main": "m", ch.BRANCH: "x"})
    with pytest.raises(SystemExit, match="refusing"):
        ch.ensure_branch(api)
    assert api.created == []


def _base(tmp_path, monkeypatch, files):
    """A fake base whose manifest pins ``files``; the manifest hash is pinned to match."""
    for rel, body in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(body, encoding="utf-8")
    shas = [f"  {rel}  {ch.sha256_file(tmp_path / rel)}" for rel in sorted(files)]
    (tmp_path / "manifest.txt").write_text("\n".join(["name : x", "sha256     :", *shas, ""]), encoding="utf-8")
    monkeypatch.setattr(ch, "BASE_MANIFEST_SHA256", ch.sha256_file(tmp_path / "manifest.txt"))
    monkeypatch.setattr(ch, "BASE_SIDECAR_SHA256", ch.sha256_file(tmp_path / "ground_truth_hardened.jsonl"))


def test_check_base_refuses_a_base_file_that_differs_from_the_manifest(tmp_path, monkeypatch):
    _base(tmp_path, monkeypatch, {"ground_truth_hardened.jsonl": "", "README.md": "v9.3"})
    assert ch.check_base(tmp_path) == []
    (tmp_path / "README.md").write_text("edited", encoding="utf-8")
    with pytest.raises(SystemExit, match="README.md"):
        ch.check_base(tmp_path)


def test_check_base_refuses_an_unpinned_manifest(tmp_path, monkeypatch):
    _base(tmp_path, monkeypatch, {"ground_truth_hardened.jsonl": ""})
    monkeypatch.setattr(ch, "BASE_MANIFEST_SHA256", "0" * 64)
    with pytest.raises(SystemExit, match="v9.3 manifest"):
        ch.check_base(tmp_path)


def test_publish_refuses_main_and_a_partial_stage(tmp_path):
    with pytest.raises(SystemExit, match="main"):
        ch.publish(tmp_path, "tok", branch="main", message="m")
    with pytest.raises(SystemExit, match="refused"):
        ch.publish(tmp_path, "tok", message="m")
    (tmp_path / ch.REFUSED_FILE).write_text('{"document_id": "c-1"}\n', encoding="utf-8")
    with pytest.raises(SystemExit, match="refused rows"):
        ch.publish(tmp_path, "tok", message="m")
