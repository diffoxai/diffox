<h1 align="center">diffox</h1>

<p align="center">
  <b>A code review and security agent for pull requests.</b><br>
  Open source and free. It runs on your own API key.
</p>

<p align="center">
  <a href="https://pypi.org/project/diffox/"><img src="https://img.shields.io/pypi/v/diffox?color=035135&label=PyPI" alt="PyPI version"></a>
  <a href="https://github.com/diffoxai/diffox/actions/workflows/ci.yml"><img src="https://github.com/diffoxai/diffox/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/diffoxai/diffox/blob/main/LICENSE"><img src="https://img.shields.io/badge/licence-Apache--2.0-035135" alt="Licence: Apache-2.0"></a>
  <img src="https://img.shields.io/badge/python-3.12%2B-035135" alt="Python 3.12 or newer">
</p>

<p align="center">
  <a href="https://diffox.ai">Website</a> ·
  <a href="https://diffox.ai/docs">Docs</a> ·
  <a href="https://github.com/diffoxai/diffox#quick-start">Quick start</a> ·
  <a href="https://github.com/diffoxai/diffox#review-pull-requests-in-github-actions">GitHub Actions</a> ·
  <a href="https://diffox.ai/blog">Blog</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://github.com/diffoxai/diffox/raw/main/.github/assets/review-dark.png">
    <img src="https://github.com/diffoxai/diffox/raw/main/.github/assets/review-light.png" width="560" alt="The diffox fox looking over a review on a pull request: one blocking finding in README.md, under the line it is about, with a suggested change">
  </picture>
</p>

---

diffox reads a pull request and the repository at its head commit, and writes a few review
comments. A Claude model does the reading through read-only tools: it can list, search and read
files, and nothing else. Each comment is about a problem the model confirmed in code it read, and
sits under the line it is about.

## What a review looks like

- **One summary.** The verdict first, then the findings by file, and what it actually read.
- **Only what breaks something.** Critical findings and warnings. No style, naming or "consider
  also" comments.
- **Under the exact line.** Each finding is a comment on its own diff line: what is wrong, why,
  and what to change.
- **Your commit.** A suggestion GitHub applies with one click, committed as you.
- **Learns from your team.** Through the App, a finding your team gave a 👎 is not written again in
  that repository while its line is unchanged.
- **Never a gate.** Its status is never red; your team merges when it decides.

## Four ways to run it

