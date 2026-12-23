# Run diffox on your own server

This sets up the whole product on a machine of yours: the server that takes GitHub's webhooks, the
worker that reviews, and the console where people sign in, save their API key and read their
reviews. The `diffox` package carries all three; the console is a build of
[its own repository](https://github.com/diffoxai/console), served by the server at `/console`.

If you only want reviews on your pull requests, the command line or the GitHub Actions workflow in
the [README](https://github.com/diffoxai/diffox#readme) is less work.

You need:

- a machine with Python 3.12 or newer, git and PostgreSQL
- an address for it that GitHub can reach over HTTPS (this page uses `https://reviews.example.com`)
- an Anthropic API key

## 1. Create a GitHub App

In your organization's settings (or your own): **Developer settings → GitHub Apps → New GitHub App**.

| Field | Value |
|---|---|
| Homepage URL | `https://reviews.example.com` |
| Callback URL | `https://reviews.example.com/api/v1/auth/callback`, which signs people in to the console |
| Callback URL, a second one | `https://reviews.example.com/callback`, which signs you in to [the admin panel](#the-admin-panel) |
| Setup URL | `https://reviews.example.com/welcome` |
| Webhook URL | `https://reviews.example.com/webhook` |
| Webhook secret | the output of `openssl rand -hex 32`; keep it for step 3 |

Permissions:

- Repository: **Contents**, **Issues**, **Pull requests** and **Commit statuses**, read and write.
  **Metadata**, read-only, comes with them.
- Organization: **Members**, read-only. The console asks it who manages an account.

Events: **Issue comment**, **Pull request**, **Pull request review comment**, **Pull request review
thread** and **Push**.

Then, on the App's page, note the **App ID** and the **Client ID**, generate a **client secret**, and
generate a **private key** (a `.pem` file).

## 2. Install the package

```sh
uv venv /srv/diffox/venv --python 3.12
uv pip install --python /srv/diffox/venv/bin/python "diffox[service]"
```

The commands below are in `/srv/diffox/venv/bin`.

## 3. Settings

The server reads its settings from the environment. Two files keep the worker's secrets away from
the process the internet reaches. `server.env`, for every process:

```sh
DATABASE_URL=postgresql:///diffox
GITHUB_APP_ID=...
GITHUB_APP_PRIVATE_KEY_PATH=/srv/diffox/app.pem
GITHUB_WEBHOOK_SECRET=...
GITHUB_CLIENT_ID=...
GITHUB_CLIENT_SECRET=...
DIFFOX_SESSION_SECRET=...
DIFFOX_PUBLIC_URL=https://reviews.example.com
DIFFOX_KEY_VAULT_PUBLIC_KEY_PATH=/srv/diffox/vault-public.pem
DIFFOX_COMMENT_V2_REPOS=*
```

`worker.env`, for the worker alone:

```sh
ANTHROPIC_API_KEY=...
DIFFOX_KEY_VAULT_PRIVATE_KEY_PATH=/srv/diffox/vault-private.pem
```

- **The sign-in** needs the client ID, the client secret and the session secret, which is another
  `openssl rand -hex 32`. Without all three the server runs and reviews, and nobody can sign in to
  the console.
- **`DIFFOX_PUBLIC_URL`** is the address people and GitHub use. The console's sign-in returns there
  and the links and pictures in review comments point there. It has to be `https://`, except on
  `localhost`; with the sign-in set up, the server does not start on any other. Left out, the server
  takes itself for `https://diffox.ai` and says so when it starts, and nobody can sign in to yours.
- **The worker's `ANTHROPIC_API_KEY`** has to be set for the worker to start. Reviews run on the key
  each account saves in the console, and an account with no key waits until it saves one.
- **`DIFFOX_COMMENT_V2_REPOS=*`** gives every repository the review comment the README shows.

The keys people save are sealed with a key pair of yours: the server can seal one, and only the
worker can open it. Make the pair, and let only the worker's user read the private half:

```sh
(umask 077 && openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out /srv/diffox/vault-private.pem)
openssl pkey -in /srv/diffox/vault-private.pem -pubout -out /srv/diffox/vault-public.pem
```

`python -m diffox.service.vault`, run with a process's settings, says which halves that process has
and whether they are a pair.

## 4. Start it

Create the database, then its tables:

```sh
createdb diffox
diffox-migrate
```

Keep these two running, with whatever keeps a service running on your machine (systemd, for
example):

| Command | What it does |
|---|---|
| `diffox-service` | takes the webhooks and serves the API and the console, on `127.0.0.1:8000` |
| `diffox-worker --handler diffox.service.handler:review_delivery` | reviews the queued pull requests, one at a time |

Several workers may run side by side. Each account still gets one review at a time until
`DIFFOX_IN_FLIGHT_PER_INSTALLATION` says more.

And these on a timer:

| Command | How often | What it does |
|---|---|---|
| `diffox-reconcile` | hourly | asks GitHub to send again any webhook the server missed |
| `diffox-thumbs` | hourly | reads the 👍 and 👎 on review comments |

`diffox-service` listens on this machine only, so put a proxy with a certificate in front of it. With
[Caddy](https://caddyserver.com), which also gets the certificate, the whole configuration is:

```
reviews.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

Another proxy has to run on the same machine and pass on the `Host` and `X-Forwarded-Proto` headers.

## 5. Open the console

1. Install your App on an account: **Install App**, on the App's page. GitHub then sends you to the
   console.
2. Sign in with GitHub.
3. Save an Anthropic API key when the console asks for one.
4. Open a pull request.

Each account's people see that account, and those who manage it on GitHub can change its settings.

## The admin panel

Your server has a panel for the person who runs it, at `/admin`. It lists the accounts that installed
your App and lets a waiting one in, and it shows the review queue, what the models cost and who
changed what. For a review it shows how it ran, what it cost and how many findings it had. The findings
themselves are not there: an account's people read them in the console and on the pull request. The
panel reads your own database and sends nothing to diffox.ai.

There is no panel until you say who may open it, by GitHub user ID: a number, not the login. This
prints yours:

```sh
curl -s https://api.github.com/users/<your login> | grep '"id"'
```

Put it in `server.env` and restart `diffox-service`:

```sh
DIFFOX_OPERATORS=1234567
```

Then open `https://reviews.example.com/admin` and sign in with GitHub. Several IDs are separated by
commas. Anybody else who signs in is sent to the console.

The people you name can read the reviews and findings of every account on your server, so tell your
users who they are.

## More settings

Off until you set them. The lists take `owner/repo` names separated by commas, or `*` alone for
every repository.

| Setting | What it turns on |
|---|---|
| `DIFFOX_ULTRA_SELECTABLE=1` | an account can choose diffox ultra |
| `DIFFOX_ASK_REPOS` | questions about a repository, in the console |
| `DIFFOX_SCAN_REPOS` | the console's security checks: dependencies, secrets and agent configuration |
| `DIFFOX_CODE_SCAN_REPOS` | the console's code scan, in repositories that also have the security checks |
| `DIFFOX_OPEN_SIGNUP=0` | a new installation waits until you let it in |

- The dependency check runs [osv-scanner](https://github.com/google/osv-scanner), which you install
  yourself, version 2.7.0 exactly. Set `DIFFOX_OSV_DB_DIR` to a folder for its database and run
  `diffox-osv-refresh` daily.
- `diffox-installations` lists the accounts and changes one's status:
  `diffox-installations --set <installation id> allowed`.
- `src/diffox/service/settings.py` describes every setting.

## Upgrades and backups

To upgrade, stop the workers, install the new version, run `diffox-migrate`, and start everything
again. The migration takes locks a running review holds, which is why the workers stop first.

Up to version 0.211 the admin panel also opened with a password, `DIFFOX_ADMIN_TOKEN`. Later versions
do not read it: set `DIFFOX_OPERATORS` before you upgrade, and delete the old line afterwards.

Back up the database and `vault-private.pem`. Without that file the saved API keys cannot be opened,
and each account has to save its key again.

## From a checkout

The console is not in this repository. `deploy/console.pin` names the build that goes with it, and
this puts it where the package takes it from:

```sh
python3 tools/console_fetch.py
uv pip install --python /srv/diffox/venv/bin/python ".[service]"
```

Without the first line the server installs and reviews, and `/console` answers 404. The packages up
to 0.209 have no console either.

To work on the console itself, run it from its own repository and add its address to
`DIFFOX_CONSOLE_ORIGINS`, comma-separated, beside your server's own.
