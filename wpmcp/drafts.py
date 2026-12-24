"""What the model writes inside a change set (alt text, meta descriptions, titles)
and the checks code runs on it. Offline, drafts are sample text from sample_drafts.json; with
WPMCP_LIVE=1 and ANTHROPIC_API_KEY they come from the API."""
import json
import os
import re
from pathlib import Path

SAMPLE = json.loads((Path(__file__).parent / "sample_drafts.json").read_text())
MODEL = "claude-opus-5-5"

PROMPTS = {
    "alt": "Write alt text (under 125 characters) for an image on a hiking blog. Caption: {caption}. Article: {post_title}. Describe what is in the image; no 'image of', no keywords.",
    "meta": "Write a meta description (70 to 155 characters) for the article '{title}'. Use only facts from the article. No hype.",
    "title": "Shorten this title to 60 characters or fewer, keeping its meaning: {title}",
}


def live(kind, ctx):
    import anthropic  # live mode only

    msg = anthropic.Anthropic().beta.messages.create(
        model=MODEL, max_tokens=200, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": PROMPTS[kind].format(**ctx)}])
    if msg.stop_reason == "refusal":
        return ""
    return "".join(b.text for b in msg.content if b.type == "text").strip().strip('"')


def draft(kind, key, ctx):
    if os.environ.get("WPMCP_LIVE") == "1":
        return live(kind, ctx)
    return SAMPLE.get(f"{kind}:{key}")


def check_alt(text):
    t = text.strip()
    if not t:
        return "empty"
    if len(t) > 125:
        return f"{len(t)} characters; screen readers cut long alt text"
    if re.match(r"(image|picture|photo) of\b", t, re.I):
        return "starts with 'image of'"
    words = re.findall(r"[a-z]+", t.lower())
    common = max((words.count(w) for w in set(words) if len(w) > 3), default=0)
    if common >= 3:
        return "repeats a word three times or more (keyword stuffing)"
    return None


def check_meta(text, article_text):
    t = text.strip()
    if not 70 <= len(t) <= 160:
        return f"{len(t)} characters; it needs 70 to 160"
    nums = set(re.findall(r"\d+", t)) - set(re.findall(r"\d+", article_text))
    if nums:
        return "states " + ", ".join(sorted(nums)) + ", which the article doesn't say"
    if re.search(r"\b(best ever|guaranteed|#1|number one)\b", t, re.I):
        return "makes a claim the article doesn't back"
    return None


def check_title(text, old):
    t = text.strip()
    if not t or len(t) > 60:
        return f"{len(t)} characters; it needs 60 or fewer"
    keep = {w for w in re.findall(r"[a-z]+", old.lower()) if len(w) > 5}
    if keep and not keep & set(re.findall(r"[a-z]+", t.lower())):
        return "drops the main words of the original title"
    return None
