"""Worker job f8b91302: get(section/outline), machine-name search, and a hygiene check on tracked files."""

import subprocess
from pathlib import Path

import pytest

from wikicore.config import Config
from wikicore.search import index_terms, mentions, search, terms
from wikicore.vault import Vault, VaultError, find_section, section_outline
from wikicore.wiki import Wiki

BODY = ("Intro line above headings.\n\n"
        "## Parent\n\nParent text.\n\n"
        "### Child\n\nChild text.\n\n"
        "## Notes\n\nNote text.\n")


@pytest.fixture
def seeded(vault_dir, write_page):
    write_page("concepts", "big", "title: Big Page\naliases: [Big]", BODY)
    write_page("concepts", "dup", "title: Dup Page", "## Dup\n\nfirst dup\n\n## Dup\n\nsecond dup\n")
    write_page("concepts", "rack-a", "title: CT 1205 rack", "The ct 1205 rack is online. gpu 1 hosts it.")
    write_page("concepts", "rack-b", "title: CT1205 rack", "The ct1205 rack is online. GPU-1 hosts it.")
    write_page("concepts", "solo", "title: Solo", "Only CT here, nothing else.")
    write_page("concepts", "vm-x", "title: VM 7", "The vm-7 box runs jobs.")
    return vault_dir


@pytest.fixture
def wiki(seeded, tmp_path):
    return Wiki(Config(vault=seeded, state_dir=tmp_path / "state", git_push=False, dev_client="tester"))


@pytest.fixture
def vault(seeded):
    v = Vault(seeded)
    v.load()
    return v


# ── A: get(slug, section, outline) ─────────────────────────────────────────

def test_a1_plain_get_unchanged(wiki):
    g = wiki.get("big")
    assert g["found"] and g["body"] == BODY.strip() and g["backlinks"] == [] and "outline" not in g


def test_a2_outline_lists_every_heading_with_path_and_chars(wiki):
    g = wiki.get("big", outline=True)
    assert "body" not in g
    parent_chars = len("Parent text.\n\n### Child\n\nChild text.")
    assert g["outline"] == [{"section": "(top)", "level": 0, "chars": len("Intro line above headings.")},
                            {"section": "Parent", "level": 2, "chars": parent_chars},
                            {"section": "Parent > Child", "level": 3, "chars": len("Child text.")},
                            {"section": "Notes", "level": 2, "chars": len("Note text.")}]


def test_a3_section_accepts_heading_and_full_path_case_insensitive(wiki):
    for want in ("child", "PARENT > CHILD"):
        g = wiki.get("big", section=want)
        assert g["found"] and g["section_found"] and g["section"] == "Parent > Child"
        assert g["text"] == "Child text." and g["title"] == "Big Page" and g["type"] == "concept"
        assert "body" not in g and "backlinks" not in g
    t = wiki.get("big", section="(top)")
    assert t["section_found"] and t["section"] == "(top)" and t["text"] == "Intro line above headings."


def test_a4_unknown_section_lists_sections_and_duplicate_gives_choices(wiki):
    g = wiki.get("big", section="Nope")
    assert not g["section_found"] and "text" not in g
    assert g["sections"] == ["(top)", "Parent", "Parent > Child", "Notes"]
    d = wiki.get("dup", section="dup")
    assert not d["section_found"] and d["choices"] == ["Dup #1", "Dup #2"]


BODY_NEST_DUP = ("## A\n\ntop a text\n\n## B\n\nb text\n\n### A\n\nnested a text\n")
BODY_P_NOTES = "## P\n\np text\n\n### Notes\n\nnotes one\n\n### Notes\n\nnotes two\n"


def test_a7_full_name_hit_adds_other_matches_on_shared_heading_text():
    r = find_section(BODY_NEST_DUP, "A")
    assert r["section_found"] and r["section"] == "A" and r["text"] == "top a text"
    assert r["other_matches"] == ["B > A"]
    r = find_section(BODY_NEST_DUP, "B > A")
    assert r["section_found"] and r["section"] == "B > A" and r["text"] == "nested a text"
    assert r["other_matches"] == ["A"]


def test_a8_duplicate_headings_are_numbered_everywhere(wiki):
    g = wiki.get("dup", outline=True)
    assert [e["section"] for e in g["outline"]] == ["Dup #1", "Dup #2"]
    d = wiki.get("dup", section="Dup")
    assert not d["section_found"] and d["choices"] == ["Dup #1", "Dup #2"]
    r = wiki.get("dup", section="dup #2")
    assert r["section_found"] and r["section"] == "Dup #2" and r["text"] == "second dup"


def test_a9_duplicate_under_parent_numbers_only_last_part():
    r = find_section(BODY_P_NOTES, "P > Notes")
    assert not r["section_found"] and r["choices"] == ["P > Notes #1", "P > Notes #2"]
    names = [e["section"] for e in section_outline(BODY_P_NOTES)]
    assert names == ["P", "P > Notes #1", "P > Notes #2"]


