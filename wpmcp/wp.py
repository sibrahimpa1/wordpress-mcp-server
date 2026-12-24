"""WordPress REST API client (application passwords over Basic auth).

Standard library only, so the MCP server installs anywhere Python runs. The
same client talks to the bundled fixture and to a real WordPress site.

The password only ever goes to the configured site: plain HTTP is refused away
from localhost, redirects are not followed, and paths are built from a fixed
list of collections and integer ids.
"""
import base64
import json
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

LOCAL = {"localhost", "127.0.0.1", "::1"}
MAX_BYTES = 20 * 1024 * 1024
MAX_PAGES = 100
KINDS = ("posts", "pages")
RETRY_READS = (0.2, 0.8)  # waits before the second and third try of a read


class WPError(Exception):
    def __init__(self, status, code, message):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message = status, code, message


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


OPENER = urllib.request.build_opener(_NoRedirect)


def check_url(url):
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("WP_URL must be a full https:// address")
    if u.username or u.password or u.query or u.fragment:
        raise ValueError("WP_URL must not contain a login, query or fragment")
    if u.scheme == "http" and u.hostname not in LOCAL and os.environ.get("WPMCP_ALLOW_HTTP") != "1":
        raise ValueError("WP_URL is plain http, which would send the application password unencrypted; use https "
                         "(or WPMCP_ALLOW_HTTP=1 on a private network)")
    return url.rstrip("/")


def _kind(kind):
    if kind not in KINDS:
        raise WPError(400, "bad_type", "type must be posts or pages")
    return kind


def _id(pid):
    if isinstance(pid, bool) or not isinstance(pid, int) or pid < 1:
        raise WPError(400, "bad_id", "id must be a positive whole number")
    return pid


class WP:
    def __init__(self, base_url, user, app_password, timeout=20):
        self.origin, self.user = check_url(base_url), user
        self.base = self.origin + "/wp-json/wp/v2"
        token = base64.b64encode(f"{user}:{app_password}".encode()).decode()
        self.headers = {"Authorization": "Basic " + token, "Content-Type": "application/json", "User-Agent": "wpmcp/2.0"}
        self.timeout = timeout

    def _call(self, method, path, body=None, query=None):
        url = self.base + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode() if body is not None else None
        waits = list(RETRY_READS) if method == "GET" else []
        while True:
            try:
                return self._once(method, url, data)
            except WPError as e:
                if not waits or e.status not in (0, 429, 502, 503, 504):
                    raise
                time.sleep(waits.pop(0))

    def _once(self, method, url, data):
        req = urllib.request.Request(url, data=data, method=method, headers=self.headers)
        try:
            with OPENER.open(req, timeout=self.timeout) as r:
                raw = r.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise WPError(502, "too_large", "WordPress sent more than 20 MB")
                return json.loads(raw or b"null"), dict(r.headers)
        except urllib.error.HTTPError as e:
            if 300 <= e.code < 400:
                raise WPError(e.code, "redirected", "WordPress answered with a redirect; set WP_URL to the final address") from None
            try:
                err = json.loads(e.read(65536))
                err = err if isinstance(err, dict) else {}
            except Exception:
                err = {}
            raise WPError(e.code, err.get("code", "http_error"), err.get("message", e.reason)) from None
        except ValueError:
            raise WPError(502, "not_json", "WordPress did not answer with JSON") from None
        except (urllib.error.URLError, socket.timeout, OSError) as e:
            raise WPError(0, "unreachable", f"WordPress did not answer ({type(getattr(e, 'reason', e)).__name__})") from None

    def _all(self, path, query=None):
        out = []
        for page in range(1, MAX_PAGES + 1):
            items, headers = self._call("GET", path, query=dict(query or {}, per_page=100, page=page))
            out += items
            if page >= int({k.lower(): v for k, v in headers.items()}.get("x-wp-totalpages", 1)):
                break
        return out

    def public(self, path):
        """A page as an anonymous visitor gets it: (status, HTML). Only ever asks the configured site."""
        if not path.startswith("/") or path.startswith("//"):
            raise WPError(400, "bad_path", "not a path on this site")
        u = urllib.parse.urlsplit(self.origin)
        req = urllib.request.Request(f"{u.scheme}://{u.netloc}" + urllib.parse.quote(path, safe="/%-._~"), headers={"User-Agent": "wpmcp/2.0", "Cache-Control": "no-cache"})
        try:
            with OPENER.open(req, timeout=self.timeout) as r:
                return r.status, r.read(MAX_BYTES).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read(65536).decode("utf-8", "replace")
        except (urllib.error.URLError, socket.timeout, OSError) as e:
            raise WPError(0, "unreachable", f"the site did not answer ({type(getattr(e, 'reason', e)).__name__})") from None

    def me(self):
        return self._call("GET", "/users/me", query={"context": "edit"})[0]

    def list(self, kind, status="publish", search=None):
        q = {"status": status, "context": "edit"}
        if search:
            q["search"] = search
        return self._all(f"/{_kind(kind)}", q)

    def get(self, kind, pid):
        return self._call("GET", f"/{_kind(kind)}/{_id(pid)}", query={"context": "edit"})[0]

    def update(self, kind, pid, fields):
        return self._call("POST", f"/{_kind(kind)}/{_id(pid)}", body=fields)[0]

    def create_draft(self, kind, title, content):
        return self._call("POST", f"/{_kind(kind)}", body={"title": title, "content": content, "status": "draft"})[0]

    def media(self):
        return self._all("/media")

    def get_media(self, mid):
        return self._call("GET", f"/media/{_id(mid)}", query={"context": "edit"})[0]

    def update_media(self, mid, alt_text):
        return self._call("POST", f"/media/{_id(mid)}", body={"alt_text": alt_text})[0]

    def revisions(self, kind, pid):
        return self._call("GET", f"/{_kind(kind)}/{_id(pid)}/revisions")[0]
