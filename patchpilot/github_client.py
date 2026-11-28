"""Minimal GitHub client: read an issue, open a PR on the user's OWN repo.

Read paths are safe to use. PR creation is gated behind an explicit flag and
must only target repositories the user owns and has approved for this use.
Token comes from PATCHPILOT_GITHUB_TOKEN or GITHUB_TOKEN in the environment.
"""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request

API = "https://api.github.com"


class GitHubError(Exception):
    pass


def _request(method: str, path: str, token: str, payload=None):
    url = path if path.startswith("http") else API + path
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r) if r.length != 0 else {}
    except urllib.error.HTTPError as e:
        raise GitHubError(f"{method} {url}: HTTP {e.code} "
                          f"{e.read().decode(errors='replace')[:300]}")


def get_token() -> str:
    tok = os.environ.get("PATCHPILOT_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not tok:
        raise GitHubError("set PATCHPILOT_GITHUB_TOKEN or GITHUB_TOKEN")
    return tok


def fetch_issue(owner: str, repo: str, number: int, token: str = None) -> dict:
    token = token or get_token()
    d = _request("GET", f"/repos/{owner}/{repo}/issues/{number}", token)
    return {"title": d["title"], "body": d.get("body") or "",
            "number": d["number"], "url": d["html_url"]}


def fetch_file(owner: str, repo: str, path: str, ref: str = None,
               token: str = None) -> str:
    token = token or get_token()
    q = f"?ref={ref}" if ref else ""
    d = _request("GET", f"/repos/{owner}/{repo}/contents/{path}{q}", token)
    return base64.b64decode(d["content"]).decode()


def create_pr(owner: str, repo: str, branch: str, base: str, title: str,
              body: str, token: str = None, allow: bool = False) -> dict:
    """Open a PR. `allow` must be passed True explicitly; this is a
    deliberate speed bump so PRs are never opened as a side effect.
    Only ever use this on the user's own, approved repositories."""
    if not allow:
        raise GitHubError("PR creation requires allow=True (explicit opt-in)")
    token = token or get_token()
    d = _request("POST", f"/repos/{owner}/{repo}/pulls", token, {
        "title": title, "head": branch, "base": base, "body": body,
    })
    return {"number": d["number"], "url": d["html_url"]}