| | You need | It runs on |
|---|---|---|
| **The GitHub App** | the App from [diffox.ai](https://diffox.ai) and your API key, saved in its console | diffox.ai |
| **The command line** | `uv tool install diffox` and `ANTHROPIC_API_KEY` | your machine |
| **GitHub Actions** | [the workflow below](https://github.com/diffoxai/diffox#review-pull-requests-in-github-actions) and a repository secret | your CI runner |
| **Your own server** | PostgreSQL and a GitHub App of your own | your server |

The App is the quickest: install it, add your key (currently Anthropic) in the console, and open
a pull request.

## Quick start

You need Python 3.12 or newer, git, and an API key (currently Anthropic).

```sh
uv tool install diffox             # or: pip install diffox
export ANTHROPIC_API_KEY=...       # or put it in a .env file in the working directory

cd your-repository
diffox prepare --base main --head HEAD | diffox review --arm look --format rdjson
```

`diffox prepare` reads the change between two refs from git and prints it as JSON;
`diffox review` reviews it. To see what a review would be given without calling a model (no key
needed), add `--dry-run` to `diffox review`.

Each release of this repository is published to PyPI under the same number. To run the code as it
is in a checkout instead, install from the checkout: `uv tool install .` or `pip install .`.

## Usage

`--arm` picks the edition:

- `--arm look`: diffox, on Claude Haiku 5.5
- `--arm look-ultra`: diffox ultra, on Claude Sonnet 5.6

`--format` picks the output:

- `martian` (the default): the engine's own JSON
- `rdjson` and `rdjsonl`: [reviewdog](https://github.com/reviewdog/reviewdog)'s formats, for
  posting inline comments
- `sarif`: SARIF 2.1.0, for GitHub code scanning and other dashboards

`diffox review --help` lists the other options, among them `--fail-level`, which makes the
command exit non-zero when a comment reaches a given severity.

If the repository has an `AGENTS.md` or `CLAUDE.md`, or a `REVIEW.md` at its root, the reviewer
reads the rules in it. The first review of a file in a given language downloads that language's
tree-sitter grammar into your user cache.

## Review pull requests in GitHub Actions

This workflow reviews each pull request and posts the comments with reviewdog. Store your key
as the repository secret `ANTHROPIC_API_KEY`.

```yaml
name: diffox
on:
  pull_request:

permissions:
  contents: read
  pull-requests: write

jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0
          persist-credentials: false
      - uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2
        with:
          python-version: "3.12"
      - uses: reviewdog/action-setup@d8a7baabd7f3e8544ee4dbde3ee41d0011c3a93f # v1.5.0
      - name: review
        env:
          ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
          REVIEWDOG_GITHUB_API_TOKEN: ${{ secrets.GITHUB_TOKEN }}
          BASE_SHA: ${{ github.event.pull_request.base.sha }}
          HEAD_SHA: ${{ github.event.pull_request.head.sha }}
        run: |
          uv tool install diffox
          diffox prepare --base "$BASE_SHA" --head "$HEAD_SHA" \
            | diffox review --arm look --format rdjson \
            | reviewdog -f=rdjson -reporter=github-pr-review -filter-mode=added
```

Pull requests from forks get no secrets, so this job has no key for them and reviews nothing.
Do not switch to `pull_request_target` to get around that: it would run with your secrets over
code nobody has reviewed yet.

## The server

<details>
<summary>The server behind the hosted App, and how it runs</summary>

<br>

`src/diffox/service` is the server behind the hosted App. It takes the App's webhooks, queues each
pull request, reviews it with the engine and posts the review on the pull request. It also serves
the HTTP API (`/api/v1`) that the console at diffox.ai reads.

It installs with the `service` extra (`pip install "diffox[service]"`) and needs PostgreSQL and a
GitHub App of your own. It will not start without `DATABASE_URL`, `GITHUB_WEBHOOK_SECRET` and
`GITHUB_APP_ID`. The worker also checks for the App's private key (`GITHUB_APP_PRIVATE_KEY_PATH`)
and an Anthropic key of the server's own (`ANTHROPIC_API_KEY`) before it starts.

Each account's reviews run on that account's own Anthropic key, saved through the API; an account
with no key waits until it saves one. The server keeps those keys sealed with an RSA key pair:
`diffox-service` gets the public half (`DIFFOX_KEY_VAULT_PUBLIC_KEY_PATH`) and can only seal,
`diffox-worker` gets the private half (`DIFFOX_KEY_VAULT_PRIVATE_KEY_PATH`) and opens them
(`src/diffox/service/vault.py`).

It runs as these commands:

- `diffox-migrate` applies the database schema. Run it before the first start, and after an
  upgrade that changes `schema.sql` with the workers stopped: it takes locks a running review
  holds.
- `diffox-service` serves the webhooks and the API on `127.0.0.1:8000`, for a TLS proxy in front
  of it.
- `diffox-worker --handler diffox.service.handler:review_delivery` takes the queued pull requests
  and reviews them.
- `diffox-reconcile`, hourly, asks GitHub to send again any webhook the server did not receive.
- `diffox-thumbs`, hourly, reads the 👍 and 👎 reactions on review comments.
- `diffox-osv-refresh`, daily, refreshes the vulnerability database the dependency check reads.
- `diffox-installations` lists the App's installations and changes one's status.

The dependency check runs the `osv-scanner` binary, which has to be installed on the server.
Some features are off until a setting names the repositories they run for, as a comma-separated
list of `owner/repo` names or `*` alone for every repository: `DIFFOX_ONE_BLOCK_REPOS`,
`DIFFOX_COMMENT_V2_REPOS`, `DIFFOX_ASK_REPOS`, `DIFFOX_SCAN_REPOS` and `DIFFOX_CODE_SCAN_REPOS`.
`src/diffox/service/settings.py` describes each setting.

A guide to running your own instance (the App's permissions and events, the services and timers,
backups) is not published yet.

</details>

## Development

<details>
<summary>Run the tests and the linter</summary>

<br>

```sh
uv sync --locked --extra dev --extra service
uv run pytest -q
uvx ruff check src
```

The tests need no API key and never call a model. The server's database tests need a PostgreSQL
they can create databases in, named by `DATABASE_URL_TEST` (CI uses `postgresql:///postgres`, the
runner's own); without it they skip and say so.

</details>

## Status

Early. The engine, its command line and the server are here. The diffox.ai website and its
console are not, and neither is the guide to running your own server.

## Licence

Apache License 2.0; see [LICENSE](https://github.com/diffoxai/diffox/blob/main/LICENSE). Third-party notices are in [NOTICE](https://github.com/diffoxai/diffox/blob/main/NOTICE).
The name "diffox" and the fox logo are not licensed under Apache-2.0.

## Security

Please report security problems privately, with the Security tab's "Report a vulnerability" or to
hello@diffox.ai; see [SECURITY.md](https://github.com/diffoxai/diffox/blob/main/SECURITY.md).
