"""Three-way merge of page content: the text the agent worked from (base), the text the reviewer
approved (proposed) and the text on the site now (live).

Blocks are compared first, then sentences inside a block both sides changed. Two changes merge on
their own only when an untouched sentence or block stands between them; anything closer is a conflict
for a person. web/rules.js has the same rules, and tests/test_parity.py keeps the two equal.
"""
import re

BLOCK = re.compile(r"(</(?:p|h[1-6]|figure|ul|ol|blockquote|table|pre)>)", re.I)
SENTENCE = re.compile(r".*?[.!?][\"”')]*(?:[ \n\t\r]+|(?=<)|\Z)|.+\Z", re.S)
WORD = re.compile(r"[^ \n\t\r<>]+")
MAX_CELLS = 4_000_000


def blocks(html):
    parts = BLOCK.split(html)
    out = [a + b for a, b in zip(parts[::2], parts[1::2] + [""])]
    return [b for b in out if b]


def sentences(block):
    return [s for s in SENTENCE.findall(block) if s]


def words(html):
    return WORD.findall(re.sub(r"<[^>]*>", " ", html))


def lcs(a, b):
    """Pairs (i, j) of equal entries, in order. Beyond MAX_CELLS only the common ends are matched."""
    pre = 0
    while pre < len(a) and pre < len(b) and a[pre] == b[pre]:
        pre += 1
    suf = 0
    while suf < len(a) - pre and suf < len(b) - pre and a[-1 - suf] == b[-1 - suf]:
        suf += 1
    n, m = len(a) - pre - suf, len(b) - pre - suf
    pairs = [(i, i) for i in range(pre)]
    if n and m and n * m <= MAX_CELLS:
        x, y = a[pre:pre + n], b[pre:pre + m]
        dp = [[0] * (m + 1) for _ in range(n + 1)]
        for i in range(n - 1, -1, -1):
            row, below = dp[i], dp[i + 1]
            for j in range(m - 1, -1, -1):
                row[j] = below[j + 1] + 1 if x[i] == y[j] else max(below[j], row[j + 1])
        i = j = 0
        while i < n and j < m:
            if x[i] == y[j]:
                pairs.append((pre + i, pre + j))
                i, j = i + 1, j + 1
            elif dp[i][j + 1] >= dp[i + 1][j]:
                j += 1
            else:
                i += 1
    return pairs + [(len(a) - suf + k, len(b) - suf + k) for k in range(suf)]


def rewrite(before, after):
    """How much of the text an edit changes, in percent of the longer version's words."""
    a, b = words(before), words(after)
    n = max(len(a), len(b))
    return (200 * (n - len(lcs(a, b))) + n) // (2 * n) if n else 0


def _chunks(base, prop, live):
    """Runs of (base, proposed, live) entries: stable ones are equal in all three."""
    p, q = dict(lcs(base, prop)), dict(lcs(base, live))
    i = j = k = 0
    for x in range(len(base)):
        if x in p and x in q:
            if (i, j, k) != (x, p[x], q[x]):
                yield False, base[i:x], prop[j:p[x]], live[k:q[x]]
            yield True, [base[x]], [base[x]], [base[x]]
            i, j, k = x + 1, p[x] + 1, q[x] + 1
    if i < len(base) or j < len(prop) or k < len(live):
        yield False, base[i:], prop[j:], live[k:]


def _classify(stable, b, p, t):
    if stable or (p == b and t == b):
        return {"k": "same", "t": "".join(b)}
    base = "".join(b)
    if t == b:
        return {"k": "proposed", "b": base, "t": "".join(p)}
    if p == b:
        return {"k": "live", "b": base, "t": "".join(t)}
    if p == t:
        return {"k": "agreed", "b": base, "t": "".join(p)}
    return {"k": "conflict", "b": base, "proposed": "".join(p), "live": "".join(t)}


def merge(base, proposed, live):
    """Segments of the merged page, in order. Conflicts are numbered from 0."""
    out = []

    def add(seg):
        if seg["k"] == "same" and out and out[-1]["k"] == "same":
            out[-1]["t"] += seg["t"]
        else:
            out.append(seg)

    for stable, b, p, t in _chunks(blocks(base), blocks(proposed), blocks(live)):
        seg = _classify(stable, b, p, t)
        if seg["k"] != "conflict" or not len(b) == len(p) == len(t):
            add(seg)
            continue
        for bb, pp, tt in zip(b, p, t):  # the same blocks, changed by both: look inside
            for st, sb, sp, sl in _chunks(sentences(bb), sentences(pp), sentences(tt)):
                add(_classify(st, sb, sp, sl))
    for n, seg in enumerate(s for s in out if s["k"] == "conflict"):
        seg["n"] = n
    return out


def conflicts(segments):
    return [s for s in segments if s["k"] == "conflict"]


def resolve(segments, choices):
    """The merged text. choices: conflict number -> "live", "proposed", "both" or {"text": ...}."""
    out = []
    for s in segments:
        if s["k"] != "conflict":
            out.append(s["t"])
            continue
        c = choices.get(s["n"], choices.get(str(s["n"])))
        if c in ("live", "proposed"):
            out.append(s[c])
        elif c == "both":
            out.append(s["live"] + s["proposed"])
        elif isinstance(c, dict) and isinstance(c.get("text"), str):
            out.append(c["text"])
        else:
            raise ValueError(f"conflict {s['n'] + 1} still needs a decision")
    return "".join(out)