def test_a10_every_outline_name_round_trips_to_same_chars():
    for body in (BODY, BODY_NEST_DUP, BODY_P_NOTES, "## Dup\n\nfirst dup\n\n## Dup\n\nsecond dup\n"):
        for e in section_outline(body):
            r = find_section(body, e["section"])
            assert r["section_found"] and r["section"] == e["section"]
            assert len(r["text"]) == e["chars"]


def test_a5_section_with_outline_raises_and_fenced_headings_never_count(wiki):
    with pytest.raises(VaultError):
        wiki.get("big", section="Notes", outline=True)
    body = "## Real\n\ntext\n\n```\n# Not a heading\n```\n\nmore\n"
    assert not find_section(body, "Not a heading")["section_found"]
    assert "Not a heading" not in [e["section"] for e in section_outline(body)]


def test_a6_tool_description_points_at_outline_and_section():
    from wikicore.server import DEFAULTS
    d = DEFAULTS["get"]
    assert "outline" in d and "section" in d and "long pages" in d


# ── B: machine names ───────────────────────────────────────────────────────

@pytest.mark.parametrize("query", ["CT1205", "CT 1205", "ct-1205", "ct_1205"])
def test_b1_all_spellings_find_the_same_pages(vault, query):
    assert {h["slug"] for h in search(vault, query)} == {"rack-a", "rack-b"}


def test_b1_vm_and_gpu_and_digits_kept(vault):
    assert search(vault, "vm 7")[0]["slug"] == "vm-x"
    assert search(vault, "vm-7")[0]["slug"] == "vm-x"
    assert {"rack-a", "rack-b"} == {h["slug"] for h in search(vault, "gpu 1")}  # digits kept, both spellings


def test_b2_joined_query_does_not_match_bare_prefix_page(vault):
    assert "solo" not in {h["slug"] for h in search(vault, "ct 1204")}
    assert "solo" in {h["slug"] for h in search(vault, "ct")}


def test_b3_digits_only_query_and_snippet_in_either_form(vault):
    assert "rack-a" in {h["slug"] for h in search(vault, "1205")}
    a = {h["slug"]: h for h in search(vault, "ct 1205")}
    b = {h["slug"]: h for h in search(vault, "ct1205")}
    assert "ct 1205 rack is online" in a["rack-a"]["snippet"]
    assert "ct1205 rack is online" in b["rack-b"]["snippet"]


def test_b4_mentions_still_works(vault):
    got = {m["slug"] for m in mentions(vault, "Check the CT 1205 rack and the vm-7 box.")}
    assert got == {"rack-a", "rack-b", "vm-x"}
    assert {m["slug"] for m in mentions(vault, "lunch with Ada")} == set()


# ── D: index_terms is terms() plus machine extras, snippets ignore spelling ─

def test_d1_index_terms_keeps_terms_and_adds_only_machine_forms():
    assert index_terms("wikicore restart notes") == terms("wikicore restart notes")
    assert index_terms("CT 1205").count("ct1205") == 1
    assert index_terms("ct-1205") == ["ct", "1205", "ct1205"]
    assert index_terms("ct_1205") == ["ct", "1205", "ct1205"]
    assert index_terms("CT1205") == ["ct1205", "ct", "1205"]


def test_d2_joined_page_found_by_digits_only_query(vault_dir, write_page):
    write_page("concepts", "joined", "title: Joined", "Rack ct1205 is online.")
    v = Vault(vault_dir)
    v.load()
    assert "joined" in {h["slug"] for h in search(v, "1205")}


@pytest.mark.parametrize("query", ["ct1204", "ct 1204"])
@pytest.mark.parametrize("spelling", ["CT 1204", "CT-1204", "CT_1204", "CT1204"])
def test_d3_snippet_matches_any_spelling(vault_dir, write_page, query, spelling):
    write_page("concepts", "sp", "title: Sp", f"Lead line.\n{spelling} needs a reboot.\n")
    v = Vault(vault_dir)
    v.load()
    hit = {h["slug"]: h for h in search(v, query)}
    assert hit["sp"]["snippet"] == f"{spelling} needs a reboot."


def test_d4_snippet_does_not_match_a_longer_machine_number(vault_dir, write_page):
    write_page("concepts", "longer", "title: Longer",
               "Only gpu10 is busy.\nThe gpu1 box is fine.\ngpu 10 also busy.\n")
    v = Vault(vault_dir)
    v.load()
    hit = {h["slug"]: h for h in search(v, "gpu1")}
    assert hit["longer"]["snippet"] == "The gpu1 box is fine."


# ── C: no secrets or state in git ──────────────────────────────────────────

def test_c_no_sensitive_files_tracked():
    root = Path(__file__).resolve().parents[1]
    tracked = subprocess.run(["git", "ls-files", "-z"], cwd=root, check=True,
                             capture_output=True, text=True).stdout.split("\0")
    bad = [f for f in tracked if f and f != ".deploy.env.example"
           and (Path(f).name.startswith(("tokens.json", "oauth.json"))
                or f.endswith(".env") or "state/" in f)]
    assert not bad, f"git tracks sensitive files: {bad}"