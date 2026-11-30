#!/usr/bin/env python3
"""Publish reports/ to the gh-pages branch, which serves the live EDA site.

https://exios66.github.io/Mailroom-Corpus-EDA/ is served from `gh-pages`. This
repository does not use GitHub Actions, so the site is deployed by hand with
this script, from a clean, up-to-date checkout of main (`--push` refuses any other commit).

It publishes the committed bytes only: it never re-runs the pipeline, so the
canonical figures_interactive/ files (HUB-008) are served exactly as committed.
Before publishing it checks that index.html is fresh and every local link on
the site resolves, and that reports/ has no uncommitted changes.

Usage:
    python scripts/reports/deploy_site.py            # checks + dry run (default)
    python scripts/reports/deploy_site.py --push     # checks, then force-push gh-pages
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import tarfile
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _run(*cmd: str, cwd: Path = ROOT, capture: bool = False) -> str:
    res = subprocess.run(cmd, cwd=cwd, check=True, text=True, capture_output=capture)
    return res.stdout.strip() if capture else ""


def require_main(remote: str) -> None:
    """Only main is ever published: gh-pages is force-replaced, so a branch would overwrite the live site."""
    _run("git", "fetch", "-q", remote, "main")
    head = _run("git", "rev-parse", "HEAD", capture=True)
    main = _run("git", "rev-parse", "FETCH_HEAD", capture=True)
    if head != main:
        raise SystemExit(f"refusing to publish: HEAD {head[:8]} is not {remote}/main {main[:8]}; "
                         "check out an up-to-date main first")


def preflight() -> str:
    """Run the site checks; return the commit the site is built from."""
    here = Path(__file__).resolve().parent
    _run(sys.executable, str(here / "generate_index.py"), "--check")
    _run(sys.executable, str(here / "check_site_links.py"))
    dirty = _run("git", "status", "--porcelain", "--", "reports", capture=True)
    if dirty:
        raise SystemExit(f"reports/ has uncommitted changes; commit them first:\n{dirty}")
    return _run("git", "rev-parse", "HEAD", capture=True)


def committed_files(sha: str) -> list[str]:
    """The reports/ files tracked at ``sha`` (never untracked or gitignored scratch)."""
    out = _run("git", "ls-tree", "-r", "--name-only", sha, "--", "reports", capture=True)
    return [line for line in out.splitlines() if line]


def export_committed(sha: str, dest: Path) -> None:
    """Write the committed bytes of reports/ at ``sha`` into ``dest`` (no working-tree files)."""
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "reports.tar"
        _run("git", "archive", "--format=tar", "-o", str(archive), sha, "reports")
        with tarfile.open(archive) as tar:
            tar.extractall(tmp, filter="data")
        shutil.copytree(Path(tmp) / "reports", dest)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--push", action="store_true", help="force-push the site to gh-pages (default: dry run)")
    ap.add_argument("--remote", default="origin")
    args = ap.parse_args()

    sha = preflight()
    files = committed_files(sha)
    print(f"site ready: {len(files)} committed files from reports/ at {sha[:8]}")
    if not args.push:
        print("dry run: re-run with --push to publish to gh-pages")
        return 0

    require_main(args.remote)
    url = _run("git", "remote", "get-url", args.remote, capture=True)
    with tempfile.TemporaryDirectory() as tmp:
        site = Path(tmp) / "site"
        export_committed(sha, site)
        (site / ".nojekyll").touch()
        _run("git", "init", "-q", "-b", "gh-pages", cwd=site)
        _run("git", "add", "-A", cwd=site)
        _run("git", "commit", "-q", "-m", f"Deploy EDA site from {sha}", cwd=site)
        _run("git", "push", "--force", url, "gh-pages", cwd=site)
    print(f"published to {args.remote}/gh-pages")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
