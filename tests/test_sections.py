import math
import threading

from wikicore.sections import SectionIndex, excerpt, units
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


def test_df_counts_heading_words_and_names():
    from wikicore.sections import B, K1
    notes = {"a": n("a", "## Apple\nbanana"), "b": n("b", "## Pear\napple")}
    hits = SectionIndex().search(notes, "apple", limit=10)
    n_units, avgdl = 2, 1.0  # both unit texts are one word long
    idf = math.log(1 + (n_units - 2 + 0.5) / (2 + 0.5))  # df=2: heading word + text
    score_a = idf * 2 * (K1 + 1) / (2 + K1 * (1 - B + B * 1 / avgdl))
    got = next(h["score"] for h in hits if h["slug"] == "a")
    assert abs(got - score_a) < 1e-9
    notes2 = {"x": n("x", "## S\ntext", title="Engine"), "y": n("y", "## S\ntext")}
    hits2 = SectionIndex().search(notes2, "engine", limit=10)
    idf2 = math.log(1 + (2 - 1 + 0.5) / (1 + 0.5))  # df=1: page name only
    score_x = idf2 * 0.3 * (K1 + 1) / (0.3 + K1 * (1 - B + B * 1 / 1))
    got2 = next(h["score"] for h in hits2 if h["slug"] == "x")
    assert abs(got2 - score_x) < 1e-9


def test_excerpt_short_text_unchanged():
    assert excerpt("abc def", {"abc": 1.0}) == ("abc def", False)


def test_excerpt_table_only_matching_rows_with_header_once():
    rows = ["| name | qty |", "|---|---|"] + [f"| item{i} | {i} |" for i in range(60)]
    rows[30] = "| needle | 30 |"
    rows[59] = "| needle two | 59 |"
    text = "\n".join(rows)
    got, trunc = excerpt(text, {"needle": 1.0}, max_chars=300)
    assert trunc and len(got) <= 300
    lines = got.splitlines()
    assert lines == ["| name | qty |", "|---|---|", "…", "| needle | 30 |", "…", "| needle two | 59 |"]


def test_excerpt_table_inside_callout():
    rows = ["> | a | b |", "> |---|---|", "> | plain | 1 |", "> | needle x | 2 |"]
    text = "\n".join(rows) + "\n" + "filler line " * 40
    got, trunc = excerpt(text, {"needle": 1.0}, max_chars=200)
    assert trunc and len(got) <= 200
    assert got.splitlines() == ["> | a | b |", "> |---|---|", "…", "> | needle x | 2 |"]


def test_excerpt_two_tables_each_get_own_header():
    text = "\n".join(["| h1 | x |", "|---|---|", "| needle one |", "sep text " * 30,
                      "| h2 | y |", "|---|---|", "| needle two |"])
    got, trunc = excerpt(text, {"needle": 1.0}, max_chars=200)
    assert trunc and len(got) <= 200
    lines = got.splitlines()
    assert lines.count("| h1 | x |") == 1 and lines.count("| h2 | y |") == 1
    assert "| needle one |" in lines and "| needle two |" in lines


def test_excerpt_very_long_single_line_window():
    text = "pad " * 900 + "NEEDLE here " + "tail " * 900
    got, trunc = excerpt(text, {"needle": 1.0}, max_chars=300)
    assert trunc and len(got) <= 300
    assert "needle here" in got.lower()
    assert got == text[text.lower().find("needle") - 149:text.lower().find("needle") - 149 + 299]


def test_excerpt_no_positive_items_returns_first_lines_that_fit():
    text = "alpha one\nalpha two\nbeta three\n" + "x" * 2000
    got, trunc = excerpt(text, {"zzz": 1.0}, max_chars=30)
    assert trunc and len(got) <= 30
    assert got == "alpha one\nalpha two"


def test_excerpt_never_empty_when_first_item_too_long_or_header_eats_space():
    got, trunc = excerpt("y" * 2000, {"zzz": 1.0}, max_chars=100)
    assert trunc and 0 < len(got) <= 100 and "y" in got
    row = "| " + "needle " * 100 + " |"
    text = "\n".join(["| head |", "|---|", row])
    got, trunc = excerpt(text, {"needle": 1.0}, max_chars=100)
    assert trunc and 0 < len(got) <= 100 and "needle" in got
    big = "| " + "h" * 200 + " |"
    got, trunc = excerpt("\n".join([big, "|---|", row]), {"needle": 1.0}, max_chars=100)
    assert trunc and 0 < len(got) <= 100 and "needle" in got and "h" * 200 not in got


def test_excerpt_drops_items_worth_less_than_a_quarter_of_the_best():
    text = ("alpha needle beta " + "p" * 100 + "\n" + "gamma common " + "q" * 100
            + "\n" + "z" * 600)
    got, trunc = excerpt(text, {"needle": 5.0, "common": 0.1}, max_chars=500)
    assert trunc and "needle" in got and "gamma" not in got


def test_excerpt_ellipsis_only_between_items_not_blank_lines():
    text = "needle one\n\n\nneedle two\n" + "filler " * 100
    got, trunc = excerpt(text, {"needle": 1.0}, max_chars=40)
    assert trunc and got.splitlines() == ["needle one", "needle two"]


def test_window_finds_machine_name_in_every_spelling():
    from wikicore.sections import _window
    for spelling in ("CT 1203", "ct-1203", "ct1203"):
        text = "pad pad pad " * 20 + spelling + " tail " * 20
        assert spelling in _window(text, {"ct1203": 3.0}, 30)


def test_excerpt_value_is_sum_of_distinct_query_words_and_fits():
    text = ("lonely needle line " * 40) + "\n" + ("needle alpha beta " * 40) + "\n" + "z" * 1600
    got, trunc = excerpt(text, {"needle": 1.0, "alpha": 1.0, "beta": 1.0}, max_chars=200)
    assert trunc and len(got) <= 200
    assert "needle alpha beta" in got  # the 2-word item outranks the 1-word one


