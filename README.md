# threadstractormf

Hola, soy Sbtn, CEO y fundador de MFApplications. You want Threads media? Good. **threadstractormf** is the MFApplications extractor for Threads — a Python library and CLI that grabs photos, videos, and profile pics by stable `post_id`. No drama. No bloated ritual. You point it at a target, feed it cookies, and it ships files.

Part of the **ExtractorsMF / ScrapMF** family. Same family rules, same ruthless efficiency.

## What it pulls (and it pulls hard)

- Photos and videos from a public/profile feed.
- Profile picture (`--profile-pic-only` / `--include profile`).
- Full runs with a limit when you feel like being reasonable (`--limit`).

## What you need

- Python >= 3.10.
- Core deps: `httpx[http2]`, `pydantic`, `typer`, `rich`.
- Optional extras:
  - `browser`: `playwright` + `browser-cookie3` (browser cookie import + Playwright fallback paths).
  - `antibot`: `curl_cffi` for TLS impersonation (`--impersonate`).

> Threads can force a GraphQL template capture / DOM fallback through Playwright. If that path wakes up, the Python package is not enough — install the browser binary once:
>
> ```bash
> python -m playwright install chromium
> ```

## Install

```bash
uv pip install -e ".[dev]"                 # development checkout
pip install threadstractormf               # library + CLI
pip install 'threadstractormf[browser]'   # browser cookies + Playwright
pip install 'threadstractormf[antibot]'    # TLS impersonation (curl_cffi)
```

## Quickstart

Library:

```python
from threadstractormf import Threadscraper

scraper = Threadscraper(cookies="cookies.txt")
posts = scraper.get_posts("user", limit=20)
for post in posts:
    for media in post.media:
        scraper.download(media, dest="./dl", username=post.username, date_iso=post.datetime_iso)
scraper.download_profile_pic("user", dest="./dl")
```

CLI:

```bash
threadstractormf --cookies cookies.txt --dest ./dl @user
threadstractormf --cookies-from-browser brave --dest ./dl @user
threadstractormf --cookies cookies.txt --limit 50 --dest ./dl @user
threadstractormf --cookies cookies.txt --get-urls --dest ./dl @user
threadstractormf --cookies cookies.txt --include posts,profile --get-urls @user
threadstractormf --version
```

## Options that actually matter

### Target and authentication

| Option | Description | Default |
|---|---|---|
| `target` | Username (`@user`) or a Threads URL (`threads.net` / `threads.com`). | (required) |
| `--cookies`, `-c` | Netscape `cookies.txt` file. | — |
| `--cookies-from-browser` | Read cookies from a local browser DB: `brave`, `chrome`, or `firefox`. | — |
| `--impersonate` | TLS impersonation target via `curl_cffi` (e.g. `chrome`). Requires `antibot` extra. | none |

```bash
threadstractormf --cookies cookies.txt --dest ./dl @user
threadstractormf --cookies-from-browser brave --dest ./dl @user
threadstractormf --cookies cookies.txt --impersonate chrome --dest ./dl @user
```

> Cookies are secrets. Don't commit them. Don't bake them into images. Don't "just test it in prod". Use your head.

### What to download

| Option | Description | Default |
|---|---|---|
| `--limit`, `-l` | Maximum number of posts to process. | all |
| `--include`, `-i` | Content types to include (repeatable): `posts`, `profile`. | based on flags |
| `--exclude` | Content types to exclude: `posts`, `profile`. | — |
| `--photos-only` | Download photos only. | off |
| `--videos-only` | Download videos only. | off |
| `--profile-pic-only` | Download the profile picture only. | off |

```bash
threadstractormf --cookies cookies.txt --dest ./dl @user --limit 50
threadstractormf --cookies cookies.txt --include posts --exclude profile @user
threadstractormf --cookies cookies.txt --include posts,profile --get-urls @user
```

> When `--include` is passed, it takes precedence over `--profile-pic-only`. Dry run with explicit `profile` included also prints the avatar URL.

### Output and naming

| Option | Description | Default |
|---|---|---|
| `--dest`, `-d` | Output directory. | `./dl` |
| `--get-urls` | Print media URLs instead of downloading (dry run). | off |
| `--filename-template` | Filename template. Variables: `{post_id}`, `{media_id}`, `{username}`, `{category}`, `{subcategory}`, `{extension}`, `{date:%Y-%m-%d}`, `{num:02d}`, `{version}`, `{file_id}`. | `post_id` naming |
| `--directory-template` | Directory template. Variables: `{username}`, `{user}`, `{category}`, `{subcategory}`, `{scrapmf_root}` (legacy `{scarpmf_root}` also works). | `--dest` |
| `--archive` | Keep a download ledger at `<dest>/.archive` keyed by `(post_id, index)` so reruns skip already recorded media. | off |
| `--overwrite` | Overwrite existing files. | off |
| `--no-adopt-existing` | Do not adopt files already on disk under an older name. | off |

