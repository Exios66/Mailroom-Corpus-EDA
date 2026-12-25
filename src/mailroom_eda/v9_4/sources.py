"""The expert annotation files v9.4 copies labels from, pinned by revision and sha256.

CUAD's ``master_clauses.csv`` and the three MAUD CSVs (both CC-BY-4.0, The Atticus Project) hold
typed expert answers for every CUAD contract and MAUD merger in the corpus.
"""
from __future__ import annotations

import csv
import hashlib
import os
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from ..config import DATA_DIR

SOURCES_DIR = DATA_DIR / "v9_4" / "sources"
CUAD_REVISION = "a3c393f5d103fd0c516374e4fdff676c8176dcb1"
MAUD_REVISION = "37d5c3b95d18dcd8404cc5ce3fd5069be062392f"


@dataclass(frozen=True)
class Source:
    name: str
    repo: str
    revision: str
    path: str
    sha256: str

    @property
    def url(self) -> str:
        return f"https://huggingface.co/datasets/{self.repo}/resolve/{self.revision}/{self.path}"


SOURCES: dict[str, Source] = {s.name: s for s in (
    Source("cuad_master_clauses.csv", "theatticusproject/cuad", CUAD_REVISION, "CUAD_v1/master_clauses.csv",
           "4da237bec677bf5b02212d523857cd57a801adde60e8021de063c8cc06823720"),
    Source("maud_train.csv", "theatticusproject/maud", MAUD_REVISION, "MAUD_v1/MAUD_train.csv",
           "bac9f2d034ad487d5398ee2ac1c876679afea509ba8e7f1092112955c6180ff9"),
    Source("maud_dev.csv", "theatticusproject/maud", MAUD_REVISION, "MAUD_v1/MAUD_dev.csv",
           "e977f99abcfd43f785272c23bcf08f8208579a6458d9088d2d5ba64c67e4cc1f"),
    Source("maud_test.csv", "theatticusproject/maud", MAUD_REVISION, "MAUD_v1/MAUD_test.csv",
           "afcbc88a4f14e8c14056469446e79f610a6eaf3a1425e61729637bd69251e697"),
)}


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def available(root: Path = SOURCES_DIR) -> bool:
    return all((root / n).is_file() for n in SOURCES)


def source_path(name: str, root: Path = SOURCES_DIR) -> Path:
    """The verified local copy of ``name``. Raise if it is missing or its bytes differ."""
    src, path = SOURCES[name], root / name
    if not path.is_file():
        raise FileNotFoundError(f"{path} missing: run scripts/build/build_v9_4_release.py --fetch-sources")
    if _sha(path) != src.sha256:
        raise AssertionError(f"{path} is not {src.repo}@{src.revision[:8]}:{src.path}")
    return path


def fetch(root: Path = SOURCES_DIR) -> None:
    """Download every source that is missing or altered. No token is needed."""
    root.mkdir(parents=True, exist_ok=True)
    for name, src in SOURCES.items():
        path = root / name
        if path.is_file() and _sha(path) == src.sha256:
            continue
        fd, tmp = tempfile.mkstemp(dir=root)
        try:
            with os.fdopen(fd, "wb") as out, urllib.request.urlopen(src.url, timeout=120) as resp:
                while block := resp.read(1 << 20):
                    out.write(block)
            if _sha(Path(tmp)) != src.sha256:
                raise AssertionError(f"{src.url} does not match its pinned sha256")
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def read_csv(name: str, root: Path = SOURCES_DIR) -> list[dict[str, str]]:
    """Every record of a verified source file."""
    csv.field_size_limit(1 << 30)
    with source_path(name, root).open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))
