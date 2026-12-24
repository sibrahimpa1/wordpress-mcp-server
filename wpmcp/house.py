"""House rules: what an editor has turned down once and does not want proposed again.

A rule is {id, kind, value, field, page, page_title, why, by, from}. Three kinds:
  phrase   the agent may not add these words
  keep     the agent may not remove these words
  lock     the agent may not edit this field of this page
page limits a phrase or keep rule to one page. web/rules.js repeats breaks() and say()."""
import re
from html import unescape

from . import guard

KINDS = ("phrase", "keep", "lock")
MAX_RULES = 100
LABEL = {"title": "title", "content": "text", "meta._seo_description": "meta description", "meta._seo_noindex": "search visibility", "alt_text": "image descriptions"}
INLINE = re.compile(r"</?(?:a|abbr|b|code|em|font|i|mark|s|small|span|strong|sub|sup|u|wbr)(?:\s[^>]*)?/?>|<!--.*?-->", re.S | re.I)
SHOWN = re.compile(r"""\s(?:alt|title)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
SPACE = re.compile("[ \t\n\r\f\v\u00a0\u2009\u202f]+")


def plain(s):
    """What a reader sees, in one line and lower case, so markup inside a word hides nothing."""
    shown = " ".join(" " + (m.group(1) or m.group(2) or "") for m in SHOWN.finditer(s))
    s = unescape(re.sub(r"<[^>]+>", " ", INLINE.sub("", s)) + shown)
    return SPACE.sub(" ", guard.INVISIBLE.sub("", s).replace("\u2019", "'")).strip().lower()


def count(text, value):
    """How often value stands in text as whole words. Both already plain."""
    n, i = 0, text.find(value)
    while i >= 0 and value:
        end = i + len(value)
        if not (value[0].isalnum() and i and text[i - 1].isalnum()) and not (value[-1].isalnum() and end < len(text) and text[end].isalnum()):
            n += 1
        i = text.find(value, i + 1)
    return n


def breaks(rule, it):
    if rule.get("page") is not None and rule["page"] != (it["target"].get("on") or it["target"]["id"]):
        return False
    if rule["kind"] == "lock":
        return it["field"] == rule["field"]
    if not isinstance(it["after"], str) or not isinstance(it["before"], str):
        return False
    value = plain(rule["value"])
    was, now = count(plain(it["before"]), value), count(plain(it["after"]), value)
    return now > was if rule["kind"] == "phrase" else now < was


def broken(rules, it):
    return next((r for r in rules if breaks(r, it)), None)


def say(rule):
    where = f' on "{rule["page_title"]}"' if rule.get("page") is not None else ""
    what = {"phrase": f'never write "{rule["value"]}"{where}', "keep": f'keep "{rule["value"]}"{where}',
            "lock": f"leave the {LABEL.get(rule.get('field'))}{where} alone"}[rule["kind"]]
    return f"{rule['id']}: {what}" + (f". {rule['why']}" if rule.get("why") else "")


def invalid(rule):
    """The first thing wrong with a new rule, or None."""
    if not isinstance(rule, dict) or rule.get("kind") not in KINDS:
        return "a house rule is a phrase, keep or lock rule"
    if rule.get("page") is not None and (isinstance(rule["page"], bool) or not isinstance(rule["page"], int)):
        return "page must be a page id"
    if rule["kind"] == "lock":
        return None if rule.get("page") is not None and rule.get("field") in LABEL else "choose the page and the field to leave alone"
    v = rule.get("value")
    if not isinstance(v, str) or len(v) > 200 or not any(c.isalnum() for c in plain(v)):
        return "write the words the rule is about, 200 characters at most"
    return None
