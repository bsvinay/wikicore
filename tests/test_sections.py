import threading

from wikicore.sections import SectionIndex, units
from wikicore.vault import Note, section_outline


def n(slug, body, type="note", title=None, aliases=None, status=None, projects=None):
    meta = {"type": type}
    if title:
        meta["title"] = title
    if aliases:
        meta["aliases"] = aliases
    if status:
        meta["status"] = status
    if projects:
        meta["projects"] = projects
    return Note(slug=slug, type=type, meta=meta, body=body)


def test_units_split_on_two_and_three_only():
    note = n("p", "top text\n## A\nalpha\n### B\nbeta\n#### C\ncharlie\n## D\ndelta")
    got = [(u["section"], u["text"]) for u in units(note)]
    assert got == [("(top)", "top text"), ("A", "alpha"), ("A > B", "beta\n#### C\ncharlie"), ("D", "delta")]


def test_units_ignore_headings_inside_code_blocks():
    note = n("p", "## A\n```\n# fake\n### also fake\n```\nreal\n## B\nnext")
    got = [(u["section"], u["text"]) for u in units(note)]
    assert got == [("A", "```\n# fake\n### also fake\n```\nreal"), ("B", "next")]


def test_units_skip_empty_and_match_outline_names():
    body = "top\n## Notes\none\n### Sub\ntwo\n## Notes\nthree"
    note = n("p", body)
    assert [u["section"] for u in units(note)] == ["(top)", "Notes #1", "Notes > Sub", "Notes #2"]
    outline = [e["section"] for e in section_outline(body) if e["chars"] > 0 and e["level"] in (0, 2, 3)]
    assert outline == [u["section"] for u in units(note)]


def test_units_no_headings_is_top():
    assert [(u["section"], u["text"]) for u in units(n("p", "just text"))] == [("(top)", "just text")]


def test_status_rules():
    note = n("p", "## History\nold\n## Log\nold\n## Update log\nold\n## Change history\nold\n## Checkpoints\nold\n"
                  "## Changes 2024\nold\n## Now\ncurrent")
    got = {u["section"]: u["status"] for u in units(note)}
    assert all(got[s] == "history" for s in ("History", "Log", "Update log", "Change history", "Checkpoints",
                                              "Changes 2024"))
    assert got["Now"] == "current"
    assert {u["status"] for u in units(n("p", "## history\nold"))} == {"history"}
    assert {u["status"] for u in units(n("p", "## Now\nx", type="digest"))} == {"history"}
    assert {u["status"] for u in units(n("p", "## Now\nx", status="done"))} == {"history"}


def test_status_uses_heading_path():
    note = n("p", "## Ops\n### Log\nold\n### Deploy\nfresh")
    got = {u["section"]: u["status"] for u in units(note)}
    assert got["Ops > Log"] == "history" and got["Ops > Deploy"] == "current"


def test_short_section_beats_long_repetition():
    notes = {"a": n("a", "## Animals\nzebra"),
             "b": n("b", "## Stuff\nzebra " + "common " * 60)}
    hits = SectionIndex().search(notes, "zebra")
    assert hits[0]["slug"] == "a" and len(hits) == 2


def test_ct1203_query_ranks_titled_page_first():
    notes = {"ct": n("ct", "## Runs\nnginx and postgres on ct1203", title="CT 1203 wikicore")}
    for i in range(3):
        notes[f"l{i}"] = n(f"l{i}", "## Misc\n" + "what runs on " * 30)
    hits = SectionIndex().search(notes, "What runs on CT 1203?")
    assert hits[0]["slug"] == "ct" and hits[0]["section"] == "Runs"


def test_heading_words_count_extra():
    notes = {"x": n("x", "## Engine\nwater"), "y": n("y", "## Parts\nengine")}
    hits = SectionIndex().search(notes, "engine")
    assert hits[0]["slug"] == "x"


def test_title_and_aliases_join_and_bonus():
    notes = {"rw": n("rw", "## Notes\nsensor", title="Room watch"), "kit": n("kit", "## Notes\nsensor", title="Kitchen")}
    hits = SectionIndex().search(notes, "roomwatch")
    assert hits[0]["slug"] == "rw" and "kit" not in [h["slug"] for h in hits]
    hits = SectionIndex().search(notes, "room watch")
    assert hits[0]["slug"] == "rw"


def test_history_units_score_half():
    notes = {"h": n("h", "## Notes\nengine engine engine engine", type="digest"),
             "c": n("c", "## Notes\nengine")}
    hits = SectionIndex().search(notes, "engine")
    assert hits[0]["slug"] == "c"
    assert next(h["score"] for h in hits if h["slug"] == "h") < next(h["score"] for h in hits if h["slug"] == "c")


def test_at_most_two_units_per_page_and_tie_order():
    notes = {"z": n("z", "## One\nengine\n## Two\nengine\n## Three\nengine"),
             "a": n("a", "## One\nengine")}
    hits = SectionIndex().search(notes, "engine", limit=10)
    assert [h["slug"] for h in hits] == ["a", "z", "z"]
    assert [h["section"] for h in hits[1:]] == ["One", "Two"]


def test_type_and_project_filters():
    notes = {"p1": n("p1", "## S\nengine", type="person", projects=["[[proj-x]]"]),
             "p2": n("p2", "## S\nengine", type="person"),
             "p3": n("p3", "## S\nengine", type="project")}
    idx = SectionIndex()
    assert {h["slug"] for h in idx.search(notes, "engine", type="person")} == {"p1", "p2"}
    assert {h["slug"] for h in idx.search(notes, "engine", project="proj-x")} == {"p1"}
    assert {h["slug"] for h in idx.search(notes, "engine", project="p3")} == {"p3"}
    assert idx.search(notes, "engine", type="project", project="proj-x") == []


def test_empty_query_returns_nothing():
    assert SectionIndex().search({"a": n("a", "## S\nx")}, "??") == []


def test_cache_recounts_only_changed_pages_and_drops_gone():
    notes = {"a": n("a", "## S\nalpha"), "b": n("b", "## S\nbeta"), "c": n("c", "## S\ngamma"), "d": n("d", "## S\ndelta")}
    idx = SectionIndex()
    idx.search(notes, "alpha")
    assert idx.recomputes == 4
    notes["a"] = n("a", "## S\nalpha changed")
    idx.search(notes, "alpha")
    assert idx.recomputes == 5
    notes["b"] = n("b", "## S\nbeta", title="Renamed")
    idx.search(notes, "beta")
    assert idx.recomputes == 6
    del notes["c"]
    idx.search(notes, "delta")
    assert idx.recomputes == 6 and "c" not in idx._cache


def test_safe_for_concurrent_searches():
    notes = {"a": n("a", "## S\nengine room watch"), "b": n("b", "## S\nengine", title="Room watch")}
    idx = SectionIndex()
    expected = idx.search(notes, "engine room")
    results = []
    lock = threading.Lock()

    def run():
        got = idx.search(notes, "engine room")
        with lock:
            results.append(got)

    threads = [threading.Thread(target=run) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results and all(r == expected for r in results)