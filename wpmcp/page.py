"""Puts the console together from web/ into one html page with a content security policy."""
import base64
import hashlib
import json
import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"


def page(data=None):
    """The console. With data it is the self-contained demo, without it the page that talks to the API."""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    parts = {
        "/*CSS*/": (WEB / "style.css").read_text(encoding="utf-8"),
        "/*DATA*/": "" if data is None else "window.PROOF = " + json.dumps(data, separators=(",", ":")).replace("<", "\\u003c") + ";",
        "/*RULES*/": (WEB / "rules.js").read_text(encoding="utf-8"),
        "/*DESK*/": (WEB / ("live.js" if data is None else "demo.js")).read_text(encoding="utf-8"),
        "/*APP*/": (WEB / "app.js").read_text(encoding="utf-8"),
    }
    for mark, text in parts.items():
        html = html.replace(mark, text, 1)
    policy = csp(html, live=data is None)
    return html.replace("<!--CSP-->", f'<meta http-equiv="Content-Security-Policy" content="{policy}">', 1), policy


def csp(html, live=False):
    """Only the scripts built into the page may run, and it may call nothing but its own service."""
    hashes = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'" for s in re.findall(r"<script>(.*?)</script>", html, re.S))
    return ("default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; "
            + ("connect-src 'self'; " if live else "") + f"script-src {hashes}")
