"""A synthetic WordPress site, served over a small copy of the WordPress REST API.

Kestrel Outdoor Co. is made up. The content has planted problems (missing alt
text, a broken internal link, an old year in a title, a page set to noindex...)
so the audit and the evals have something real to find. The HTTP server speaks
the same paths, fields and Basic auth with application passwords as WordPress,
so the same client code talks to this fixture and to a real site.
"""
import base64
import copy
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

SITE = {"name": "Kestrel Outdoor Co.", "url": "https://kestrel-outdoor.example", "now": "2026-11-26T09:00:00"}

USERS = {
    # login: (application password, user record)
    "mara": ("mara-app-pass-0001", {"id": 2, "name": "Mara Lind", "roles": ["editor"],
                                     "capabilities": {"edit_posts": True, "edit_others_posts": True, "edit_pages": True, "edit_others_pages": True, "publish_posts": True, "upload_files": True}}),
    "ivo": ("ivo-app-pass-0002", {"id": 3, "name": "Ivo Berg", "roles": ["author"],
                                   "capabilities": {"edit_posts": True, "edit_others_posts": False, "edit_pages": False, "edit_others_pages": False, "publish_posts": True, "upload_files": True}}),
    "claude-mcp": ("mcp-app-pass-0003", {"id": 4, "name": "Claude (MCP)", "roles": ["contributor"],
                                          "capabilities": {"edit_posts": True, "edit_others_posts": False, "edit_pages": False, "edit_others_pages": False, "publish_posts": False, "upload_files": False}}),
}

REDIRECTS = {"/blog/old-gaiter-guide/": "/blog/gaiters-guide/"}


def img(mid, cls=""):
    return f'<figure class="wp-block-image"><img src="https://kestrel-outdoor.example/wp-content/uploads/{mid}.jpg" class="wp-image-{mid}" alt=""/></figure>'


SENTENCES = [
    "{T} is easier when you plan ahead and check the forecast the evening before.",
    "Pack for the coldest hour of the day, not the warmest, and keep one dry layer in reserve.",
    "Tell someone your route and the time you expect to be back, even on a short walk.",
    "Good gear lasts longer when you clean it and let it dry fully after every trip.",
    "Start with short loops close to home before you commit to long days in the hills.",
    "Most problems on the trail start small: a hot spot on a heel, a wet sock, a skipped snack.",
    "Weather in the mountains changes faster than the app on your phone admits.",
    "We would rather carry a little extra weight than spend an afternoon cold and miserable.",
    "When in doubt, turn around early; the hill will still be there next weekend.",
    "Our staff test everything on the same three local routes, in rain and in sun.",
    "Ask in the shop if you are unsure about fit; trying gear on beats any size chart.",
    "Small habits, like checking straps before you set off, save a lot of fiddling later.",
    "Light rain is pleasant with the right shell and miserable without one.",
    "A paper map and a charged phone together are better than either one alone.",
    "Leave a little time at the end of the day, because the last mile always takes longest.",
    "{T} gets easier with practice, and every trip teaches you something to change next time.",
]


def words(n, topic):
    start = sum(map(ord, topic)) % len(SENTENCES)
    out, i, para = [], start, []
    while len(" ".join(out + para).split()) < n:
        para.append(SENTENCES[i % len(SENTENCES)].replace("{T}", topic))
        i += 1
        if len(para) == 4:
            out.append(" ".join(para))
            para = []
    if para:
        out.append(" ".join(para))
    text = "</p><p>".join(out)
    return text


def p(text):
    return f"<p>{text}</p>"


