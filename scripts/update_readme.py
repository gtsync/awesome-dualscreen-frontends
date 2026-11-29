from __future__ import annotations

import html
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests
import yaml
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "data" / "applications.yml"
README = ROOT / "README.md"
SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "dual-screen-directory-bot/1.0 (+https://github.com)",
    "Accept": "application/vnd.github+json",
})
if os.getenv("GITHUB_TOKEN"):
    SESSION.headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"

def get_json(url: str):
    response = SESSION.get(url, timeout=25)
    response.raise_for_status()
    return response.json()

def clean(value):
    if value is None:
        return None
    value = str(value).strip()
    return value or None

def github_metadata(repo: str):
    data = {}
    try:
        repo_info = get_json(f"https://api.github.com/repos/{repo}")
        data["stars"] = repo_info.get("stargazers_count")
        data["repo_updated"] = repo_info.get("pushed_at") or repo_info.get("updated_at")
        data["repo_url"] = repo_info.get("html_url")
        data["description"] = repo_info.get("description")
    except Exception as exc:
        data["github_error"] = str(exc)

    try:
        release = get_json(f"https://api.github.com/repos/{repo}/releases/latest")
        if release and not release.get("draft") and not release.get("prerelease"):
            data["github_version"] = clean(release.get("tag_name"))
            data["github_release_date"] = clean(release.get("published_at"))
            data["release_url"] = clean(release.get("html_url"))
    except requests.HTTPError as exc:
        # A 404 usually means no published release; tags are the fallback.
        try:
            tags = get_json(f"https://api.github.com/repos/{repo}/tags?per_page=1")
            if tags:
                data["github_version"] = clean(tags[0].get("name"))
                commit_sha = tags[0].get("commit", {}).get("sha")
                if commit_sha:
                    commit = get_json(f"https://api.github.com/repos/{repo}/commits/{commit_sha}")
                    data["github_release_date"] = clean(
                        commit.get("commit", {}).get("committer", {}).get("date")
                    )
        except Exception as tag_exc:
            data["github_release_error"] = str(tag_exc)
    except Exception as exc:
        data["github_release_error"] = str(exc)
    return data

def play_metadata(package: str):
    # This package reads publicly visible Google Play listing data; it is not an official Google API.
    try:
        from google_play_scraper import app as play_app
        item = play_app(package, lang="en", country="us")
        version = clean(item.get("version"))
        if version and version.lower() in {"varies with device", "varies"}:
            version = None
        return {
            "play_version": version,
            "play_updated": clean(item.get("updated")),
            "play_score": item.get("score"),
            "play_ratings": item.get("ratings"),
            "play_installs": clean(item.get("installs")),
            "icon": clean(item.get("icon")),
            "screenshots": item.get("screenshots") or [],
            "play_url": f"https://play.google.com/store/apps/details?id={package}",
        }
    except Exception as exc:
        return {"play_error": str(exc)}

def website_metadata(url: str):
    result = {"website": url}
    try:
        response = SESSION.get(url, timeout=25, allow_redirects=True)
        result["website_status"] = response.status_code
        result["website_final_url"] = response.url
        response.raise_for_status()
        soup = BeautifulSoup(response.text[:2_000_000], "html.parser")

        def meta(*selectors):
            for selector in selectors:
                tag = soup.select_one(selector)
                if tag:
                    value = tag.get("content") or tag.get("href")
                    if value:
                        return clean(value)
            return None

        result["website_title"] = (
            meta('meta[property="og:title"]', 'meta[name="twitter:title"]')
            or (soup.title.string.strip() if soup.title and soup.title.string else None)
        )
        result["website_image"] = meta(
            'meta[property="og:image"]', 'meta[name="twitter:image"]'
        )
        result["website_modified"] = meta(
            'meta[property="article:modified_time"]',
            'meta[name="last-modified"]',
            'meta[property="og:updated_time"]',
        )
        # JSON-LD dateModified is a useful fallback for sites that publish it.
        if not result["website_modified"]:
            for script in soup.select('script[type="application/ld+json"]'):
                try:
                    import json
                    payload = json.loads(script.string or script.get_text())
                    candidates = payload if isinstance(payload, list) else [payload]
                    for candidate in candidates:
                        if isinstance(candidate, dict) and candidate.get("dateModified"):
                            result["website_modified"] = clean(candidate["dateModified"])
                            break
                except Exception:
                    pass
                if result["website_modified"]:
                    break
    except requests.RequestException as exc:
        result["website_error"] = str(exc)
        result["website_status"] = getattr(getattr(exc, "response", None), "status_code", None)
    except Exception as exc:
        result["website_error"] = str(exc)
    return result

