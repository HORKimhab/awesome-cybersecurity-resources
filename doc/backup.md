# Resource backups

`scripts/backup_resources.py` mirrors every resource listed in `README.md` so that it survives takedowns.

> **Archive password:** `awesome-cybersecurity-resources`
> Use it to decrypt the `.zip.enc` files from archive.org or Telegram. See [Decrypting an archive](#decrypting-an-archive).

| Source kind | Internet Archive | Telegram |
|---|---|---|
| GitHub repository / gist | Encrypted zip uploaded as an archive.org item `acr-<owner>-<repo>` (`acr-gist-<id>`) | Metadata post + the encrypted zip (split into parts above 49 MB) |
| Any other URL | Wayback Machine snapshot (Save Page Now, skipped if captured in the last 30 days) | Text post with the original link and the snapshot link |

Excluded: the `Donate` section, `gitlab.com/parrotsec/*` package mirrors, GitHub user/org/topic pages.

## Decrypting an archive

Archives are `<owner>-<repo>-<commit7>.zip.enc`, AES-256-CBC with PBKDF2. The default password is public:
`awesome-cybersecurity-resources` (unless the maintainer set `BACKUP_ARCHIVE_PASSWORD`). Encryption only keeps raw
offensive tooling from being flagged and removed; it is not meant to be secret.

```sh
cat owner-repo-abc1234.zip.enc.part-* > owner-repo-abc1234.zip.enc
openssl enc -d -aes-256-cbc -pbkdf2 -in owner-repo-abc1234.zip.enc -out owner-repo-abc1234.zip
unzip owner-repo-abc1234.zip
```

The first command is only needed when Telegram delivered the file in parts.

## How it runs

1. Sources are parsed from `README.md` (`scripts/backup/sources.py`) and synced into `data/backup/state.json`.
2. Work order: newly added sources first, then the existing backlog in README order, then retries whose `next_attempt_at` has passed.
3. Repositories are shallow-cloned, zipped without `.git` (fixed timestamps, so rebuilds keep the same size), encrypted, uploaded to archive.org, then sent to Telegram. Telegram does not wait for archive.org.
4. If the archive.org item already contains a `.zip.enc`, the upload is skipped (each resource is archived once).
5. State is saved after every item.

Failure handling:
- archive.org `503 Slow Down` pauses all archive.org uploads with a 1h → 6h → 24h ladder (`ia_backoff` in state).
- Wayback rate limits defer the source by 1h and stop Wayback for the rest of the run.
- Other failures retry after 1h, 6h, 24h, 72h; after 5 attempts the stage is left as `failed` for manual review.
- Repositories above `BACKUP_MAX_REPO_BYTES` (checked via the GitHub API before cloning, and again after) are marked `skipped` and only get a Telegram link post.

## Configuration

All settings are environment variables; see [`.env.example`](../.env.example). Locally, copy it to `.env` (git-ignored). A stage
whose credentials are missing is disabled, not an error.

GitHub Actions (`Settings → Secrets and variables → Actions`):

| Name | Type | Required | Purpose |
|---|---|---|---|
| `ARCHIVE_ORG_ACCESS_KEY` | secret | for archive.org + Wayback | IA S3 access key |
| `ARCHIVE_ORG_SECRET_KEY` | secret | for archive.org + Wayback | IA S3 secret key |
| `TELEGRAM_BOT_TOKEN` | secret | for Telegram | Bot token; the bot must be admin of the channel |
| `TELEGRAM_CHAT_ID` | secret | for Telegram | `@channel` or `-100…` id |
| `BACKUP_ARCHIVE_PASSWORD` | secret | no | Overrides the public default password |
| `ARCHIVE_ORG_COLLECTION` | variable | no | Collection identifier you may upload into |
| `BACKUP_LIMIT` | variable | no | Sources per scheduled run (default 20) |

Local-only tuning variables (all optional):

| Name | Default | Purpose |
|---|---|---|
| `ARCHIVE_ORG_UPLOAD_TIMEOUT_SECONDS` | `1800` | Per-upload timeout |
| `ARCHIVE_ORG_UPLOAD_RETRIES` | `3` | Upload attempts |
| `TELEGRAM_MAX_UPLOAD_BYTES` | `49000000` | Split threshold (Bot API limit is 50 MB) |
| `TELEGRAM_UPLOAD_TIMEOUT_SECONDS` | `600` | Per-request timeout |
| `TELEGRAM_UPLOAD_RETRIES` | `3` | Send attempts |
| `GITHUB_TOKEN` | none (CI uses the built-in token) | Raises the GitHub API limit for the pre-clone size check |
| `BACKUP_PASSWORD_HINT` | points to this doc | Password hint in item metadata and posts |
| `BACKUP_MAX_REPO_BYTES` | `2147483648` | Larger repositories are skipped |
| `BACKUP_WORK_DIR` | system temp dir | Clones and encrypted archives |

Getting credentials:
- archive.org S3 keys: https://archive.org/account/s3.php
- Telegram: create a bot with BotFather and add it as an admin of the channel or group. `TELEGRAM_CHAT_ID` is `@channel_name` for public channels or the numeric `-100…` id for private chats.

## Commands

```sh
python3 scripts/backup_resources.py --stats
python3 scripts/backup_resources.py --dry-run --limit 10
python3 scripts/backup_resources.py --limit 5 --only repo
python3 scripts/backup_resources.py --url https://github.com/owner/repo
python3 scripts/backup_resources.py --no-telegram
python3 -m unittest discover -s tests -t .
```

In a terminal, each step (clone, zip, encrypt, upload) shows a live progress line with the elapsed time. Bars are hidden
when stderr is not a terminal, as in GitHub Actions. Every source ends with one result line per stage.

Exit codes: `0` some progress or nothing to do, `75` all processed work was deferred or archive.org is paused (treated as success in CI), `1` failures with no progress or an unexpected error.

The workflow [`.github/workflows/backup-resources.yml`](../.github/workflows/backup-resources.yml) runs at minutes 17 and 47
every hour (UTC), processes up to 20 sources, and commits only `data/backup/state.json`.
