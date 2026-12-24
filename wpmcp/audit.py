"""Content and SEO audit. Every finding is decided by code and carries its evidence."""
import re
import time
from html import unescape
from urllib.parse import urlsplit

from .wp import WPError

CHECKS = {
    "missing_alt": ("Image without alt text", "high", "fix"),
    "broken_internal_link": ("Internal link to a page that doesn't exist", "high", "fix"),
    "noindex_important": ("Page in the menu is hidden from search engines", "high", "fix"),
    "missing_meta": ("No meta description", "medium", "fix"),
    "duplicate_meta": ("Same meta description as another page", "medium", "fix"),
    "h1_in_content": ("Extra H1 inside the content", "medium", "fix"),
    "title_too_long": ("Title longer than 60 characters", "low", "fix"),
    "outdated_year": ("Old year in the title", "medium", "person"),
    "duplicate_title": ("Same title as another page", "medium", "person"),
    "thin_content": ("Fewer than 300 words", "low", "person"),
    "orphan": ("No other page links here", "low", "person"),
}


def text_of(html):
    return unescape(re.sub(r"<[^>]+>", " ", html))


def word_count(html):
    return len(text_of(html).split())


LINK = re.compile(r"""<a\s(?:[^>]*?\s)?href\s*=\s*(?:"([^"]+)"|'([^']+)')[^>]*>(.*?)</a>""", re.S | re.I)


def links(html):
    return [(m.group(1) or m.group(2), m.group(3)) for m in LINK.finditer(html)]


def relink(html, old, new=None):
    """Point every link to old at new, or keep only its text when new is None."""
    def one(m):
        if (m.group(1) or m.group(2)) != old:
            return m.group(0)
        if new is None:
            return m.group(3)
        g = 1 if m.group(1) else 2
        return m.group(0)[:m.start(g) - m.start()] + new + m.group(0)[m.end(g) - m.start():]
    return LINK.sub(one, html)


def images(html):
    return [(int(m.group(1)), m.group(0)) for m in re.finditer(r"""<img\s[^>]*class=["'][^"']*\bwp-image-(\d+)\b[^"']*["'][^>]*>""", html, re.I)]


def path_of(item):
    return re.sub(r"^https?://[^/]+", "", item["link"])


def _readable(path):
    """The path with %-escapes decoded where they are valid UTF-8, so /caf%C3%A9/ and /café/ are one page."""
    def one(m):
        try:
            return bytes.fromhex(m.group(0).replace("%", "")).decode("utf-8")
        except ValueError:
            return m.group(0)
    return re.sub(r"(?:%[0-9a-f]{2})+", one, path, flags=re.I)


def page_path(item):
    p = _readable(path_of(item))
    return p if p.endswith("/") else p + "/"


def local_path(href, host):
    """The path an internal link opens, or None for links that leave the site or open a file."""
    try:
        u = urlsplit(href.strip())
    except ValueError:
        return None
    if u.scheme not in ("", "http", "https") or (u.netloc and u.netloc.lower() != host) or not u.path.startswith("/"):
        return None
    if u.path.startswith(("/wp-content/", "/wp-admin", "/wp-json/")) or "." in u.path.rsplit("/", 1)[-1]:
        return None
    p = _readable(u.path)
    return p if p.endswith("/") else p + "/"


MAX_CHECKS = 200


def unlisted(posts, pages, more=()):
    """Paths on this site that are linked to but are not a post or page: archives, a shop, or dead links.
    more: pairs of (HTML, the link of the page it belongs to) to look at as well."""
    known, out = {page_path(i) for i in posts + pages}, []
    for html, link in [(i["content"]["raw"], i["link"]) for i in posts + pages] + list(more):
        host = urlsplit(link).netloc.lower()
        for href, _ in links(html):
            p = local_path(href, host)
            if p and p != "/" and p not in known and p not in out:
                out.append(p)
    return out


def open_paths(wp, paths, cache=None, now=0.0, keep=600):
    """The paths that do not answer 404 or 410 to a visitor. One that could not be asked counts as open:
    a link is only called broken when the site said so."""
    out, asked = [], 0
    for p in paths:
        hit = (cache or {}).get(p)
        if hit is None or now - hit[1] > keep:
            asked += 1
            try:
                hit = (asked > MAX_CHECKS or wp.public(p)[0] not in (404, 410), now)
            except WPError:
                hit = (True, now)
            if cache is not None and asked <= MAX_CHECKS:
                cache[p] = hit
        if hit[0]:
            out.append(p)
    return out


