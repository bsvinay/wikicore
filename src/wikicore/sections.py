"""Rank page sections for a query: BM25 over ##/### units of every note, with a per-page cache."""

from __future__ import annotations

import math
import re
import threading

from wikicore.search import MACHINE_RE, _snippet_re, _words, index_terms, query_terms
from wikicore.vault import Note, _entries, _headings, links_in, slugify

HISTORY_HEADINGS = {"history", "log", "update log", "change history", "checkpoints"}
K1, B = 1.2, 0.75
STOP = frozenset("a an and are can did do does for from get gets go goes how i if in is it its may me my of on or that the this to use was we what when where which who why will with you your".split())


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
        out.append({"slug": note.slug, "section": section, "status": status, "text": text,
                    "start": start, "end": end - 1})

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


FENCE = re.compile(r"^\s*(```|~~~)")
SEP_CELL = re.compile(r"\s*:?-+:?\s*")


def _bare(line: str) -> str:
    """A line without any leading Obsidian callout marks (" > ", ">> ")."""
    s = line.lstrip()
    while s.startswith(">"):
        s = s[1:].lstrip()
    return s


def _sep_row(line: str) -> bool:
    s = _bare(line).strip()
    return s.startswith("|") and bool(s.strip("|")) and all(SEP_CELL.fullmatch(c) for c in s.strip("|").split("|"))


def _items(text: str) -> list[dict]:
    """Split text into items: table rows, fenced code blocks, and other non-empty lines."""
    lines = text.splitlines()
    out: list[dict] = []
    i = 0
    while i < len(lines):
        bare = _bare(lines[i])
        if not bare.strip():
            i += 1
            continue
        if FENCE.match(bare):
            j = i + 1
            while j < len(lines) and not FENCE.match(_bare(lines[j])):
                j += 1
            j = min(j + 1, len(lines))
            out.append({"lines": lines[i:j], "start": i, "end": j - 1, "table": -1})
            i = j
        else:
            out.append({"lines": [lines[i]], "start": i, "end": i, "table": -2 if bare.lstrip().startswith("|") else -1})
            i += 1
    tid = 0
    for idx, it in enumerate(out):
        if it["table"] == -2:
            if idx and out[idx - 1]["table"] >= 0:
                it["table"] = out[idx - 1]["table"]
            else:
                it["table"] = tid
                tid += 1
    return out