```bash
threadstractormf --cookies cookies.txt --dest ./dl @user --get-urls
threadstractormf --cookies cookies.txt --dest ./dl @user --archive
threadstractormf --cookies cookies.txt --dest ./dl @user \
  --directory-template "{scrapmf_root}/{category}/{username}/{subcategory}" \
  --filename-template "{date:%Y-%m-%d}_{post_id}_{num:02d}.{extension}"
```

### Limits and safety

| Option | Description | Default |
|---|---|---|
| `--cooldown` | Wait between downloads (ms). | `2000` |
| `--batch-cooldown` | Extra wait after every 100 downloads (ms). | `120000` |
| `--rps` | Requests per second for GraphQL API. | `0.5` |
| `--no-rate-limit` | Disable rate limits. Not recommended unless you enjoy problems. | off |
| `--stop-on-restriction` | Fail closed on site restrictions; no retries/fallback bypass. | off |
| `--verbose`, `-v` | Show progress messages. | off |

## Output contract (ScrapMF-friendly)

- **stdout**: one line per downloaded file or URL. Clean. Machine-readable.
- **stderr**: progress, warnings, and the final `summary — ...` line.
- **`--get-urls`**: dry run, prints URLs only (no downloads).
- **`--stop-on-restriction`**: if Threads throws a restriction/challenge, it stops hard with exit code 1.

## How NOT to use this (don't be that developer)

- **Don't drop the unique ID from filenames.** The default uses `post_id` for a reason. If your custom `--filename-template` removes `{post_id}` / `{media_id}` (for example `{username}.{extension}`), you are asking for collisions, overwrites, and chaos.
- **Don't expect `--archive` to save a bad naming scheme.** Archive dedupes by stable media identity, but your filename template still needs to make sense.
- **Don't use `--no-rate-limit` on big runs.** That's not "faster", that's how you get blocked.
- **Don't ignore `--stop-on-restriction` in unattended jobs.** If you need fail-closed behavior, turn it on.
- **Don't commit cookies.** Not in git, not in Docker images, not in logs. Secrets are secrets.
- **Don't confuse `--get-urls` with download mode.** It's a dry run. It prints URLs. It does not magically save files.

## Docker

Two images, two jobs. Pick the right weapon.

| | `slim` | `full` |
|---|---|---|
| Image | `ghcr.io/extractorsmf/threadstractormf:slim` | `ghcr.io/extractorsmf/threadstractormf:full` |
| Base | Alpine (light) | Debian slim (complete) |
| Includes | Core deps (`httpx`, `pydantic`, `typer`, `rich`) | Core + `browser-cookie3`, `curl_cffi`, Playwright support + system Chromium |
| Can do | Normal scrape/download via HTTP/GraphQL path, `--cookies cookies.txt`, `--get-urls`, archive/templates | Everything in `slim` + Playwright/Chromium fallback (template capture/DOM), `--impersonate`, more robust runs |
| Can't do | Playwright fallback/capture, `--impersonate`, browser extras | — (heavier image) |

> In containers, mount a `cookies.txt` file. `--cookies-from-browser` usually won't work inside a container because your browser lives on the host.

### `slim` example

```bash
docker run --rm \
  -v "$PWD/cookies.txt:/cookies.txt:ro" \
  -v "$PWD/dl:/dl" \
  ghcr.io/extractorsmf/threadstractormf:slim \
  --cookies /cookies.txt --dest /dl @usuario
```

### `full` example

```bash
docker run --rm \
  -v "$PWD/cookies.txt:/cookies.txt:ro" \
  -v "$PWD/dl:/dl" \
  ghcr.io/extractorsmf/threadstractormf:full \
  --cookies /cookies.txt --dest /dl @usuario
```

With impersonation (`full` only):

```bash
docker run --rm \
  -v "$PWD/cookies.txt:/cookies.txt:ro" \
  -v "$PWD/dl:/dl" \
  ghcr.io/extractorsmf/threadstractormf:full \
  --cookies /cookies.txt --impersonate chrome --dest /dl @usuario
```

## Development

```bash
uv run --extra dev pytest -q
uv run --extra dev ruff check .
uv run --extra dev mypy threadstractormf scripts
```

## License

GPL-3.0-only. Ship fast. Keep it efficient.

---

Created by **mfapplications** ([@sbtn_mf](https://www.instagram.com/sbtn_mf)).

## Support

If you find threadstractormf useful, you can support its development:

[![Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/mfapplications)

- Ko-fi: https://ko-fi.com/mfapplications

Development isn't about why. It's about why not. Now go archive something.
