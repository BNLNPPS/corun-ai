# Deployment & Operations

## Infrastructure

- **Host:** epic-devcloud.org (EC2)
- **Web path:** `/doc/` (Apache mod_wsgi, separate WSGI daemon process)
- **Database:** PostgreSQL (database: `corun`)
- **Worker:** supervisord-managed daemon
- **Venv:** `/var/www/corun-ai/.venv`
- **Code:** `/var/www/corun-ai/` (deployed from `/home/admin/github/corun-ai/`)

## Services

### Apache (web app)

Serves the Django web UI at `/doc/`. WSGI subpath deployment via `wsgi_subpath.py`.

- Apache instance: ePIC's own, `apache2@epic` on 127.0.0.1:8444 behind Caddy, holding only epic-devcloud.org
  (tjrepo `ops/ec2dev/caddy/README.md` § The two Apache instances)
- Config: `/etc/apache2-epic/sites-enabled/epic-devcloud.conf`, managed in tjrepo `ops/ec2dev/apache-epic/`
- Logs: `/var/log/apache2-epic/epic-devcloud_*.log`
- Restart: `touch /var/www/corun-ai/src/corun_project/wsgi_subpath.py` restarts corun-ai's daemon group alone. Never reload
  Apache for it: the same instance serves swf-remote's `/prod`, and a reload restarts both.

### Job Worker (supervisord)

Runs `/var/www/corun-ai/worker.py` and polls for queued jobs.

- Config: `/etc/supervisor/conf.d/corun-worker.conf`
- Logs: `/var/log/corun-ai/worker.log` (stdout+stderr via supervisord)
- Status: `sudo supervisorctl status corun-worker`
- Restart: `sudo supervisorctl restart corun-worker`
- Stop: `sudo supervisorctl stop corun-worker`

## Deploy Procedure

```bash
# 1. Deploy code. The script rsyncs, runs collectstatic, restarts the web app,
#    and restarts the worker. It refuses to run while jobs are queued or
#    running — the worker restart would orphan them (worker.py marks any
#    queued/running job failed on startup). --force deploys anyway,
#    killing those jobs.
cd /home/admin/github/corun-ai
./deploy/update_from_dev.sh

# 2. If models changed, run migrations
cd /var/www/corun-ai
.venv/bin/python src/manage.py migrate
```

## Worker configuration & secrets

Supervisord starts the worker with a near-empty environment — only `HOME` and
`LANG` (see `environment=` in the worker config). Every other setting comes from
`src/.env`, read by **python-decouple**: `config()` (AutoConfig) walks up from
`settings.py` (`src/corun_project/`) and loads the first `.env` it finds, which
is `src/.env`. That file is gitignored (`**/.env`) and excluded from the deploy
rsync, so it is **prod-local and survives deploys** — there is no `.env` in
`/var/www/corun-ai/` itself; the operative file is
`/var/www/corun-ai/src/.env`. To add or change a secret: edit that file in
place, then `sudo supervisorctl restart corun-worker` (decouple reads it once at
import). The process environment is not the source of truth — `ps`/`/proc`
will show only `HOME`/`LANG`.

### swf-testbed MCP access

The `swf-testbed` entry in `MCP_SERVERS` (`src/corun_app/models.py`) is an HTTP
MCP server at `https://epic-devcloud.org/prod/mcp/`, the swf-remote relay of the
swf-monitor MCP endpoint. Claude Code 2.1.304 and later refuse the certificate
chain of the monitor's own address on pandaserver02 (`CERT_REJECTED`). The
relay serves every monitor tool except `ai_decide_proposal` and
`epic_register_ai_assessment`; the production-side harness registers
assessments, so a job needs neither.

```bash
CORUN_SWF_MCP_TOKEN=<swf-remote per-user token>
CORUN_SWF_MCP_URL=https://epic-devcloud.org/prod/mcp/   # the default
```

The token is created on the account tokens page
(`https://epic-devcloud.org/prod/account/tokens/`) and set in `src/.env`.
Tools run as the token's user, the `claude-ec2dev` service account. swf-remote's
`scripts/issue_account_token.py` issues a token for that account and writes it
to `src/.env`:

```bash
/home/admin/github/swf-remote/scripts/issue_account_token.py --label corun-ai \
  --env-file /var/www/corun-ai/src/.env --name CORUN_SWF_MCP_TOKEN
```

