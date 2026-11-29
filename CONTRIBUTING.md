# Project maintenance

## Local setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python scripts/update_readme.py
```

Set `GITHUB_TOKEN` to a GitHub personal access token with public repository read access if you want a higher REST API rate limit locally. GitHub Actions uses its built-in token.

## Add or edit an application

Edit `data/applications.yml`. Each application can have:

- `name`
- `category`: `Frontends` or `Add-Ons`
- `dual_screen_support`: manually curated value
- `website`: canonical destination shown in the directory
- `github`: optional `owner/repository`
- `play_store`: optional Google Play package ID

The updater prefers Play Store version and update date for Android listings, then GitHub release/tag metadata. It preserves manual classifications.

## Automation

The workflow runs weekly and supports manual dispatch from the Actions tab. Ensure the repository's Actions settings permit the workflow token to read and write repository contents.
