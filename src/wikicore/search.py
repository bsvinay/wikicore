"""Keyword search over the in-memory vault. No index, no embeddings: fine for thousands of notes."""

from __future__ import annotations

import re
import unicodedata

from wikicore.vault import Note, Vault, links_in, slugify

WORD = re.compile(r"\w+")
PREFIXES = ("ct", "vm", "gpu")
MACHINE_RE = re.compile(r"^(ct|vm|gpu)(\d+)$")


def _words(text: str) -> list[str]:
    t = unicodedata.normalize("NFKD", text).casefold()
    t = "".join(c for c in t if not unicodedata.combining(c))
    return WORD.findall(t.replace("_", " "))


def _join_machines(words: list[str]) -> list[str]:
    """Merge split machine names: `ct`, `1204` -> `ct1204` (digits kept as written)."""
    out, i = [], 0
    while i < len(words):
        if i + 1 < len(words) and words[i] in PREFIXES and words[i + 1].isdigit():
            out.append(words[i] + words[i + 1])
            i += 2
        else:
            out.append(words[i])
            i += 1
    return out


def terms(text: str) -> list[str]:
    return [w for w in _words(text) if len(w) > 1]


def index_terms(text: str) -> list[str]:
    """`terms(text)` unchanged, plus only the extra machine-name forms."""
    words = _words(text)
    extra, i = [], 0
    while i < len(words):
        if i + 1 < len(words) and words[i] in PREFIXES and words[i + 1].isdigit():
            extra.append(words[i] + words[i + 1])
            i += 2
            continue
        m = MACHINE_RE.match(words[i])
        if m:
            extra.extend([m.group(1), m.group(2)])
        i += 1
    return terms(text) + [w for w in extra if len(w) > 1]


def query_terms(text: str) -> list[str]:
    """Machine names in joined form only: `ct 1204` searches for `ct1204`, never for a bare `ct`."""
    return [w for w in _join_machines(_words(text)) if len(w) > 1]


def _snippet_re(q: str) -> "re.Pattern[str]":
    """A machine name matches however it was written; every other word is a plain substring."""
    m = MACHINE_RE.match(q)
    if not m:
        return re.compile(re.escape(q))
    return re.compile(rf"\b{m.group(1)}[\s_-]*{m.group(2)}(?!\d)")


def _snippet(n: Note, qs: list[str]) -> str:
    pats = [_snippet_re(q) for q in qs]
    for line in n.body.splitlines():
        low = line.lower()
        if any(p.search(low) for p in pats) and not line.startswith("#"):
            return line.strip()[:200]
    return n.summary()


def search(vault: Vault, query: str, type: str | None = None, project: str | None = None, limit: int = 10) -> list[dict]:
    qs = query_terms(query)
    if not qs:
        return []
    proj = slugify(project) if project else None
    hits = []
    for n in vault.notes.values():
        if type and n.type != type:
            continue
        if proj and n.slug != proj and proj not in links_in(n.meta.get("projects")):
            continue
        title = set(index_terms(f"{n.title} {n.slug}"))
        alias = set(index_terms(" ".join(n.aliases)))
        meta = set(index_terms(" ".join(str(v) for k, v in n.meta.items() if k not in ("title", "aliases"))))
        body = index_terms(n.body)
        words = title | alias | meta | set(body)
        score = matched = 0
        for q in qs:
            s = 5 * (q in title) + 4 * (q in alias) + 2 * (q in meta) + min(body.count(q), 5)
            if not s and any(w.startswith(q) for w in words):
                s = 1
            matched += bool(s)
            score += s
        if not matched:
            continue
        if matched == len(qs):
            score *= 2
        hits.append({"slug": n.slug, "type": n.type, "title": n.title, "score": score, "snippet": _snippet(n, qs)})
    hits.sort(key=lambda h: (-h["score"], h["title"].lower()))
    return hits[:limit]


def mentions(vault: Vault, text: str, limit: int = 15) -> list[dict]:
    """Existing pages whose title or alias appears in `text` (names of 2+ characters)."""
    hay = f" {' '.join(query_terms(text))} "
    out = []
    for n in vault.notes.values():
        if n.type == "source":
            continue
        names = {" ".join(query_terms(x)) for x in (n.title, n.slug, *n.aliases)}
        if any(len(name) >= 2 and f" {name} " in hay for name in names):
            out.append({"slug": n.slug, "type": n.type, "title": n.title})
    return out[:limit]
