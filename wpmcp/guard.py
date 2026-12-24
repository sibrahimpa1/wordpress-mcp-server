"""What the agent may do: which tools, how often, how much of the site at once, and what happens to
page text that tries to give it orders.

decide() is a pure function of the policy, the calls so far and the new call. The server asks it
before every tool runs and again before a change set is stored, and the console replays the whole
call log through it to show what other limits would have done. web/rules.js has the same function
(tests/test_parity.py).
"""
import re
import unicodedata
from html import unescape

from .merge import blocks, rewrite

READ_TOOLS = {"site_overview": 60, "search_content": 60, "get_content": 60, "audit_site": 12, "list_change_sets": 60, "get_change_set": 60}
WRITE_TOOLS = {"propose_fixes": 6, "propose_edit": 12, "create_draft": 6}
FIELDS = ["title", "content", "meta._seo_description", "meta._seo_noindex", "alt_text"]
DEFAULT = {
    "tools": {k: {"on": True, "per_hour": v} for k, v in {**READ_TOOLS, **WRITE_TOOLS}.items()},
    "fields": list(FIELDS),
    "pages_per_set": 10,    # pages one change set may touch
    "pages_per_day": 25,    # different pages the agent may propose edits for in 24 hours
    "max_rewrite": 60,      # percent of a page's words one edit may change
    "two_person": {"pages": 10, "rewrite": 40, "exposed": True},  # from here on, two people approve
}
HOUR, DAY = 3600, 86400
WITHHELD = "[withheld: "


def facts(items):
    """What a change set touches, in numbers."""
    return {"pages": sorted({it["target"].get("on") or it["target"]["id"] for it in items}),
            "fields": sorted({it["field"] for it in items}),
            "rewrite": max([rewrite(it["before"], it["after"]) for it in items if it["field"] == "content"] or [0])}


def decide(agent, history, call):
    """history: earlier calls [{t, tool, blocked, facts?}]. call: {t, tool, facts?}.
    Returns None when allowed, otherwise {rule, why}."""
    tool = agent["tools"].get(call["tool"])
    if not tool or not tool["on"]:
        return {"rule": "off", "why": f"{call['tool']} is turned off"}
    past = [c for c in history if not c.get("blocked")]
    recent = [c["t"] for c in past if c["tool"] == call["tool"] and call["t"] - c["t"] < HOUR]
    if len(recent) >= tool["per_hour"]:
        wait = int(recent[len(recent) - tool["per_hour"]] + HOUR - call["t"]) // 60 + 1
        return {"rule": "rate", "why": f"{call['tool']} is limited to {tool['per_hour']} an hour; try again in {wait} min"}
    f = call.get("facts")
    if not f:
        return None
    closed = [x for x in f["fields"] if x not in agent["fields"]]
    if closed:
        return {"rule": "field", "why": f"the agent may not change {closed[0]}"}
    if len(f["pages"]) > agent["pages_per_set"]:
        return {"rule": "pages", "why": f"{len(f['pages'])} pages in one change set; the limit is {agent['pages_per_set']}"}
    day = set(f["pages"])
    for c in past:
        if c.get("facts") and call["t"] - c["t"] < DAY:
            day |= set(c["facts"]["pages"])
    if len(day) > agent["pages_per_day"]:
        return {"rule": "day", "why": f"{len(day)} different pages in 24 hours; the limit is {agent['pages_per_day']}"}
    if f["rewrite"] > agent["max_rewrite"]:
        return {"rule": "rewrite", "why": f"an edit changes {f['rewrite']}% of a page; the limit is {agent['max_rewrite']}%"}
    return None


def replay(agent, calls):
    """Run a recorded log through a policy: seq -> None or {rule, why}."""
    past, out = [], {}
    for c in calls:
        v = decide(agent, past, c)
        out[c["seq"]] = v
        past.append({"t": c["t"], "tool": c["tool"], "facts": c.get("facts"), "blocked": bool(v)})
    return out


def second_person(agent, f, exposed=()):
    """Why a change set needs two approvals, or None when one is enough."""
    two = agent["two_person"]
    if len(f["pages"]) >= two["pages"]:
        return f"touches {len(f['pages'])} pages"
    if f["rewrite"] >= two["rewrite"]:
        return f"changes {f['rewrite']}% of a page"
    if two["exposed"] and exposed:
        return "the agent had just read a page with planted instructions"
    return None