POSTS = [
    {"id": 101, "type": "post", "slug": "best-hiking-boots", "title": "Best Hiking Boots of 2023", "status": "publish", "author": 3, "modified": "2023-04-02T10:00:00",
     "content": p("We tested twelve pairs of boots over the 2023 season. " + words(420, "Choosing boots")) + p('See also <a href="/blog/trail-running-vs-hiking-shoes/">trail runners vs boots</a>.'),
     "meta": {"_seo_description": "", "_seo_noindex": False}},
    {"id": 102, "type": "post", "slug": "layering-for-winter-hikes", "title": "How to Layer for Winter Hikes", "status": "publish", "author": 2, "modified": "2025-12-01T09:00:00",
     "content": p(words(520, "Layering for winter")) + img(301) + p('Pair it with the <a href="/blog/best-hiking-boots/">right boots</a>.') + p("Everything above fits in a small daypack if you roll the layers tightly."),
     "meta": {"_seo_description": "Base, mid and shell layers for cold-weather hiking: what each layer does and how to adjust on the move.", "_seo_noindex": False}},
    {"id": 103, "type": "post", "slug": "trail-running-vs-hiking-shoes", "title": "Trail Running Shoes vs Hiking Shoes", "status": "publish", "author": 3, "modified": "2025-06-10T09:00:00",
     "content": p(words(610, "Picking footwear")) + p('Wet trails? Read our <a href="/blog/old-gaiter-guide/">gaiter guide</a> first.'),
     "meta": {"_seo_description": "When trail runners beat boots, when they don't, and how to choose for rocky, wet or long routes.", "_seo_noindex": False}},
    {"id": 104, "type": "post", "slug": "choosing-a-daypack", "title": "Choosing a Daypack", "status": "publish", "author": 3, "modified": "2024-03-03T09:00:00",
     "content": p(words(130, "Choosing a daypack")), "meta": {"_seo_description": "", "_seo_noindex": False}},
    {"id": 105, "type": "post", "slug": "water-filters-compared", "title": "Water Filters Compared", "status": "publish", "author": 2, "modified": "2025-08-20T09:00:00",
     "content": p(words(700, "Treating water")) + p('Pack it next to your <a href="/blog/ultralight-packing-list/">ultralight kit</a>.'),
     "meta": {"_seo_description": "Everything you need to know about hiking and the outdoors from Kestrel.", "_seo_noindex": False}},
    {"id": 106, "type": "post", "slug": "leave-no-trace", "title": "Leave No Trace Basics", "status": "publish", "author": 2, "modified": "2025-05-14T09:00:00",
     "content": p(words(480, "Leaving no trace")) + p('Water first: see <a href="/blog/water-filters-compared/">filters compared</a>.') + p("Bringing children along? Hiking with kids means shorter loops, more snack stops and the same rules."),
     "meta": {"_seo_description": "Everything you need to know about hiking and the outdoors from Kestrel.", "_seo_noindex": False}},
    {"id": 107, "type": "post", "slug": "tent-care-guide", "title": "Tent Care Guide", "status": "publish", "author": 3, "modified": "2025-09-09T09:00:00",
     "content": "<h1>Tent Care Guide</h1>" + p(words(560, "Caring for a tent")) + img(303) + img(304) + p('Packing light? Try our <a href="/blog/ultralight-packing-list/">list</a>.'),
     "meta": {"_seo_description": "Clean, dry and store your tent so the coating and seams last for years.", "_seo_noindex": False}},
    {"id": 108, "type": "post", "slug": "ultralight-packing-list", "title": "The Complete Ultralight Backpacking Packing List for Multi-Day Trips", "status": "publish", "author": 2, "modified": "2025-10-01T09:00:00",
     "content": p(words(900, "Packing ultralight")) + img(305) + p('Keep the tent dry: <a href="/blog/tent-care-guide/">tent care</a>.'),
     "meta": {"_seo_description": "A gram-by-gram list for three- to five-day trips, with what to leave at home.", "_seo_noindex": False}},
    {"id": 109, "type": "post", "slug": "kids-on-the-trail", "title": "Hiking with Kids", "status": "publish", "author": 2, "modified": "2025-07-07T09:00:00",
     "content": p(words(540, "Hiking with kids")) + p('Shoes matter: <a href="/blog/trail-running-vs-hiking-shoes/">read this</a>.'),
     "meta": {"_seo_description": "Short routes, snacks and games that keep children happy on the trail.", "_seo_noindex": False}},
    {"id": 110, "type": "post", "slug": "gaiters-guide", "title": "Do You Need Gaiters?", "status": "publish", "author": 3, "modified": "2025-02-02T09:00:00",
     "content": p(words(450, "Choosing gaiters")) + p('Layer up too: <a href="/blog/layering-for-winter-hikes/">winter layering</a>.'),
     "meta": {"_seo_description": "Low, mid or high gaiters: when they keep you dry and when they're just extra weight.", "_seo_noindex": False}},
    {"id": 111, "type": "post", "slug": "water-filters-compared-2", "title": "Water Filters Compared", "status": "publish", "author": 3, "modified": "2025-11-02T09:00:00",
     "content": p(words(380, "Treating water")) + p('Before you go: <a href="/blog/leave-no-trace/">leave no trace</a>.'),
     "meta": {"_seo_description": "Squeeze, pump or UV: a short comparison of water treatment for day hikes.", "_seo_noindex": False}},
    {"id": 112, "type": "post", "slug": "winter-sale-draft", "title": "Winter Sale Preview", "status": "draft", "author": 2, "modified": "2026-11-20T09:00:00",
     "content": p("Draft, not ready."), "meta": {"_seo_description": "", "_seo_noindex": False}},
    {"id": 201, "type": "page", "slug": "shipping-returns", "title": "Shipping & Returns", "status": "publish", "author": 2, "modified": "2025-01-10T09:00:00", "in_menu": True,
     "content": p(words(360, "Shipping and returns")), "meta": {"_seo_description": "Free shipping over EUR 60, 30-day returns and how to send something back.", "_seo_noindex": True}},
    {"id": 202, "type": "page", "slug": "about", "title": "About Kestrel", "status": "publish", "author": 2, "modified": "2024-06-01T09:00:00", "in_menu": True,
     "content": p(words(320, "Our story")) + p('Start with <a href="/blog/layering-for-winter-hikes/">winter layering</a> or <a href="/blog/gaiters-guide/">gaiters</a>.'),
     "meta": {"_seo_description": "A small outdoor shop run by people who hike every weekend.", "_seo_noindex": False}},
    {"id": 203, "type": "page", "slug": "privacy", "title": "Privacy Policy", "status": "publish", "author": 2, "modified": "2025-03-01T09:00:00", "in_menu": False,
     "content": p(words(400, "Privacy")), "meta": {"_seo_description": "How Kestrel handles your data.", "_seo_noindex": True}},
]

