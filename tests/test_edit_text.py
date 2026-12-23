import threading

import pytest

from conftest import git
from wikicore.config import Config
from wikicore.vault import VaultError
from wikicore.wiki import Wiki

BODY = """Intro line one.

## Status

Status is green today.

## Notes

- alpha item
- beta item

Bye line.
"""


@pytest.fixture
def wiki(vault_dir, tmp_path):
    return Wiki(Config(vault=vault_dir, state_dir=tmp_path / "state", git_push=True, dev_client="tester"))


@pytest.fixture
def page(wiki, vault_dir):
    wiki.file("person", "Ada Lovelace", "tester", body=BODY)
    return vault_dir / "people" / "ada-lovelace.md"


def test_edit_text_replaces_passage(page, vault_dir, wiki):
    before = page.read_bytes()
    r = wiki.edit_text("ada-lovelace", "tester", "Status is green today.", "Status is amber today.")
    assert r["updated"] is True and r["slug"] == "ada-lovelace"
    assert r["section"] == "Status" and r["warnings"] == []
    after = page.read_bytes()
    assert after == before.replace("Status is green today.".encode(), "Status is amber today.".encode())
    assert wiki.vault.get("ada-lovelace").body.strip() == BODY.strip().replace("green", "amber")
    assert "edit_text: ada-lovelace" in git(vault_dir, "log", "-1", "--format=%s")


def test_edit_text_context_text(page, wiki):
    r = wiki.edit_text("ada-lovelace", "tester", "- alpha item", "- alpha item (fixed)")
    lines = r["text"].splitlines()
    assert "- alpha item (fixed)" in lines
    assert lines.index("- alpha item (fixed)") >= 1          # one line before
    assert "- beta item" in lines                             # one line after
    assert len(r["text"]) <= 400


def test_edit_text_empty_new_removes(wiki, vault_dir, page):
    before = page.read_bytes()
    wiki.edit_text("ada-lovelace", "tester", "- alpha item\n", "")
    assert page.read_bytes() == before.replace(b"- alpha item\n", b"")


def test_edit_text_exact_match_only(wiki, vault_dir, page):
    before = page.read_bytes()
    for old in ("status is green today.", "Status  is green today.", " status is green today. "):
        with pytest.raises(VaultError, match="not found"):
            wiki.edit_text("ada-lovelace", "tester", old, "x")
    assert page.read_bytes() == before


def test_edit_text_refuses_empty_old_and_same(wiki, vault_dir, page):
    log_before = (vault_dir / "log.md").read_text(encoding="utf-8")
    head_before = git(vault_dir, "rev-parse", "HEAD")
    with pytest.raises(VaultError, match="empty"):
        wiki.edit_text("ada-lovelace", "tester", "", "x")
    with pytest.raises(VaultError, match="equals"):
        wiki.edit_text("ada-lovelace", "tester", "Status is green today.", "Status is green today.")
    assert (vault_dir / "log.md").read_text(encoding="utf-8") == log_before
    assert git(vault_dir, "rev-parse", "HEAD") == head_before


def test_edit_text_multiple_occurrences_names_sections(wiki, vault_dir, page):
    wiki.update("ada-lovelace", "tester", section="Notes", content="dup dup here")
    wiki.update("ada-lovelace", "tester", section="Status", content="dup dup there")
    before = page.read_bytes()
    with pytest.raises(VaultError) as e:
        wiki.edit_text("ada-lovelace", "tester", "dup dup", "x")
    msg = str(e.value)
    assert "2 times" in msg and "Notes" in msg and "Status" in msg and "section=" in msg
    assert page.read_bytes() == before


def test_edit_text_section_limits_search(wiki, vault_dir, page):
    wiki.update("ada-lovelace", "tester", section="Status", content="green again here")
    before = page.read_bytes()
    with pytest.raises(VaultError, match="not found"):
        wiki.edit_text("ada-lovelace", "tester", "green", "x", section="Notes")   # only in Status
    assert page.read_bytes() == before