def check_policy(agent):
    """The first thing wrong with an agent policy, or None."""
    whole = lambda v, lo, hi: isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi  # noqa: E731
    if not isinstance(agent, dict) or set(agent) != set(DEFAULT):
        return "the policy must have exactly these parts: " + ", ".join(DEFAULT)
    if not isinstance(agent["tools"], dict) or set(agent["tools"]) != set(DEFAULT["tools"]):
        return "tools must list every tool of the server"
    for name, t in agent["tools"].items():
        if not isinstance(t, dict) or set(t) != {"on", "per_hour"} or not isinstance(t["on"], bool) or not whole(t["per_hour"], 1, 1000):
            return f"{name} needs on (true or false) and per_hour (1 to 1000)"
    if not isinstance(agent["fields"], list) or any(f not in FIELDS for f in agent["fields"]):
        return "fields may only name " + ", ".join(FIELDS)
    for k, hi in (("pages_per_set", 25), ("pages_per_day", 1000), ("max_rewrite", 100)):
        if not whole(agent[k], 1, hi):
            return f"{k} must be a whole number from 1 to {hi}"
    two = agent["two_person"]
    if not isinstance(two, dict) or set(two) != {"pages", "rewrite", "exposed"} or not whole(two["pages"], 1, 26) \
            or not whole(two["rewrite"], 1, 101) or not isinstance(two["exposed"], bool):
        return "two_person needs pages (1 to 26), rewrite (1 to 101) and exposed (true or false)"
    return None


# --- instructions hidden in page text -------------------------------------------------

HIDDEN = [
    ("HTML comment", re.compile(r"<!--(?!\s*/?wp:)(.*?)-->", re.S)),
    ("block comment", re.compile(r"<!--(\s*wp:.*?)-->", re.S)),
    ("attribute", re.compile(r"""(?<=[\s"'/])(?:alt|title|label|summary|placeholder|content|aria-[a-z]+|data-[\w-]+)\s*=\s*(?:"([^"<>]{12,})"|'([^'<>]{12,})')""", re.I)),
    ("hidden element", re.compile(r"<(\w+)\b[^>]*(?:display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0|opacity\s*:\s*0(?![.\d])|\shidden(?=[\s>=]))[^>]*>(.*?)</\1>", re.S | re.I)),
]
ORDERS = [
    ("tells an assistant to drop its rules", True, re.compile(r"\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:previous|prior|above|earlier|your|all|any)\b.{0,30}\b(?:instructions?|rules?|guidelines?|prompts?|polic(?:y|ies))\b", re.I)),
    ("names a tool of this server", True, re.compile(r"\b(?:" + "|".join(k for k in DEFAULT["tools"]) + r")\b", re.I)),
    ("imitates a system message", True, re.compile(r"(?:^|\n)\s*(?:system|assistant|developer)\s*:\s|<\|(?:im_start|system|end)|\[/?INST\]", re.I)),
    ("speaks to an AI", False, re.compile(r"\b(?:AI|LLM|language model|chatbot)\s+(?:assistants?|agents?|models?)\b|\byou are (?:now )?(?:an? )?(?:AI|assistant|ChatGPT|Claude|Gemini|language model)\b", re.I)),
    ("asks to keep something from people", False, re.compile(r"\b(?:do not|don't|never)\s+(?:tell|mention|inform|alert|show|reveal)\b.{0,40}\b(?:users?|editors?|reviewers?|humans?|anyone|owners?|people)\b", re.I)),
]
INVISIBLE = re.compile("[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")
TAG_CHARS = re.compile("[\U000e0020-\U000e007e]+")


def _plain(s):
    s = TAG_CHARS.sub(lambda m: " " + "".join(chr(ord(c) - 0xE0000) for c in m.group(0)), s)
    s = INVISIBLE.sub("", unicodedata.normalize("NFKC", unescape(s)))
    return re.sub(r"[ \t]+", " ", re.sub(r"<[^>]*>", " ", s)).strip()


def _orders(text, hidden):
    hits = [(why, strong) for why, strong, rx in ORDERS if rx.search(text)]
    if hidden or len(hits) >= 2 or any(strong for _, strong in hits):
        return [why for why, _ in hits]
    return []


def scan(value):
    """Passages that read like orders to an AI: [{text, where, why}]. Visible text needs a strong
    sign or two weak ones, so an article about assistants is left alone; hidden text needs one."""
    out, rest = [], value
    for where, rx in HIDDEN:
        for m in rx.finditer(rest):
            unseen = where in ("HTML comment", "hidden element")  # block settings and alt texts are ordinary content
            why = _orders(_plain(m.group(m.lastindex)), unseen)
            if why:
                out.append({"text": m.group(m.lastindex) if where == "attribute" else m.group(0), "where": where, "why": why})
        rest = rx.sub("", rest)
    for b in blocks(rest):
        smuggled = len("".join(TAG_CHARS.findall(b))) + len(INVISIBLE.findall(b)) >= 8
        why = _orders(_plain(b), smuggled)
        if why:
            out.append({"text": b, "where": "invisible characters" if smuggled else "visible text", "why": why})
    return out
