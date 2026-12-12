"""Read frontends.yml, look up the latest version for each entry, write docs/data.json.

A failed lookup never wipes data: the previous value is kept and `error` is set.
"""
import json
import os
import re
import sys
from html import unescape
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "frontends.yml"
OUT = ROOT / "docs" / "data.json"

http = requests.Session()
http.headers["User-Agent"] = "dualscreen-frontends-bot/1.0"
GH_HEADERS = {"Accept": "application/vnd.github+json"}
if os.environ.get("GITHUB_TOKEN"):
    GH_HEADERS["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"


def github(owner_repo):
    base = f"https://api.github.com/repos/{owner_repo}"
    # Newest release, prereleases included (many hobby projects only publish those).
    r = http.get(f"{base}/releases?per_page=1", headers=GH_HEADERS, timeout=20)
    r.raise_for_status()
    rel = r.json()
    if rel:
        return {
            "version": rel[0].get("tag_name") or rel[0].get("name"),
            "updated": rel[0].get("published_at"),
        }
    # No releases: try tags, then fall back to last push date.
    r = http.get(f"{base}/tags?per_page=1", headers=GH_HEADERS, timeout=20)
    r.raise_for_status()
    tags = r.json()
    meta = http.get(base, headers=GH_HEADERS, timeout=20)
    meta.raise_for_status()
    meta = meta.json()
    return {
        "version": tags[0]["name"] if tags else None,
        "updated": meta.get("pushed_at"),
        "archived": bool(meta.get("archived")),
    }


def play(package):
    from google_play_scraper import app

    d = app(package, lang="en", country="us")
    version = d.get("version")
    if version in (None, "", "Varies with device"):
        version = None
    updated = d.get("updated")
    if updated:
        updated = datetime.fromtimestamp(updated, tz=timezone.utc).isoformat()
    return {"version": version, "updated": updated}


def visible_text(html):
    """Drop scripts/styles/tags so regexes match what a person sees on the page."""
    html = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", html)
    html = re.sub(r"(?s)<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", unescape(html))


def web(entry):
    url = entry.get("version_url") or entry["url"]
    r = http.get(url, timeout=30)
    r.raise_for_status()
    text = r.text if entry.get("raw") else visible_text(r.text)
    m = re.search(entry["version_regex"], text)
    if not m:
        raise ValueError(f"version_regex did not match on {url}")
    updated = None
    if entry.get("date_regex"):
        d = re.search(entry["date_regex"], text)
        updated = d.group(1) if d else None
    return {"version": m.group(1), "updated": updated}


def lookup(entry):
    if entry.get("source") == "none":
        return {}
    if entry.get("version_regex"):
        return web(entry)
    u = urlparse(entry["url"])
    if u.netloc in ("github.com", "www.github.com"):
        parts = [p for p in u.path.split("/") if p]
        if len(parts) >= 2:
            return github("/".join(parts[:2]))
    if u.netloc == "play.google.com":
        pkg = parse_qs(u.query).get("id", [None])[0]
        if pkg:
            return play(pkg)
    return {}


def main():
    cfg = yaml.safe_load(SRC.read_text(encoding="utf-8"))
    previous = {}
    if OUT.exists():
        old = json.loads(OUT.read_text(encoding="utf-8"))
        for s in old.get("sections", []):
            for e in s["entries"]:
                previous[e["name"]] = e

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    failures = 0
    sections = []
    for s in cfg["sections"]:
        out = []
        for e in s["entries"]:
            row = {k: e[k] for k in ("name", "dual", "url", "footnote") if k in e}
            old = previous.get(e["name"], {})
            try:
                found = lookup(e)
                row["version"] = found.get("version") or old.get("version")
                row["updated"] = found.get("updated") or old.get("updated")
                if found.get("archived"):
                    row["archived"] = True
            except Exception as ex:  # keep going, keep old data
                failures += 1
                print(f"WARN {e['name']}: {ex}", file=sys.stderr)
                row["version"] = old.get("version")
                row["updated"] = old.get("updated")
                row["error"] = str(ex)[:200]
            out.append(row)
        sections.append({"title": s["title"], "entries": out})

    data = {"footnotes": cfg.get("footnotes", {}), "sections": sections}
    # Only bump the timestamp when something real changed, so the bot doesn't
    # commit every day for nothing (and the schedule stays alive via real commits).
    if OUT.exists():
        old = json.loads(OUT.read_text(encoding="utf-8"))
        if {k: old.get(k) for k in data} == data:
            data["checked"] = old.get("checked", now)
        else:
            data["checked"] = now
    else:
        data["checked"] = now
    OUT.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"done, {failures} lookup failure(s)")


if __name__ == "__main__":
    main()
