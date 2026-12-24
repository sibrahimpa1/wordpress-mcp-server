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
    font = base64.b64encode((WEB / "fonts" / "dm-sans.woff2").read_bytes()).decode()
    parts = {
        "/*CSS*/": f'@font-face{{font-family:"DM Sans Variable";src:url(data:font/woff2;base64,{font}) format("woff2");font-weight:100 1000;font-display:swap}}\n'
                   + (WEB / "style.css").read_text(encoding="utf-8"),
        "/*DATA*/": "" if data is None else "window.PROOF = " + json.dumps(data, separators=(",", ":")).replace("<", "\\u003c") + ";",
        "/*RULES*/": (WEB / "rules.js").read_text(encoding="utf-8"),
        "/*DESK*/": (WEB / ("live.js" if data is None else "demo.js")).read_text(encoding="utf-8"),
        "/*APP*/": (WEB / "icons.js").read_text(encoding="utf-8") + (WEB / "app.js").read_text(encoding="utf-8"),
    }
    for mark, text in parts.items():
        html = html.replace(mark, text, 1)
    policy = csp(html, live=data is None)
    return html.replace("<!--CSP-->", f'<meta http-equiv="Content-Security-Policy" content="{policy}">', 1), policy


def csp(html, live=False):
    """Only the scripts and the font built into the page may load, and it may call nothing but its own service."""
    hashes = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'" for s in re.findall(r"<script>(.*?)</script>", html, re.S))
    return ("default-src 'none'; style-src 'unsafe-inline'; font-src data:; base-uri 'none'; form-action 'none'; "
            + ("connect-src 'self'; " if live else "") + f"script-src {hashes}")