def audit(posts, pages, media, redirects=None, year=None, live=()):
    """posts/pages as returned by the REST API (published only). live: other paths of the site that
    open (open_paths). Returns findings."""
    year = year or time.gmtime().tm_year
    items = posts + pages
    by_path = {page_path(i): i for i in items}
    media_by_id = {m["id"]: m for m in media}
    findings = []

    def add(check, item, evidence, **extra):
        label, sev, kind = CHECKS[check]
        findings.append({"id": f"F-{len(findings) + 1:03d}", "check": check, "label": label, "severity": sev, "fix": kind,
                         "target": {"type": item["type"], "id": item["id"], "title": item["title"]["raw"], "link": item["link"]},
                         "evidence": evidence, **extra})

    inbound = {i["id"]: 0 for i in items}
    for i in items:
        html = i["content"]["raw"]
        title = i["title"]["raw"]
        for mid, tag in images(html):
            m = media_by_id.get(mid)
            if m is not None and not m["alt_text"].strip():
                add("missing_alt", i, f'image {m["file"]} has empty alt text', media_id=mid, caption=m.get("caption", ""))
        host = urlsplit(i["link"]).netloc.lower()
        for href, label in links(html):
            path = local_path(href, host)
            if path:
                if path in by_path:
                    if by_path[path]["id"] != i["id"]:
                        inbound[by_path[path]["id"]] += 1
                elif path != "/" and path not in live:
                    add("broken_internal_link", i, f'links to {href} ("{text_of(label).strip()}"), which returns 404', href=href,
                        redirect=(redirects or {}).get(path))
        if i["type"] == "page" and i.get("menu_order", 99) == 0 and i["meta"].get("_seo_noindex"):
            add("noindex_important", i, "page is in the main menu but has noindex set")
        if not i["meta"].get("_seo_description", "").strip():
            add("missing_meta", i, "meta description is empty")
        if re.search(r"<h1[\s>]", html, re.I):
            add("h1_in_content", i, "content has its own <h1>; the theme already prints the title as H1")
        if len(title) > 60:
            add("title_too_long", i, f"{len(title)} characters; search results cut it at about 60")
        yr = [int(y) for y in re.findall(r"\b(20\d\d)\b", title)]
        if yr and max(yr) < year:
            add("outdated_year", i, f"title says {max(yr)}; the article itself would need re-testing before the year changes")
        if i["type"] == "post" and word_count(html) < 300:
            add("thin_content", i, f"{word_count(html)} words")
    metas, titles = {}, {}
    for i in items:
        d = i["meta"].get("_seo_description", "").strip()
        if d:
            metas.setdefault(d, []).append(i)
        titles.setdefault(i["title"]["raw"].strip().lower(), []).append(i)
    for d, group in metas.items():
        if len(group) > 1:
            for i in group[1:]:
                add("duplicate_meta", i, f'meta description is the same as on "{group[0]["title"]["raw"]}"', same_as=group[0]["id"])
    for t, group in titles.items():
        if len(group) > 1:
            for i in group[1:]:
                add("duplicate_title", i, f'title is the same as "{group[0]["title"]["raw"]}" ({group[0]["link"]})', same_as=group[0]["id"])
    for i in posts:
        if inbound[i["id"]] == 0:
            add("orphan", i, "no published page links to this post")
    order = {"high": 0, "medium": 1, "low": 2}
    findings.sort(key=lambda f: (order[f["severity"]], f["target"]["id"], f["check"]))
    for n, f in enumerate(findings, 1):
        f["id"] = f"F-{n:03d}"
    return findings


WEIGHT = {"high": 3, "medium": 2, "low": 1}


def score(findings, item_count):
    """Site health from 0 to 100: weighted findings against what the site could carry."""
    cap = max(1, item_count) * 6
    penalty = sum(WEIGHT[f["severity"]] for f in findings)
    return max(0, (200 * (cap - penalty) + cap) // (2 * cap))


def link_spots(posts, target, phrases):
    """Published posts that mention the target in plain text but don't link to it yet.
    Returns (source post, matched text) pairs, one per source."""
    href = path_of(target)
    out = []
    for p in posts:
        if p["id"] == target["id"] or href in p["content"]["raw"]:
            continue
        for ph in phrases:
            m = _plain_match(p["content"]["raw"], ph)
            if m:
                out.append((p, m))
                break
    return out


_SKIP = re.compile(r"(<a\b[^>]*>.*?</a>|<h[1-6][^>]*>.*?</h[1-6]>|<[^>]+>)", re.S | re.I)


def _plain_match(html, phrase):
    for seg in _SKIP.split(html):
        if not seg or seg.startswith("<"):
            continue
        m = re.search(r"\b" + re.escape(phrase) + r"\b", seg, re.I)
        if m:
            return m.group(0)
    return None


def link_into(html, text, href):
    """Wrap the first plain-text occurrence of text (not inside a link or heading) in a link."""
    parts = _SKIP.split(html)
    for i, seg in enumerate(parts):
        if seg and not seg.startswith("<"):
            m = re.search(r"\b" + re.escape(text) + r"\b", seg)
            if m:
                parts[i] = seg[:m.start()] + f'<a href="{href}">' + m.group(0) + "</a>" + seg[m.end():]
                return "".join(parts)
    return html


STOP = {"choosing", "complete", "guide", "about", "should", "things", "compared", "basics"}


def phrases_for(title):
    t = title.lower()
    words = [w for w in re.findall(r"[a-z]+", t) if len(w) >= 6 and w not in STOP]
    return [t] + words