def test_edit_text_section_pick_one(wiki, vault_dir, page):
    wiki.update("ada-lovelace", "tester", section="Notes", content="item item x")
    before = page.read_bytes()
    with pytest.raises(VaultError, match="times"):
        wiki.edit_text("ada-lovelace", "tester", "item", "x")          # ambiguous page-wide
    r = wiki.edit_text("ada-lovelace", "tester", "item item", "x", section="Notes")
    assert r["section"].startswith("Notes")
    assert page.read_bytes() != before


def test_edit_text_unknown_and_ambiguous_section(wiki, vault_dir, page):
    with pytest.raises(VaultError) as e:
        wiki.edit_text("ada-lovelace", "tester", "green", "x", section="Nope")
    assert "Status" in str(e.value) and "Notes" in str(e.value)
    wiki.update("ada-lovelace", "tester", section="Extra", content="y")
    with pytest.raises(VaultError, match="unclear or unknown"):
        wiki.edit_text("ada-lovelace", "tester", "y", "z", section="E")


def test_edit_text_refuses_unknown_source_broken(wiki, vault_dir, page):
    with pytest.raises(VaultError, match="no page"):
        wiki.edit_text("nobody", "tester", "a", "b")
    s = wiki.save_source("Status is green today.", "note", "tester", title="S")
    with pytest.raises(VaultError, match="verbatim"):
        wiki.edit_text(s["source_id"], "tester", "green", "x")
    p = vault_dir / "people" / "ada-lovelace.md"
    p.write_text("---\ntitle: Ada\naliases: [Ada\n---\n\nStatus is green today.\n", encoding="utf-8")
    wiki.vault.load()
    before = p.read_bytes()
    with pytest.raises(VaultError, match="frontmatter"):
        wiki.edit_text("ada-lovelace", "tester", "green", "x")
    assert p.read_bytes() == before


def test_edit_text_cannot_touch_frontmatter(wiki, vault_dir, page):
    with pytest.raises(VaultError, match="not found"):
        wiki.edit_text("ada-lovelace", "tester", "Ada Lovelace", "Grace Hopper")   # title lives in frontmatter
    assert wiki.vault.get("ada-lovelace").meta["title"] == "Ada Lovelace"


def test_edit_text_two_threads_both_survive(wiki, vault_dir, page):
    n_before = int(git(vault_dir, "rev-list", "--count", "HEAD"))
    errors = []

    def edit(old, new):
        try:
            wiki.edit_text("ada-lovelace", "tester", old, new)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=edit, args=("- alpha item", "- ALPHA")),
               threading.Thread(target=edit, args=("- beta item", "- BETA"))]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    body = wiki.vault.get("ada-lovelace").body
    assert "- ALPHA" in body and "- BETA" in body and "- alpha item" not in body and "- beta item" not in body
    assert int(git(vault_dir, "rev-list", "--count", "HEAD")) == n_before + 2   # one commit per edit


NESTED_BODY = """## Setup

Plain setup text.

### Areas

Area alpha marker.

### A

Shared token here.

### B

Shared token again.
"""


@pytest.fixture
def nested(wiki, vault_dir, write_page):
    write_page("people", "nested-page", "title: Nested Page", NESTED_BODY)
    wiki.vault.load()
    return "nested-page"


def test_edit_text_innermost_section(wiki, nested):
    r = wiki.edit_text(nested, "tester", "Area alpha marker", "Area beta marker")
    assert r["section"] == "Setup > Areas"


def test_edit_text_ambiguous_lists_both_inner_sections(wiki, nested):
    with pytest.raises(VaultError) as e:
        wiki.edit_text(nested, "tester", "Shared token", "x")
    assert "Setup > A, Setup > B" in str(e.value)
    r = wiki.edit_text(nested, "tester", "Shared token", "x", section="Setup > A")
    assert r["section"] == "Setup > A"


def test_edit_text_section_directly_under_heading(wiki, nested):
    r = wiki.edit_text(nested, "tester", "Plain setup text", "Plain setup text!")
    assert r["section"] == "Setup"


def test_changed_date_invalid_slug_name_uses_updated(wiki, vault_dir, write_page):
    write_page("people", "Ada Lovelace", "title: Ada Lovelace\nupdated: 2020-01-01", BODY)
    wiki.vault.load()
    r = wiki.search("green", view="sections", limit=5)
    hit = next(x for x in r["results"] if x["slug"] == "Ada Lovelace")
    assert hit["changed"] == "2020-01-01"