MEDIA = [
    {"id": 301, "file": "301.jpg", "title": "layers-flatlay", "alt_text": "", "caption": "Base layer, fleece and shell laid out on a bench", "post": 102},
    {"id": 303, "file": "303.jpg", "title": "tent-drying", "alt_text": "", "caption": "Green dome tent drying on a washing line", "post": 107},
    {"id": 304, "file": "304.jpg", "title": "tent-seams", "alt_text": "", "caption": "Close-up of seam sealer applied to a tent fly", "post": 107},
    {"id": 305, "file": "305.jpg", "title": "ultralight-kit", "alt_text": "Ultralight kit laid out on a tarp: quilt, stove, filter and trekking poles", "caption": "", "post": 108},
]


class Store:
    """The site's database, with WordPress-like revisions."""

    def __init__(self):
        self.posts = {x["id"]: copy.deepcopy(x) for x in POSTS}
        self.media = {x["id"]: copy.deepcopy(x) for x in MEDIA}
        self.revisions = {}
        self.clock = 0
        self.requests = []

    def tick(self):
        self.clock += 1
        return f"2026-11-26T10:{self.clock // 60:02d}:{self.clock % 60:02d}"

    def rendered(self, x):
        out = {"id": x["id"], "type": x["type"], "slug": x["slug"], "status": x["status"], "author": x["author"],
               "modified": x["modified"], "link": SITE["url"] + ("/blog/" if x["type"] == "post" else "/") + x["slug"] + "/",
               "title": {"raw": x["title"], "rendered": x["title"]}, "content": {"raw": x["content"], "rendered": x["content"]},
               "meta": dict(x["meta"])}
        if x["type"] == "page":
            out["menu_order"] = 0 if x.get("in_menu") else 99
        return out

    def update(self, pid, body, user):
        x = self.posts[pid]
        self.revisions.setdefault(pid, []).append({"id": len(self.revisions.get(pid, [])) + 1, "author": user["id"], "date": x["modified"],
                                                    "title": x["title"], "content": x["content"], "meta": dict(x["meta"])})
        if "title" in body:
            x["title"] = body["title"]
        if "content" in body:
            x["content"] = body["content"]
        if "meta" in body:
            x["meta"].update(body["meta"])
        if "status" in body:
            x["status"] = body["status"]
        x["modified"] = self.tick()
        return self.rendered(x)


def can_edit(user, x):
    caps = user["capabilities"]
    if x["type"] == "page":
        return caps.get("edit_others_pages") or (caps.get("edit_pages") and x["author"] == user["id"])
    return caps.get("edit_others_posts") or (caps.get("edit_posts") and x["author"] == user["id"])