def _window(text: str, weights: dict[str, float], max_chars: int) -> str:
    """A slice of at most max_chars centred on the first query word in text."""
    low = text.lower()
    pos = -1
    for q in weights:
        if not q:
            continue
        m = _snippet_re(q).search(low)
        if m and (pos < 0 or m.start() < pos):
            pos = m.start()
    if pos < 0:
        return text[:max_chars]
    start = max(0, min(pos - max(1, max_chars) // 2, max(0, len(text) - max_chars)))
    return text[start:start + max_chars]


def excerpt(text: str, weights: dict[str, float], max_chars: int = 1500, fill: bool = False) -> tuple[str, bool]:
    """Short, useful text from a long one: the most query-relevant items, at most max_chars.
    With fill, leftover room goes to the section's other items in page order."""
    if len(text) <= max_chars:
        return text, False
    items = _items(text)
    parts: dict[int, list[int]] = {}
    for idx, it in enumerate(items):
        if it["table"] >= 0:
            parts.setdefault(it["table"], []).append(idx)
    heads = {t: (idxs[0], idxs[1] if len(idxs) > 1 and _sep_row(items[idxs[1]]["lines"][0]) else None)
             for t, idxs in parts.items()}

    def cost(it: dict) -> int:
        return sum(len(l) + 1 for l in it["lines"])

    value = [sum(weights[w] for w in set(index_terms("\n".join(it["lines"]))) if w in weights) for it in items]
    chosen: list[int] = []
    used = 0
    positives = sorted((i for i in range(len(items)) if value[i] > 0), key=lambda i: (-value[i], i))
    if positives:
        cut = 0.25 * value[positives[0]]
        positives = [i for i in positives if value[i] >= cut]
        for idx in positives:
            it = items[idx]
            joined = "\n".join(it["lines"])
            if len(joined) > max_chars:
                it["lines"] = [_window(joined, weights, max(1, max_chars - 1))]
            extra = 0
            t = it["table"]
            if t >= 0:
                for j in heads[t]:
                    if j is not None and j != idx and j not in chosen:
                        extra += cost(items[j])
            if used + cost(it) + extra + (3 if chosen else 0) <= max_chars:
                chosen.append(idx)
                used += cost(it)
                if t >= 0:
                    for j in heads[t]:
                        if j is not None and j != idx and j not in chosen:
                            chosen.append(j)
                            used += cost(items[j])
        if not chosen:
            idx = positives[0]
            it = items[idx]
            t = it["table"]
            hj = [j for j in heads[t] if j is not None and j != idx] if t >= 0 else []
            room = max_chars - sum(cost(items[j]) for j in hj)
            if t >= 0 and room >= 40:
                it["lines"] = [_window("\n".join(it["lines"]), weights, room)]
                chosen.append(idx)
                chosen.extend(hj)
            else:
                it["lines"] = [_window("\n".join(it["lines"]), weights, max(1, max_chars - 1))]
                chosen.append(idx)
    else:
        for idx, it in enumerate(items):
            if used + cost(it) > max_chars:
                if not chosen and idx == 0:
                    it["lines"] = [_window("\n".join(it["lines"]), weights, max(1, max_chars - 1))]
                    chosen.append(0)
                break
            chosen.append(idx)
            used += cost(it)
    if fill:
        cur = set(chosen)
        sel = sorted(cur)
        for idx, it in enumerate(items):
            if idx in cur:
                continue
            trial = sorted(sel + [idx])
            total, prev = 0, None
            for i in trial:
                if prev is not None and i > prev + 1:
                    total += 2
                total += sum(len(l) + 1 for l in items[i]["lines"])
                prev = i
            if total - 1 <= max_chars:
                sel, cur = trial, cur | {idx}
        chosen = sel
    out: list[str] = []
    prev: int | None = None
    for idx in sorted(chosen):
        if prev is not None and idx > prev + 1:
            out.append("…")
        out.extend(items[idx]["lines"])
        prev = idx
    result = "\n".join(out)
    return (result[:max_chars] if len(result) > max_chars else result), True


def _name_words(note: Note) -> set[str]:
    words = _words(f"{note.title} {' '.join(note.aliases)}")
    return set(index_terms(f"{note.title} {' '.join(note.aliases)}")) | set(_joined(words))


def _bm25(tf: dict[str, int], length: float, hw: set[str], names: set[str],
          qs: list[str], idf: dict[str, float], avgdl: float) -> float:
    score = 0.0
    for q in qs:
        t = tf.get(q, 0)
        tfq = t + (2 if q in hw else 0) + (1.5 if q in names and MACHINE_RE.match(q) else 0.3 if q in names else 0)
        if not tfq:
            continue
        score += idf[q] * tfq * (K1 + 1) / (tfq + K1 * (1 - B + B * length / avgdl))
    return score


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
            passages = []
            for it in _items(u["text"]):
                ptf: dict[str, int] = {}
                for w in index_terms("\n".join(it["lines"])):
                    ptf[w] = ptf.get(w, 0) + 1
                passages.append((ptf, sum(ptf.values())))
            out.append({"slug": u["slug"], "section": u["section"], "status": u["status"], "text": u["text"],
                        "start": u["start"], "end": u["end"],
                        "tf": tf, "length": sum(tf.values()), "names": names, "unit_order": order,
                        "hw": set(index_terms(u["section"].split(" > ")[-1])), "passages": passages})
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
        kept = [w for w in _words(query) if w not in STOP]
        base = " ".join(kept) if kept else query
        qs = list(dict.fromkeys([*query_terms(base), *_joined(_words(base))]))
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
        df = {q: sum(1 for u in all_units if u["tf"].get(q) or q in u["hw"] or q in u["names"]) for q in qs}
        idf = {q: math.log(1 + (n - df[q] + 0.5) / (df[q] + 0.5)) for q in qs}
        scored: list[tuple[float, str, int, int, dict]] = []
        for page_order, (slug, us) in enumerate(pages):
            for u in us:
                score = _bm25(u["tf"], u["length"], u["hw"], u["names"], qs, idf, avgdl)
                if u["length"] > avgdl:
                    for ptf, plen in u["passages"]:
                        p = _bm25(ptf, max(plen, avgdl / 2), u["hw"], u["names"], qs, idf, avgdl)
                        if p > score:
                            score = p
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
            out.append({"slug": slug, "section": u["section"], "status": u["status"], "score": -neg, "unit": u})
            if len(out) >= limit:
                break
        weights = {q: math.log(1 + (n - df[q] + 0.5) / (df[q] + 0.5)) for q in qs}
        budget, final = 6000, []
        for i, r in enumerate(out):
            if budget < 200:
                break
            u = r.pop("unit")
            text, truncated = excerpt(u["text"], weights, min(1500, budget), fill=i == 0)
            r.update({"title": notes[r["slug"]].title, "text": text, "truncated": truncated,
                      "start": u["start"], "end": u["end"]})
            budget -= len(text)
            final.append(r)
        return final