def link_status(url: str):
    try:
        response = SESSION.head(url, timeout=18, allow_redirects=True)
        if response.status_code in (405, 501):
            response = SESSION.get(url, timeout=18, allow_redirects=True, stream=True)
        return response.status_code
    except requests.RequestException:
        return None

def fmt_date(value):
    if not value:
        return "—"
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        return str(value)[:32]

def md_cell(value):
    return str(value or "—").replace("|", r"\|").replace("\n", " ")

def gather(app):
    item = dict(app)
    item.update(website_metadata(app["website"]))
    if app.get("github"):
        item.update(github_metadata(app["github"]))
    if app.get("play_store"):
        item.update(play_metadata(app["play_store"]))

    # Android Play Store version/update date takes precedence for Android listings.
    item["version"] = (
        item.get("play_version")
        or item.get("github_version")
        or item.get("website_version")
    )
    item["updated"] = (
        item.get("play_updated")
        or item.get("github_release_date")
        or item.get("website_modified")
        or item.get("repo_updated")
    )
    item["link_status"] = link_status(app["website"])
    # Prefer Play Store icon, then the official site's Open Graph image.
    item["image"] = item.get("icon") or item.get("website_image")
    return item

def screenshot_html(item):
    shots = item.get("screenshots") or []
    if not shots:
        return ""
    name = html.escape(item["name"])
    images = "\n".join(
        f'<a href="{html.escape(url, quote=True)}"><img src="{html.escape(url, quote=True)}" '
        f'alt="{name} screenshot" height="220"></a>'
        for url in shots[:6] if isinstance(url, str) and url.startswith("http")
    )
    if not images:
        return ""
    return f"\n<details><summary>{name} screenshots</summary>\n\n{images}\n\n</details>\n"

def render(data):
    apps = data["applications"]
    enriched = []
    for app in apps:
        print(f"Updating: {app['name']}", flush=True)
        enriched.append(gather(app))
        time.sleep(0.25)

    lines = [
        "# Android Frontends for Dual-Screen Devices",
        "",
        "A community-maintained directory of Android frontends and add-ons, with links to their official project pages.",
        "",
        "Metadata is refreshed automatically. Dual-screen support classifications are manually maintained.",
        "",
        "| Frontend | Native Dual-Screen Support? | Version | Updated | GitHub ⭐ | Play rating | Website |",
        "|:-|:-:|:-|:-:|:-:|:-:|:-|",
    ]

    for category in ("Frontends", "Add-Ons"):
        if category == "Add-Ons":
            lines.extend(["", "| **Add-Ons** | | | | | | |"])
        for item in enriched:
            if item.get("category") != category:
                continue
            version = item.get("version") or "—"
            if item.get("release_url") and item.get("version"):
                version = f"[{md_cell(version)}]({item['release_url']})"
            stars = f"{item['stars']:,}" if isinstance(item.get("stars"), int) else "—"
            rating = f"{item['play_score']:.1f}/5" if isinstance(item.get("play_score"), (int, float)) else "—"
            website = item["website"]
            link_label = "Website"
            if item.get("link_status") and item["link_status"] >= 400:
                link_label = f"Website ⚠️ {item['link_status']}"
            elif item.get("link_status") is None:
                link_label = "Website (unverified)"
            lines.append(
                f"| {md_cell(item['name'])} | {md_cell(item.get('dual_screen_support'))} "
                f"| {version} | {fmt_date(item.get('updated'))} | {stars} | {rating} "
                f"| [{link_label}]({website}) |"
            )

    lines.extend(["", "## Notes", ""])
    for note in data.get("notes", []):
        lines.append(f"- {note}")
    lines.extend([
        "",
        "## Screenshots",
        "",
        "Screenshots are shown when they are available from a public Google Play listing.",
        "",
    ])
    for item in enriched:
        lines.append(screenshot_html(item))
    lines.extend([
        "",
        "---",
        "",
        "<sub>Generated automatically from public GitHub, Google Play, and project website metadata. "
        "A dash means the source did not provide a value. Google Play metadata is best-effort and may "
        "occasionally be unavailable. Last generated: "
        + datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        + ".</sub>",
        "",
    ])
    README.write_text("\n".join(lines), encoding="utf-8")

def main():
    with CONFIG.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    render(data)
    print(f"Wrote {README}")

if __name__ == "__main__":
    main()