Check the connection after a Claude Code update and after a change to the
address or token. The check runs the worker's Claude CLI in the job environment
and passes when a tool call returns a result:

```bash
cd /var/www/corun-ai
.venv/bin/python scripts/check_claude_mcp.py swf-testbed
```

Without a token every connect returns 401. The
Claude and Codex runners pass it to their CLI MCP configuration, and
`deepseek_runner` passes it to `streamablehttp_client`.

`worker.py:_build_ca_bundle()` builds the CA bundle that the runner
subprocesses and the job-completion callbacks to pandaserver02 use; the relay's
certificate verifies without it.

### Assessment MCP credentials

The production-assessment definitions may also select TJAI and GitHub. Their
credentials are worker-local configuration in `src/.env`:

```bash
CORUN_TJAI_MCP_URL=https://etaverse.com/tjai/mcp/
CORUN_TJAI_MCP_TOKEN=<TJAI MCP bearer>
CORUN_GITHUB_TOKEN=<GitHub service token>
```

Restart the worker after changing these values. The assessor's GitHub service
is a distinct `github-readonly` entry, so workflows using the existing
writable `github` entry are unchanged; its `--read-only` fence removes
mutation tools while leaving the complete read-only surface available.

Rucio access for assessments flows through the swf-testbed MCP service
(`jlab_rucio_*` and `bnl_rucio_*` tools); Rucio credentials stay on the
swf-testbed host. The local `rucio-jlab` registry entry (read-only JLab
account) remains available for other job types.

### XRootD access

