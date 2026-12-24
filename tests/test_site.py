"""The console page: its security policy, and the demo's operations on the data it ships with."""
import base64
import hashlib
import json
import re
import shutil
import subprocess

import pytest

from wpmcp.page import WEB, page
from wpmcp.sitebuild import payload

from test_service import TOKENS, env  # noqa: F401 - env is a fixture


@pytest.fixture(scope="module")
def data():
    return payload()


def test_only_the_scripts_in_the_page_may_run(data):
    data = dict(data, site={"name": "</script><script>alert(1)</script>"})
    html, policy = page(data)
    scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
    assert len(scripts) == 4 and "alert(1)</script>" not in html
    for s in scripts:
        assert "'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'" in policy
    assert "unsafe-inline" not in policy.split("script-src")[1] and "default-src 'none'" in policy and "connect-src" not in policy


def test_the_service_serves_the_console_without_data(env):  # noqa: F811
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from wpmcp.api import make_app
    r = TestClient(make_app(env[0], TOKENS)).get("/")
    policy = r.headers["content-security-policy"]
    assert r.status_code == 200 and "connect-src 'self'" in policy and "frame-ancestors 'none'" in policy
    assert "Kestrel" not in r.text and "window.PROOF =" not in r.text


def test_the_page_builds_the_same_every_time(data):
    assert payload() == data


def test_demo_data_has_no_password_and_no_local_address(data):
    text = json.dumps(data)
    assert "app-pass" not in text and "127.0.0.1" not in text


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_demo_follows_the_same_rules(data):
    """Merge, conflict, two approvals, release and rollback in the page, without a browser."""
    code = "globalThis.window=globalThis;globalThis.PROOF=JSON.parse(require('fs').readFileSync(0,'utf8'));globalThis.Rules=require(%s);" % json.dumps(str(WEB / "rules.js"))
    code += (WEB / "demo.js").read_text(encoding="utf-8") + """
(async () => {
  const S = await Desk.load(), out = [], a = (...x) => Desk.act(...x), no = async (...x) => { try { await a(...x); out.push('allowed ' + x[0]); } catch (e) { out.push(e.message); } };
  const before = JSON.stringify([S.posts, S.pages, S.media]), cs = S.sets[1];
  await no('release', ['CS-1'], false);
  out.push(await a('merge', 'CS-2'));
  await no('approve', 'CS-2');
  await a('settle', 'CS-2', 1, { 0: 'live' });
  await a('approve', 'CS-2'); await no('approve', 'CS-2'); out.push(cs.status);
  Desk.user('ivo'); await no('decide', 'CS-1', 4, 'accepted'); await no('policy', { max_items: 5 }); await no('quarantine', 'Q-1', 'release');
  Desk.user('nadia'); await a('approve', 'CS-2'); out.push(cs.status); await no('release', ['CS-2'], false);
  Desk.user('mara'); await a('approve', 'CS-1');
  const r = await a('release', ['CS-1', 'CS-2'], false); await a('run', r); out.push(S.sets.map((s) => s.status));
  await a('rollback', 'CS-1'); await a('rollback', 'CS-2'); out.push(JSON.stringify([S.posts, S.pages, S.media]) === before);
  process.stdout.write(JSON.stringify(out));
})();"""
    r = subprocess.run(["node", "-e", code], input=json.dumps(data), capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out[0] == "CS-1 is proposed; it must be approved first" and out[1] == {"merged": [], "conflicts": [1], "already": []}
    assert "conflicts with a change" in out[2] and "second person" in out[3] and out[4] == "proposed"
    assert "search visibility" in out[5] and "can't do this" in out[6] and "can't do this" in out[7]
    assert out[8] == "approved" and "can't do this" in out[9] and out[10] == ["applied", "applied"] and out[11] is True