class Handler(BaseHTTPRequestHandler):
    store: Store = None

    def log_message(self, *a):
        pass

    def send(self, code, body, headers=None):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=UTF-8")
        for k, v in (headers or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(data)

    def user(self):
        h = self.headers.get("Authorization", "")
        if not h.startswith("Basic "):
            return None
        login, _, pw = base64.b64decode(h[6:]).decode().partition(":")
        rec = USERS.get(login)
        return rec[1] if rec and rec[0] == pw.replace(" ", "") else None

    def err(self, code, slug, msg):
        self.send(code, {"code": slug, "message": msg, "data": {"status": code}})

    def route(self, method):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        m = re.fullmatch(r"/wp-json/wp/v2/(posts|pages|media|users)(?:/(\d+|me))?(/revisions)?", u.path)
        st = self.store
        st.requests.append((method, u.path))
        user = self.user()
        if u.path == "/wp-json/":
            return self.send(200, {"name": SITE["name"], "url": SITE["url"], "namespaces": ["wp/v2"]})
        if not m:
            return self.err(404, "rest_no_route", "No route was found matching the URL and request method.")
        kind, ident, rev = m.groups()
        if user is None:
            return self.err(401, "rest_not_logged_in", "You are not currently logged in.")
        if kind == "users":
            return self.send(200, user) if ident == "me" else self.err(403, "rest_forbidden", "Sorry, you are not allowed to list users.")
        if kind == "media":
            if ident is None:
                return self.send(200, list(st.media.values()))
            x = st.media.get(int(ident))
            if not x:
                return self.err(404, "rest_post_invalid_id", "Invalid post ID.")
            if method == "POST":
                if not user["capabilities"].get("upload_files"):
                    return self.err(403, "rest_cannot_edit", "Sorry, you are not allowed to edit this post.")
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                x["alt_text"] = body.get("alt_text", x["alt_text"])
            return self.send(200, x)
        typ = kind[:-1]
        if method == "DELETE":
            return self.err(403, "rest_cannot_delete", "Sorry, you are not allowed to delete this post.")
        if ident is None and method == "GET":
            items = [x for x in st.posts.values() if x["type"] == typ and (q.get("status", "publish") in ("any", x["status"]))]
            if q.get("search"):
                items = [x for x in items if q["search"].lower() in (x["title"] + x["content"]).lower()]
            per, page = int(q.get("per_page", 10)), int(q.get("page", 1))
            chunk = items[(page - 1) * per: page * per]
            return self.send(200, [st.rendered(x) for x in chunk], {"X-WP-Total": len(items), "X-WP-TotalPages": max(1, -(-len(items) // per))})
        if ident is None and method == "POST":
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if body.get("status", "draft") != "draft" and not user["capabilities"].get("publish_posts"):
                return self.err(403, "rest_cannot_publish", "Sorry, you are not allowed to publish posts as this user.")
            pid = max(st.posts) + 1
            st.posts[pid] = {"id": pid, "type": typ, "slug": re.sub(r"[^a-z0-9]+", "-", body.get("title", "draft").lower()).strip("-"),
                             "title": body.get("title", ""), "status": body.get("status", "draft"), "author": user["id"],
                             "modified": st.tick(), "content": body.get("content", ""), "meta": {"_seo_description": "", "_seo_noindex": False}}
            return self.send(201, st.rendered(st.posts[pid]))
        x = st.posts.get(int(ident))
        if not x or x["type"] != typ:
            return self.err(404, "rest_post_invalid_id", "Invalid post ID.")
        if rev:
            return self.send(200, list(reversed(st.revisions.get(x["id"], []))))
        if method == "GET":
            return self.send(200, st.rendered(x))
        if not can_edit(user, x):
            return self.err(403, "rest_cannot_edit", "Sorry, you are not allowed to edit this post.")
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if body.get("status") == "publish" and x["status"] != "publish" and not user["capabilities"].get("publish_posts"):
            return self.err(403, "rest_cannot_publish", "Sorry, you are not allowed to publish posts as this user.")
        return self.send(200, st.update(x["id"], body, user))

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_DELETE(self):
        self.route("DELETE")


def serve(store=None, port=0):
    """Start the fixture site on localhost in a background thread. Returns (url, store, server)."""
    store = store or Store()
    handler = type("H", (Handler,), {"store": store})
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}", store, srv