The `xrootd` entry in `MCP_SERVERS` reads ePIC production files at JLab. It runs the
[xrootd-mcp-server](https://github.com/eic/xrootd-mcp-server) build in `/home/admin/github/xrootd-mcp-server`,
which calls the host's `xrdfs` and `xrdcp`:

```bash
sudo apt-get install xrootd-client
```

Its settings:

- `XROOTD_SERVER`: `root://dtn2304.jlab.org:8443`, JLab's read-only door. No credentials are needed.
- `XROOTD_BASE_DIR`: `/jlab-osdf-ro/eic/EPIC/volatile`, the parent of `RECO`, `FULL` and `EVGEN`. Relative paths
  resolve under it and absolute paths outside it are refused.
- `X509_CERT_DIR`: `/etc/ssl/certs`. The door requires TLS, and the client's default CA directory,
  `/etc/grid-security/certificates`, does not exist on this host.

`read_file` with a byte range fails, because the server passes `xrdcp` a `--range` option that `xrdcp` does not
have. Listings, file details and the ROOT analysis tools are unaffected.

Check the connection after a change to these settings:

```bash
cd /var/www/corun-ai
.venv/bin/python scripts/check_claude_mcp.py xrootd --tool list_campaigns
```

### AI runner paths

The worker finds local CLIs from `src/.env` when explicit paths are set:

```bash
CORUN_CLAUDE_PATH=/home/admin/.local/bin/claude
CORUN_CODEX_PATH=/home/admin/.local/lib/corun-codex/node_modules/.bin/codex
CORUN_ANTIGRAVITY_PATH=/home/admin/.local/bin/agy
```

If a variable is unset, the worker falls back to the default paths in
`worker.py`. Restart `corun-worker` after changing runner paths.

### Codex CLI

The worker runs Codex from its own installation, `/home/admin/.local/lib/corun-codex`, the first of the default
paths in `worker.py`. Other Codex installations on the host are separate from it and keep their versions. It uses
the account signed in under the worker's home (`~/.codex`).

A Codex CLI runs the models in the catalog served to its version. A model released after that version is refused
with `model_not_found` (`model_not_in_accessible_catalog`), so a Codex model added to `MODEL_CHOICES` may need a
newer CLI: GPT-6.3 Astra needs 0.178.0 or later. Install or update the CLI with

```bash
npm install --prefix /home/admin/.local/lib/corun-codex --no-fund --no-audit @openai/codex@<version>
```

then check every Codex model that an active JobDefinition names, and restart `corun-worker` when no job is
queued or running:

```bash
cd /var/www/corun-ai
.venv/bin/python scripts/check_codex_model.py gpt-6.3-astra --effort xhigh --mcp lxr
.venv/bin/python scripts/check_codex_model.py gpt-5.6-sol --effort xhigh --mcp lxr
```

The check runs the worker's own Codex command in the worker's job environment with a one-line prompt, and with
`--mcp` has the model call a tool of that server.

## API Token Management

API tokens allow machine clients (e.g. MCP servers) to authenticate with corun-ai
over HTTP using `Authorization: Token <key>` headers.

### First-time setup

Run the `authtoken` migration if not already done:

```bash
cd /var/www/corun-ai
.venv/bin/python src/manage.py migrate authtoken
```

### Creating a token for a service account

```bash
cd /var/www/corun-ai

# Create or retrieve an existing token
.venv/bin/python src/manage.py create_api_token <username>

# Force-regenerate the token (invalidates the old key)
.venv/bin/python src/manage.py create_api_token <username> --rotate
```

The command prints the token key to stdout. Treat it like a password — store it
in the MCP server's environment/config, never in source control.

## Job Notification Subscriptions

Machine clients can register HTTPS callbacks for terminal job notifications
through the REST API. Every active subscription receives every completed,
failed, or cancelled job notice.

```bash
curl -X POST https://epic-devcloud.org/doc/api/v1/notification-subscriptions/ \
  -H "Authorization: Token <key>" \
  -H "Content-Type: application/json" \
  -d '{"name":"pandabot","callback_url":"https://pandaserver02.sdcc.bnl.gov/swf-monitor/api/corun-callback/"}'
```

The callback must use `https://`. Delivery is best-effort with a short timeout
and no redirects; failures are logged and stored in the subscription `data`
field but do not affect the corun job.

Callback receivers should accept a JSON object with job metadata. Completed jobs
include `result_page_title` and `result_page_url`; failed or cancelled jobs
include `error` when available. See `docs/job-system.md` for the full payload
shape.

### Revoking a token

```bash
cd /var/www/corun-ai
.venv/bin/python src/manage.py shell -c "
from rest_framework.authtoken.models import Token
Token.objects.filter(user__username='<username>').delete()
print('Token deleted.')
"
```

The deploy script:
1. Refuse to run if any job is queued or running (`--force` overrides)
2. rsync code to `/var/www/corun-ai/` (excludes .venv, .git, __pycache__)
3. Fix permissions for Apache
4. collectstatic
5. Touch `wsgi_subpath.py`, which restarts corun-ai's mod_wsgi daemon group alone (Apache is never reloaded)
6. `supervisorctl restart corun-worker`

**IMPORTANT:** The web app restart is safe — it only affects the web UI, not running jobs. The worker restart is not: worker.py marks any queued/running job failed on startup, which is why the script refuses to deploy while such jobs exist.

## Supervisord Setup

### Install (if not already)

```bash
sudo apt install supervisor
sudo systemctl enable supervisor
```

### Worker Config

File: `/etc/supervisor/conf.d/corun-worker.conf`

```ini
[program:corun-worker]
command=/var/www/corun-ai/.venv/bin/python /var/www/corun-ai/worker.py --max-concurrent 2
directory=/var/www/corun-ai
user=admin
autostart=true
autorestart=true
startsecs=5
stopwaitsecs=310          ; wait for running job (5min timeout + 10s grace)
redirect_stderr=true
stdout_logfile=/var/log/corun-ai/worker.log
stdout_logfile_maxbytes=10MB
stdout_logfile_backups=5
environment=HOME="/home/admin",LANG="C.UTF-8"
```

### Apply

```bash
sudo mkdir -p /var/log/corun-ai
sudo supervisorctl reread
sudo supervisorctl update
sudo supervisorctl status corun-worker
```

## Monitoring

- **Web UI:** Queue page shows active/completed jobs, claude process monitor
- **Logs page:** AppLog entries from worker
- **Supervisord:** `sudo supervisorctl status corun-worker`
- **Worker log:** `tail -f /var/log/corun-ai/worker.log`

## Troubleshooting

### Job stuck in "running"

The worker crashed or was killed. Check:
```bash
sudo supervisorctl status corun-worker
tail -50 /var/log/corun-ai/worker.log
```

Restart the worker — it will detect orphaned running jobs on startup and mark them failed.

### Worker won't start

Check the log for import errors, missing env vars, DB connection issues:
```bash
tail -50 /var/log/corun-ai/worker.log
```

### Apache errors after deploy

```bash
sudo tail -50 /var/log/apache2-epic/epic-devcloud_error.log
```
