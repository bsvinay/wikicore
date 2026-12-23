"""Rank page sections for a query: BM25 over ##/### units of every note, with a per-page cache."""

from __future__ import annotations

import math
import threading

from wikicore.search import _words, index_terms, query_terms
from wikicore.vault import Note, _entries, _headings, links_in, slugify

HISTORY_HEADINGS = {"history", "log", "update log", "change history", "checkpoints"}
K1, B = 1.2, 0.75


def _is_history_heading(text: str) -> bool:
    t = text.strip().casefold()
    return t in HISTORY_HEADINGS or t.startswith("changes 20")


def _joined(words: list[str]) -> list[str]:
    return [a + b for a, b in zip(words, words[1:])]


def _page_status(note: Note) -> bool:
    return note.type == "digest" or str(note.meta.get("status") or "").casefold() == "done"


def units(note: Note) -> list[dict]:
    """One dict per unit: the text under each ##/### heading (up to the next ##/###, fences ignored),
    plus the text above the first one as "(top)". Units with no text are skipped."""
    lines = note.body.splitlines()
    heads = _headings(lines)
    splits = [(i, level, text) for i, level, text in heads if level in (2, 3)]
    sections = {e["line"]: e["section"] for e in _entries(note.body) if "line" in e}
    page_history = _page_status(note)

    out: list[dict] = []

    def push(section: str, start: int, end: int, path: list[str]) -> None:
        text = "\n".join(lines[start:end]).strip()
        if not text:
            return
        status = "history" if page_history or any(_is_history_heading(t) for t in path) else "current"
        out.append({"slug": note.slug, "section": section, "status": status, "text": text})

    if splits:
        push("(top)", 0, splits[0][0], [])
        paths: dict[int, list[str]] = {}
        stack: list[tuple[int, str]] = []
        for i, level, text in heads:
            while stack and stack[-1][0] >= level:
                stack.pop()
            paths[i] = [t for _, t in stack] + [text]
            stack.append((level, text))
        for idx, (i, _level, _text) in enumerate(splits):
            end = splits[idx + 1][0] if idx + 1 < len(splits) else len(lines)
            push(sections.get(i, _text), i + 1, end, paths[i])
    else:
        push("(top)", 0, len(lines), [])
    return out


def _name_words(note: Note) -> set[str]:
    words = _words(f"{note.title} {' '.join(note.aliases)}")
    return set(index_terms(f"{note.title} {' '.join(note.aliases)}")) | set(_joined(words))


class SectionIndex:
    """Cache of per-unit word counts; a page is only re-counted when its body, title, aliases, type
    or status changed. Safe for several threads to search at once."""

    def __init__(self) -> None:
        self._cache: dict[str, tuple[tuple, list[dict]]] = {}
        self._lock = threading.Lock()
        self.recomputes = 0

    def _page_units(self, note: Note) -> list[dict]:
        names = _name_words(note)
        out = []
        for order, u in enumerate(units(note)):
            tf: dict[str, int] = {}
            for w in index_terms(u["text"]):
                tf[w] = tf.get(w, 0) + 1
            out.append({"slug": u["slug"], "section": u["section"], "status": u["status"], "text": u["text"],
                        "tf": tf, "length": sum(tf.values()), "names": names, "unit_order": order,
                        "hw": set(index_terms(u["section"].split(" > ")[-1]))})
        return out

    def _snapshot(self, notes: dict[str, Note]) -> list[tuple[str, list[dict]]]:
        """Under the lock: refresh the cache for `notes`, drop gone pages, return (slug, units) in note order."""
        with self._lock:
            for slug in list(self._cache):
                if slug not in notes:
                    del self._cache[slug]
            snap: list[tuple[str, list[dict]]] = []
            for slug, note in notes.items():
                sig = (note.type, str(note.meta.get("status") or ""), note.title, tuple(note.aliases), note.body)
                hit = self._cache.get(slug)
                if hit is None or hit[0] != sig:
                    self.recomputes += 1
                    hit = (sig, self._page_units(note))
                    self._cache[slug] = hit
                snap.append((slug, hit[1]))
            return snap

    def search(self, notes: dict[str, Note], query: str, limit: int = 5,
               type: str | None = None, project: str | None = None) -> list[dict]:
        words = _words(query)
        qs = list(dict.fromkeys([*query_terms(query), *_joined(words)]))
        if not qs:
            return []
        proj = slugify(project) if project else None
        snap = self._snapshot(notes)
        pages = [(slug, us) for slug, us in snap
                 if (not type or notes[slug].type == type)
                 and (not proj or notes[slug].slug == proj or proj in links_in(notes[slug].meta.get("projects")))]
        all_units = [u for _, us in pages for u in us]
        if not all_units:
            return []
        n = len(all_units)
        avgdl = sum(u["length"] for u in all_units) / n or 1.0
        df = {q: sum(1 for u in all_units if u["tf"].get(q)) for q in qs}
        scored: list[tuple[float, str, int, int, dict]] = []
        for page_order, (slug, us) in enumerate(pages):
            for u in us:
                score = 0.0
                for q in qs:
                    t = u["tf"].get(q, 0)
                    tf = t + (2 if q in u["hw"] else 0) + (0.3 if q in u["names"] else 0)
                    if not tf:
                        continue
                    idf = math.log(1 + (n - df[q] + 0.5) / (df[q] + 0.5))
                    score += idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * u["length"] / avgdl))
                if not score:
                    continue
                if u["status"] == "history":
                    score *= 0.5
                scored.append((-score, slug, page_order, u["unit_order"], u))
        scored.sort(key=lambda s: (s[0], s[1], s[2], s[3]))
        out, per_page = [], {}
        for neg, slug, _, _, u in scored:
            if per_page.get(slug, 0) >= 2:
                continue
            per_page[slug] = per_page.get(slug, 0) + 1
            out.append({"slug": slug, "section": u["section"], "status": u["status"], "score": -neg})
            if len(out) >= limit:
                break
        return out