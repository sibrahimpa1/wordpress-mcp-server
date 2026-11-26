"""WordPress REST API client (application passwords over Basic auth).

Standard library only, so the MCP server installs anywhere Python runs. The
same client talks to the bundled fixture and to a real WordPress site.
"""
import base64
import json
import urllib.error
import urllib.request


class WPError(Exception):
    def __init__(self, status, code, message):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message = status, code, message


class WP:
    def __init__(self, base_url, user, app_password, timeout=20):
        self.base = base_url.rstrip("/") + "/wp-json/wp/v2"
        token = base64.b64encode(f"{user}:{app_password}".encode()).decode()
        self.headers = {"Authorization": "Basic " + token, "Content-Type": "application/json", "User-Agent": "wpmcp/1.0"}
        self.timeout = timeout

    def _call(self, method, path, body=None, query=None):
        url = self.base + path
        if query:
            url += "?" + "&".join(f"{k}={urllib.request.quote(str(v))}" for k, v in query.items())
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers=self.headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read() or b"null"), dict(r.headers)
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read())
            except Exception:
                err = {"code": "http_error", "message": str(e)}
            raise WPError(e.code, err.get("code"), err.get("message")) from None

    def me(self):
        return self._call("GET", "/users/me", query={"context": "edit"})[0]

    def list(self, kind, status="publish", search=None):
        out, page = [], 1
        while True:
            q = {"per_page": 100, "page": page, "status": status, "context": "edit"}
            if search:
                q["search"] = search
            items, headers = self._call("GET", f"/{kind}", query=q)
            out += items
            if page >= int(headers.get("X-WP-TotalPages", 1)):
                return out
            page += 1

    def get(self, kind, pid):
        return self._call("GET", f"/{kind}/{pid}", query={"context": "edit"})[0]

    def update(self, kind, pid, fields):
        return self._call("POST", f"/{kind}/{pid}", body=fields)[0]

    def create_draft(self, kind, title, content):
        return self._call("POST", f"/{kind}", body={"title": title, "content": content, "status": "draft"})[0]

    def media(self):
        return self._call("GET", "/media", query={"per_page": 100})[0]

    def update_media(self, mid, alt_text):
        return self._call("POST", f"/media/{mid}", body={"alt_text": alt_text})[0]

    def revisions(self, kind, pid):
        return self._call("GET", f"/{kind}/{pid}/revisions")[0]
