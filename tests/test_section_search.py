import os
import subprocess
from pathlib import Path

import pytest

from wikicore.config import Config
from wikicore.init_vault import init_vault
from wikicore.vault import VaultError
from wikicore.wiki import Wiki


@pytest.fixture
def wiki(vault_dir, tmp_path):
    return Wiki(Config(vault=vault_dir, state_dir=tmp_path / "state", git_push=True, dev_client="tester"))


def commit(vault_dir: Path, msg: str, when: str | None = None) -> None:
    """Commit everything; `when` pins author/committer date (ISO, +0000)."""
    env = {**os.environ} if when else None
    if when:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = when
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A"],
                   cwd=vault_dir, check=True, capture_output=True, env=env)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", msg],
                   cwd=vault_dir, check=True, capture_output=True, env=env)


PAGE = """---
type: concept
title: Racks
---

## Intro

racks hold the engines on the floor.

## Power

The power feed for rack-a runs through port 7.
"""


def test_no_view_given_behaves_exactly_as_pages_view(wiki, write_page):
    write_page("concepts", "racks", "type: concept\ntitle: Racks", PAGE.split("---", 2)[2].strip("\n"))
    wiki.vault.load()
    commit(wiki.git.root, "page")
    assert wiki.search("racks") == wiki.search("racks", view="pages")
    assert wiki.search("racks")["results"][0]["score"] > 0   # pages view keeps its score


def test_sections_result_fields_and_limit(wiki, write_page):
    for i in range(6):
        write_page("concepts", f"c{i}", f"type: concept\ntitle: C{i}", f"## S{i}\n\nneedle {i} text here.\n")
    wiki.vault.load()
    commit(wiki.git.root, "pages")
    res = wiki.search("needle", view="sections", limit=10)
    assert len(res["results"]) == 5                          # capped at 5
    assert all(set(r) == {"slug", "title", "section", "changed", "status", "truncated", "text"}
               for r in res["results"])


def test_section_edited_later_shows_the_newer_date(wiki, write_page):
    write_page("concepts", "racks", "type: concept\ntitle: Racks", PAGE.split("---", 2)[2].strip("\n"))
    commit(wiki.git.root, "first", "2020-01-01T12:00:00 +0000")
    (wiki.git.root / "concepts" / "racks.md").write_text(
        PAGE.replace("runs through port 7", "runs through port 9"), encoding="utf-8")
    commit(wiki.git.root, "second", "2020-06-01T12:00:00 +0000")
    wiki.vault.load()
    res = wiki.search("port 9", view="sections")["results"]
    assert [(r["section"], r["changed"]) for r in res] == [("Power", "2020-06-01")]
    res = wiki.search("engines", view="sections")["results"]
    assert [(r["section"], r["changed"]) for r in res] == [("Intro", "2020-01-01")]


def test_whitespace_only_change_keeps_old_date(wiki, write_page):
    write_page("concepts", "racks", "type: concept\ntitle: Racks", "## Power\n\nfeed port 7.\n")
    commit(wiki.git.root, "first", "2020-01-01T12:00:00 +0000")
    (wiki.git.root / "concepts" / "racks.md").write_text("## Power\n\nfeed   port 7.   \n", encoding="utf-8")
    commit(wiki.git.root, "spaces", "2020-06-01T12:00:00 +0000")
    wiki.vault.load()
    hit = wiki.search("port 7", view="sections")["results"][0]
    assert hit["changed"] == "2020-01-01"


def test_no_git_repo_falls_back_to_updated(tmp_path):
    d = init_vault(tmp_path / "nogs")
    p = d / "concepts" / "x.md"
    p.write_text("---\ntype: concept\ntitle: X\nupdated: 2020-05-05\n---\n\n## A\n\nalpha text.\n", encoding="utf-8")
    w = Wiki(Config(vault=d, state_dir=tmp_path / "state2", git_push=True, dev_client="tester"))
    w.vault.load()
    hit = w.search("alpha", view="sections")["results"][0]
    assert hit["changed"] == "2020-05-05"


def test_git_asked_once_for_two_searches(wiki, write_page, monkeypatch):
    write_page("concepts", "racks", "type: concept\ntitle: Racks", PAGE.split("---", 2)[2].strip("\n"))
    wiki.vault.load()
    commit(wiki.git.root, "page")
    calls = []
    real = wiki.git.line_dates

    def spy(path):
        calls.append(path)
        return real(path)

    monkeypatch.setattr(wiki.git, "line_dates", spy)
    wiki.search("rack", view="sections")
    first = len(calls)
    wiki.search("rack", view="sections")
    assert first >= 1
    assert len(calls) == first                                # cached per page body


def test_bad_view_raises(wiki, write_page):
    write_page("concepts", "racks", "type: concept\ntitle: Racks", PAGE.split("---", 2)[2].strip("\n"))
    wiki.vault.load()
    with pytest.raises(VaultError, match="view"):
        wiki.search("racks", view="snippets")


def test_every_result_can_be_fetched_with_get(wiki, write_page):
    write_page("concepts", "racks", "type: concept\ntitle: Racks", PAGE.split("---", 2)[2].strip("\n"))
    wiki.vault.load()
    commit(wiki.git.root, "page")
    hits = wiki.search("engines", view="sections")["results"]
    assert hits
    for h in hits:
        got = wiki.get(h["slug"], section=h["section"])
        assert got.get("section_found") is True