def test_excerpt_fenced_block_is_one_item():
    text = "```\nneedle code\nmore code\n```" + "\nfill " * 500
    got, trunc = excerpt(text, {"needle": 1.0, "code": 1.0}, max_chars=200)
    assert trunc and len(got) <= 200
    assert got.splitlines()[:3] == ["```", "needle code", "more code"]


def test_search_results_carry_title_text_truncated_and_limits():
    notes = {"p": n("p", "## S\nneedle short text", title="Page T"),
             "q": n("q", "## S\n" + "word " * 400 + " needle", title="Page Q")}
    hits = SectionIndex().search(notes, "needle", limit=5)
    assert {h["slug"] for h in hits} == {"p", "q"}
    for h in hits:
        assert h["title"] == notes[h["slug"]].title
        assert isinstance(h["text"], str) and isinstance(h["truncated"], bool)
        assert len(h["text"]) <= 1500
    assert next(h["truncated"] for h in hits if h["slug"] == "q") is True


def test_search_total_text_within_6000_and_stops_under_200_left():
    long_line = "pad " * 1000 + "NEEDLE here"
    notes = {f"p{i}": n(f"p{i}", "## S\n" + long_line) for i in range(6)}
    hits = SectionIndex().search(notes, "needle", limit=6)
    assert sum(len(h["text"]) for h in hits) <= 6000
    assert len(hits) == 4  # 4 x 1499 leaves 4 chars < 200, so the 5th and 6th are not added
    assert all(h["truncated"] for h in hits)


def test_table_row_with_all_query_words_beats_short_section():
    rows = ["| item | note |", "|---|---|"] + [f"| r{i} | fill fill |" for i in range(60)]
    rows[30] = "| needle alpha | beta |"
    notes = {"long": n("long", "## Table\n" + "\n".join(rows)),
             "short": n("short", "## S\nneedle")}
    hits = SectionIndex().search(notes, "needle alpha beta")
    assert hits[0]["slug"] == "long" and hits[0]["section"] == "Table"


def test_spread_query_words_get_no_passage_advantage():
    from wikicore.sections import B, K1
    notes = {"s": n("s", "## S\nalpha pad\nbeta pad\ngamma pad\n" + "pad pad\n" * 5),
             "f": n("f", "## F\n" + "pad " * 60)}
    hits = SectionIndex().search(notes, "alpha", limit=10)
    # s is 16 words, below the 38-word average, so no passages are scored: the whole score stands
    idf = math.log(1 + (2 - 1 + 0.5) / (1 + 0.5))  # df=1
    score = idf * 1 * (K1 + 1) / (1 + K1 * (1 - B + B * 16 / 38))
    assert len(hits) == 1 and abs(hits[0]["score"] - score) < 1e-9


def test_machine_name_title_beats_single_body_mention():
    notes = {"ct": n("ct", "## Ops\n" + "note " * 30, title="CT 1203 wikicore"),
             "m1": n("m1", "## Misc\n" + "note " * 30 + "ct1203"),
             "m2": n("m2", "## Misc\n" + "filler " * 31 + "ct1203")}
    hits = SectionIndex().search(notes, "What runs on CT 1203?", limit=10)
    assert hits[0]["slug"] == "ct" and hits[0]["section"] == "Ops"


def test_cache_recounts_once_per_changed_page_with_passages():
    rows = ["| a | b |", "|---|---|"] + [f"| r{i} | x |" for i in range(40)]
    notes = {"a": n("a", "## Table\n" + "\n".join(rows)), "b": n("b", "## S\nneedle")}
    idx = SectionIndex()
    idx.search(notes, "needle")
    assert idx.recomputes == 2
    rows[5] = "| r5 | y |"
    notes["a"] = n("a", "## Table\n" + "\n".join(rows))
    idx.search(notes, "needle")
    assert idx.recomputes == 3


def test_stop_words_leave_query_and_rank_content_section():
    notes = {"u": n("u", "## Guide\nupdate hometools nightly"),
             "h": n("h", "## How we use it\nplain text")}
    hits = SectionIndex().search(notes, "How do I update hometools?")
    assert hits[0]["slug"] == "u" and hits[0]["section"] == "Guide"
    assert all(h["slug"] != "h" for h in hits)


def test_all_stop_words_query_searches_with_its_own_words():
    notes = {"w": n("w", "## What\nit works here")}
    hits = SectionIndex().search(notes, "What is it?")
    assert hits and hits[0]["slug"] == "w"


def test_stop_word_query_scores_match_plain_query():
    notes = {"u": n("u", "## Guide\nupdate hometools nightly"),
             "h": n("h", "## How we use it\nplain text")}
    a = SectionIndex().search(notes, "update hometools")
    b = SectionIndex().search(notes, "How do I update hometools?")
    assert [h["score"] for h in a] == [h["score"] for h in b]


def test_first_result_fill_adds_page_order_items_second_does_not():
    head = "first line one\nsecond line two\n"
    body = "\n".join(f"filler line {i} " + "x" * 20 for i in range(60))
    notes = {"a": n("a", "## Big\n" + head + body + "\nneedle at end"),
             "b": n("b", "## Small\n" + head + body + "\nneedle here too")}
    hits = SectionIndex().search(notes, "needle")
    assert len(hits) == 2
    assert hits[0]["truncated"] and "first line one" in hits[0]["text"] and "needle at end" in hits[0]["text"]
    assert "first line one" not in hits[1]["text"]
    assert all(len(h["text"]) <= 1500 for h in hits)
    assert sum(len(h["text"]) for h in hits) <= 6000