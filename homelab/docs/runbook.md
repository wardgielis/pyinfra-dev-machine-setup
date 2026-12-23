# Runbook for briareus

## Where the secrets live

- `homelab/.env` on the laptop: every server value. Gitignored.
- `/etc/opencode-secrets/opencode.env` on the server: the OpenCode password and
  the Claude Code token. Mode 0600, owner root. The agent can read its own
  environment, so only tokens the agent may hold go here.
- `/etc/homelab/monitoring.env` on the server: the Healthchecks.io ping URL and
  the OpenCode password for the heartbeat. Mode 0600, owner root.
- `/etc/restic/restic.env` on the server: the B2 credentials. Mode 0600, owner
  root.

RESTIC_PASSWORD must be in the password manager. Without it the backup cannot be
restored.

## Upgrade OpenCode

OpenCode is installed with Homebrew and auto-update is off. Upgrade it at a chosen
time, because the restart kills a running session.

```sh
ssh me@briareus
brew upgrade --formula anomalyco/tap/opencode-v2
sudo systemctl restart opencode
opencode --version
```

The laptop and the server must report the same version, or the client refuses the
connection.

## Upgrade the Claude Code cask by hand

The cask cannot be pinned. Upgrade it only when you choose to, never from the
deploy.

```sh
brew upgrade --cask claude-code
brew list --cask --versions claude-code
```

The version must be 2.1.248 or newer, or the claude-agent provider refuses to
start. Record the version below.

| Date | Version |
|---|---|
| 2026-11-11 | 2.1.311 |

Never run `brew uninstall --cask --zap claude-code`. It deletes the login.

## Apply a config change from git

The daily timer pulls main, copies the skills and stages a config change. It never
restarts the service.

```sh
sudo systemctl start opencode-sync
cat /run/opencode-config-pending        # present when a restart is needed
sudo systemctl restart opencode
sudo rm -f /run/opencode-config-pending
```

A new session picks up a changed skill file without a restart. A changed
opencode.jsonc needs the restart.

## Naturalis VPN and ClickHouse tunnels

Two ClickHouse MCP servers need the Naturalis eduVPN link and an SSH tunnel. The
laptop reaches production through its own tunnel script. The server uses these parts:

- `openvpn-client@naturalis` (or `wg-quick@naturalis` for a WireGuard file): the
  profile from https://naturalis.eduvpn.nl/. The deploy changes it to a split tunnel.
  For OpenVPN it adds `route-nopull`, so the pushed routes and DNS are ignored, and one
  host route per ClickHouse address. For WireGuard it limits AllowedIPs and removes the
  DNS line. Never use a full tunnel, because it would cut off Tailscale and SSH.
- `chtunnel-prod` and `chtunnel-dev`: SSH tunnels run by the user `chtunnel`, which
  holds the personal Naturalis key. Production listens on 127.0.0.1:8123 and
  development on 127.0.0.1:8124. The OpenCode agent can use the ports and cannot read
  the key.
- `naturalis-check.timer`: every hour it checks the VPN handshake, both tunnels and
  the profile age. A problem posts to Healthchecks.io.

Set up or renew the profile (a person must do this about every 90 days):

1. Log in at https://naturalis.eduvpn.nl/ and download a profile for this server
   (OpenVPN or WireGuard). Each device needs its own profile.
2. Save it outside the repo with mode 0600. Put the path in `homelab/.env` as
   `VPN_PROFILE`.
3. Run `PHASE=naturalis uv run pyinfra inventory.py deploy.py` from `homelab/`.

The expiry date comes from the client certificate in an OpenVPN profile. For a
WireGuard profile it is the file date plus `VPN_PROFILE_DAYS` (default 90). The check
warns 7 days before.

Checks on the server:

```sh
sudo systemctl status openvpn-client@naturalis   # or: sudo wg show naturalis
systemctl status chtunnel-prod chtunnel-dev
curl -s http://127.0.0.1:8123/ping     # prints Ok.
```

The deploy resolves the two host names when it writes the profile. If a ClickHouse
address changes, run the deploy again.

Airflow routes: the profile also routes `tools-production-airflow` (145.136.248.252) and
`tools-development-airflow` (145.136.249.205), as single host routes. The repo's rules let
the eduVPN range reach them on ports 80 and 443 only. Never route a whole network or use a
full tunnel, because a route lets the unattended agent open connections to that host. A
route does not give API access: the Airflow API (3.3.2) answers 401 without a token. The
web login is Microsoft SSO, which cannot be completed on the server. The API token comes
from `POST /auth/token` with the user name and password of a database user. The repo's
cleanup DAGs use an account that can delete DAGs, so do not give that account to the
agent. The agent must be able to start pipelines, so Viewer is too small. The built-in
User role is the smallest built-in role that can, but it also holds `can_delete` on DAGs,
DAG runs and task instances. So the agent has its own role, PipelineStarter: every Viewer
permission, plus `can_create` on DAG Runs and `can_edit` on DAGs. Airflow checks both when
a run starts. A non-GET call on a DAG sub entity needs EDIT on the DAG, so `can_edit` on
DAGs is not optional. A side effect is that the agent can also pause and unpause DAGs. The
role has no `can_delete` anywhere and cannot read connections or variables. To limit it to
named DAGs later, replace the global `can_edit` on DAGs with `can_edit` on `DAG:<dag_id>`
and `can_create` on `DAG Run:<dag_id>` for each allowed DAG.

State on 2026-11-26: the role and a user named opencode-agent exist on both the development
and the production Airflow. They were made with the Airflow command line inside the
api-server pod (the web page cannot add database users when logins go through SSO). The
passwords are in `homelab/.env` as AIRFLOW_DEV_PASSWORD and AIRFLOW_PROD_PASSWORD. The
URLs are `https://airflow.arise.dryrun.link` (development) and
`https://airflow.arise-biodiversity.nl` (production).

The Airflow MCP: `astro-airflow-mcp` 0.9.2 (Astronomer), two entries in the shared MCP list,
`airflow_development` and `airflow_production`, so the laptop and the server both have them.
It was vetted on 2026-11-26 by reading its code: it keeps the token in memory, writes
nothing to disk, and sends anonymous usage data to api.astronomer.io, which the entry turns
off with `AF_TELEMETRY_DISABLED=1`. The version is pinned. Change the pin only after
reading the new code again, because the package holds production credentials. The entry
lists 25 tools: the read tools plus `trigger_dag` and `trigger_dag_and_wait`. It leaves out
`pause_dag`, `unpause_dag`, `delete_dag_run`, `clear_dag_run`, `clear_task_instances` and
the tools that read connections, variables and the configuration. That list is a guard
against mistakes, not a security boundary: the agent holds the password and could call the
API directly. The Airflow role is the real limit.

Starting a pipeline runs it for real, unattended, and on production it changes real data.
The server permission policy does not ask before an MCP tool call. Ask for a development
run first, and ask the agent to name the DAG and its parameters before it triggers one.

To create them again (for example after a restore from an old database dump):

1. Run the role script on the Airflow VM, once per environment:
   `ssh development@tools-<env>-airflow.hosts.naturalis.io 'bash -s' < homelab/files/airflow_agent_role.sh`
2. Create the user. The password goes through stdin, so it is never in a command line:
   `grep '^AIRFLOW_<ENV>_PASSWORD=' homelab/.env | cut -d= -f2- | ssh development@tools-<env>-airflow.hosts.naturalis.io "microk8s kubectl -n airflow exec -i deploy/airflow-api-server -- sh -c 'read -r PW; airflow users create -u opencode-agent -e opencode-agent@briareus.invalid -f OpenCode -l Agent -r PipelineStarter -p \"\$PW\"'"`
3. Check both with `python3 -I scripts/airflow_agent_check.py DEV https://airflow.arise.dryrun.link`
   and the same with PROD and the production URL. The check starts and deletes nothing.

Why a redeploy does not remove them: the users and roles live in the Airflow metadata
database, which is outside the cluster (the chart setting `postgresql.enabled` is false).
A deploy replaces pods and jobs and runs the schema migration. It does not touch user
rows. The permission sync that runs at startup loops over the five built-in roles only and
only adds missing permissions. It never deletes a user and never touches a custom role. The
only things that remove them are a rebuilt database or a restore from a dump made before
2026-11-26. The production database is dumped to S3 every night, so a restore from last
night keeps them. The check above shows within seconds whether they survived.

After a deploy that restarts the VPN, the ClickHouse tunnels need about 90 seconds to
notice the new link and reconnect by themselves. During that time the ClickHouse MCP
servers fail.

Known limit: the personal Naturalis key sits on this box. Ask infra for a dedicated
read-only key and a longer-lived server profile, then replace both.

## Work from VS Code on the server

`vscode_setup.py` in the repo root installs VS Code, the extensions in
`files/vscode_extensions.txt`, the settings in `files/vscode_settings.json` and a
managed `briareus-agent` host in `~/.ssh/config`. Run it alone with
`uv run pyinfra @local vscode_setup.py`, from the repo root. It also runs as part of the
laptop deploy. Edit the files in the repo, because the next run overwrites the
settings. VSCodium stays installed and is not managed.

Why VS Code and not VSCodium: Remote - SSH, Pylance and Data Wrangler are not on
Open VSX.

Connect:

1. In VS Code, run the command Remote-SSH: Connect to Host and pick `briareus-agent`.
2. Open a folder under `/home/agent/dev`. Files, git and terminals are then on the
   server, next to the OpenCode service.
3. In the terminal run `oc`. It joins the same OpenCode server and sessions as the
   phone and the laptop.

The host entry names the Bitwarden SSH agent socket. A program that starts from the
Dock does not read `.zshenv`, so without that line VS Code could not find the key.
Bitwarden must be unlocked.

Databases in the remote window use SQLTools (free, open source), with the PostgreSQL and
ClickHouse drivers. DBCode was dropped on 2026-11-24 because its buttons are behind a paid
plan. The ClickHouse tunnels already run on the server, so no SSH tunnel is needed. The
homelab deploy writes two ready connections into the server's machine settings
(`~/.vscode-server/data/Machine/settings.json`): "ClickHouse production (server tunnel)" on
`127.0.0.1:8123` and "ClickHouse development (server tunnel)" on `127.0.0.1:8124`. They
use the same accounts as the OpenCode MCP servers, and SQLTools asks for the password when
you connect. The laptop VPN is not needed for that. The production account is named
`readonly` in the OpenCode MCP config. The development account can write, so treat every
statement that changes development data as your own decision. Postgres hosts are not routed
from the server, so use a local window with the VPN on for them. SQLTools has no SSH tunnel
of its own, so in a local window start a tunnel with `ssh -L` first.

For a bigger visual client outside VS Code, DBeaver Community is free
(`brew install --cask dbeaver-community`). It is not part of the deploy yet.

The deploy sets only the keys in `files/vscode_settings.json` in your user `settings.json`
and keeps everything else. Comments in the live file are not kept. The old `dbcode.*`
keys that DBCode left there are unused. You can delete them.

S3: the AWS Toolkit uses the profiles of the agent user in the remote window. It cannot
open a cross-account bucket by name. Keep PyCharm with Big Data Tools for that until a
better extension has proven itself. The small S3 extensions (a few hundred installs)
read your AWS profiles, so look at their source before you try one.

OpenCode in the editor, in the order I would try them:

1. The official `sst-dev.opencode` extension (Cmd+Esc) opens a terminal beside the code and
   types a plain `opencode`. It has no server setting. On the server the homelab deploy adds
   a function to the agent's `~/.bashrc`, so a bare `opencode` joins the shared server like
   `oc` does. `opencode auth`, `opencode mcp` and other commands with arguments run as
   before. The extension's "Add Filepath" command (Cmd+Alt+K) types the file name into the
   prompt.
2. The web UI in VS Code: run the command Simple Browser: Show and open
   `https://briareus.dove-cobia.ts.net:8443`. It is the same UI as on the phone, in a
   tab. The login may be blocked by the embedded browser. This runs on the laptop side,
   so it works from a local window or a remote window.
3. The OpenCode desktop app (`OpenCode.app`), pointed at the same server.

OpenChamber (`FedaykinDev.openchamber`) is a full interface for OpenCode. It is MIT
licensed, has public source and supports OpenCode 2. It runs only in the Remote-SSH window,
on the server, so it is in the remote default list and not installed on the laptop. It is
only a UI: the work is done by an OpenCode server. Always point it at the shared server.
Without an address it starts its own second server, which has no MCP servers, no skills,
no permission policy and no systemd sandbox. Check with
`ps -u agent -o args | grep "opencode serve"`: only the `--port 4096` process should
exist. Two small files on the server connect it, and the homelab deploy writes both:
- `~/.vscode-server/data/Machine/settings.json` sets `openchamber.apiUrl` to
  `http://127.0.0.1:4096`, next to the SQLTools connections.
- `~/.vscode-server/server-env-setup` gives VS Code Server `OPENCODE_PASSWORD`, read from
  `~/.config/opencode-password`. The script holds no secret. Every process in that remote
  window, terminals included, then has the variable. The agent user already holds that
  password.
`sst-dev.opencode-v2` cannot attach to a server, so it is not used. It always starts its own
server on port 4096 (your error "Is port 4096 in use?"), has no setting for another
address, no password support, and waits for the OpenCode v1 output line.

OpenCode Sidebar GUI (`bmpenuelas.opencode-web-sidebar`) is the extension that attaches. It
shows the OpenCode web UI in a VS Code panel, the same UI as on the phone, for the address
in `opencode-web-sidebar.servers`. The managed setting holds only the shared server, so it
never starts a second one. Run the command OpenCode: Set Server Password once. It stores the
password in VS Code's secret storage, and the user name is always `opencode`. The password
is in `homelab/.env`: `grep '^OPENCODE_PASSWORD=' homelab/.env | cut -d= -f2- | pbcopy`
puts it on the clipboard without printing it.

The community extension `vyomeshupadhyay.vscode-opencode` is not installed on purpose.
It has no source repository.

First checks after the first connection, because they were not tested without a screen:
the web UI in Simple Browser, SQLTools in the remote window, and the AWS
Toolkit with the agent profiles. Write what you find here.

## Log in the agent tools (AWS and Databricks)

The aws and databricks MCP servers use browser logins. A login runs on the server as
the agent user, and a browser on the laptop approves it. Do it in a tmux session so the
prompt waits for you.

AWS (the profile is default):

```sh
ssh me@briareus.dove-cobia.ts.net
sudo -u agent -H tmux new-session -d -s awslogin 'env PATH=/home/linuxbrew/.linuxbrew/bin:/usr/bin:/bin aws login --remote; sleep 900'
sudo -u agent -H tmux capture-pane -p -t awslogin -J      # shows the URL
```

Sign in through the myapps launcher, open the URL, then type the authorization code
into the prompt with `sudo -u agent -H tmux send-keys -t awslogin '<code>' Enter`.

Databricks (the callback port is 8020 on the machine that runs the CLI, so forward it
from the laptop first):

```sh
ssh -f -N -L 8020:localhost:8020 briareus-agent
ssh briareus-agent 'databricks auth login --profile development'   # prints the URL
```

Do not set BROWSER=true: the CLI then prints no URL. The server `~/.databrickscfg`
must say `auth_storage = plaintext`, because the macOS value `secure` needs a keyring
that the server does not have. The token then sits in `~/.databricks/token-cache.json`
with mode 0600.

After a login, restart opencode once so the MCP servers reconnect. A failed MCP server is
not retried by itself. Restart only when no session is busy.

Known limit: an AWS login session ends. The access token lasts minutes and a refresh
token renews it, but the refresh token has a limit that was not measured yet. Note the
date of each login and the first date that aws failed, then write the length here.

## One writer for the OpenCode config

`opencode-sync` writes `/etc/opencode/opencode.jsonc` and `AGENTS.md` from git main.
The deploy runs it once. The deploy stops with an error when `files/`,
`homelab/files/`, `scripts/` or `opencode-config/` differ from `origin/main`, so
commit and push first. `ALLOW_UNPUSHED=1` overrides this for a dry run of local work.

The server restarts only when the unit or the secrets changed, or when the sync left
`/run/opencode-config-pending`. The second case ends running sessions, so deploy when
the server is idle.

Accepted exceptions to the guard rule for `server.shell`: the sync run and the
marker-based restart always report a change. Their commands do nothing when there
is nothing to do.

`/etc/opencode/private-skills.list` names the skill folders that the sync must not
delete in `/opt/opencode-skills`. Today it holds only the denied skills. The private
skills have their own folder, see "Private skills".

## Private skills

The org skills and personal skills live in the private repository
github.com/wardgielis/opencode-private-skills, in `skills/<name>/SKILL.md`. The
config has two skills paths: the public skills and the private skills.

- Laptop: `deploy.py` Section 8 clones the repository to
  `~/dev/opencode-private-skills`, or pulls it with `--ff-only`. A failed pull only
  prints a warning. The SSH key comes from the Bitwarden agent.
- Server: `opencode-sync` (as root) pulls main into `/srv/opencode-private-skills`
  with a read-only deploy key, then copies `skills/` to `/opt/opencode-private-skills`.
  The agent cannot see `/srv`.
- Deploy key: `/root/.ssh/opencode-private-skills`, made once by the sync phase. The
  sync phase prints the public key. Add it on GitHub under Settings, Deploy keys, with
  the title briareus-sync and "Allow write access" off. The GitHub host keys are in
  `/root/.ssh/github_known_hosts`, copied from docs.github.com.
- Agent token: `GITHUB_TOKEN` in `homelab/.env`. A fine-grained token named
  opencode-briareus, for this one repository only, with Contents and Pull requests
  read and write and Metadata read. It expires after one year. Keep a calendar
  reminder and a copy in Bitwarden.

Flow for a change: the agent clones the repository into `/home/agent/dev`, works on a
branch and opens a pull request with `gh`. You review and merge it. The next sync
(04:10, or `sudo /usr/local/bin/opencode-sync`) copies main to the server. New skills
show up in a new session.

Known limit: GitHub Free has no branch protection for a private repository. The token
can push to main, so only the agent rules stop it. GitHub Pro adds the protection.

First setup, in this order:

1. Run `PHASE=sync`. Copy the printed public key.
2. Add the key on GitHub as a read-only deploy key.
3. Put `GITHUB_TOKEN` and `CODEBERG_TOKEN` in `homelab/.env`.
4. Run `PHASE=opencode` at a quiet moment. The secrets change, so the service restarts
   and every session ends.
5. Run `sudo /usr/local/bin/opencode-sync` and check that the exit code is 0.

## Codeberg for the agent

The agent can propose changes to pyinfra-dev-machine-setup itself: the laptop deploy,
this server and the OpenCode setup. It clones
https://codeberg.org/wardgielis/pyinfra-dev-machine-setup into `/home/agent/dev`,
pushes a feature branch over HTTPS and opens a pull request with `codeberg-pr`. You
review and merge on Codeberg. Then:

- Config, AGENTS.md and public skills reach the server at the next sync.
- Changes to `homelab/tasks` need a deploy from the laptop.
- Changes for the laptop need `git pull` and `uv run pyinfra @local deploy.py`.

Token: `CODEBERG_TOKEN` in `homelab/.env`. Make it on Codeberg under Settings,
Applications, Access tokens, with the scopes write:repository, write:issue and
read:user. Git reads it through the credential helper in
`/home/agent/.config/git/forges.gitconfig`, so no file holds the token.

Risk: the token belongs to your own account. Codeberg cannot limit it to one
repository, and with it the agent could merge its own pull request. That repository
sets the agent permissions and its AGENTS.md, so a merge to main changes the agent
at the next sync. Protect main on Codeberg (Settings, Branches: no direct push), and
check every pull request from the agent before you merge it. A separate Codeberg
account with Write access only on this repository removes the risk.

## Check that the server matches the laptop

```sh
python3 scripts/parity_check.py
```

It compares the skill names, the MCP names, the config hash and the AGENTS core hash
between the laptop and the server, and prints every difference.

## Stop the server for a while

```sh
ssh me@briareus.dove-cobia.ts.net
sudo systemctl stop opencode     # ends the sessions cleanly, up to 90 seconds
sudo systemctl poweroff
```

Start it with the power button. A normal shutdown is not a power loss, so the BIOS
setting does not bring it back on its own. After boot, OpenCode starts by itself, the
node rejoins the tailnet with its tag, and the sync timer catches up on a missed run.

## Permission policy for unattended runs

The server config allows read, edit, shell, web fetch and web search, because a prompt
would stall an overnight run. It hard-denies four things:

- reading `.env` and `.env.*` files, so a stray `cat` cannot print secrets
- `sudo`
- `rm -rf /`
- `git push --force`

The laptop keeps the defaults, where anything unusual asks first.

The systemd sandbox, not this policy, is the security boundary. The policy stops
accidents, not a determined agent.

## The terminal client

`opencode-remote` runs the terminal client against the server:

```sh
opencode-remote                     # uses https://briareus.dove-cobia.ts.net:8443
OPENCODE_SERVER_URL=https://other:8443 opencode-remote   # another server
```

It needs the Tailscale app connected. The function reads the password from
`homelab/.env` for that one command and never prints it.

## Restore from backup

The small test after phase 6:

```sh
sudo systemctl start restic-backup
sudo restic snapshots
sudo restic restore latest --target /var/tmp/restore-test --include /home/agent/dev
diff -r /home/agent/dev /var/tmp/restore-test/home/agent/dev
```

Repeat it with the full path set after phase 10.

## If k3s breaks

OpenCode runs outside the cluster, so it keeps working. Use it to fix the cluster,
or run the fixes by hand. A broken cluster must never take the agent down.

## Rebuild the box

1. Install Debian 13 as in docs/bootstrap.md.
2. Copy the SSH key.
3. `cd homelab && uv run pyinfra inventory.py deploy.py`.
4. Restore from restic.
5. Run the manual steps at the end of the deploy output.

## Accepted exceptions to a clean second run

- The apt package index refreshes at most once a day, so a run on a new day reports
  one change on the package operation.
- `files.block` prints a beta warning.
- The heartbeat and health timers run on their own schedule.

## Known limits

- Port 53 must stay free on the host. A stub resolver or any other listener means
  Pi-hole never schedules in v2.
- Argo CD is served over plain HTTP on the LAN. Treat the admin password as a LAN
  secret.
- App SQLite files are copied while the app writes them. A restore means starting
  the app again from its config, not from a frozen copy.
- The agent keeps full internet egress. The unit sandbox limits the LAN and the pod
  ranges only, so a hijacked agent can still send data out.
- The systemd sandbox applies only inside the unit. An SSH shell as the agent user
  does not get it.
- pyinfra connects with paramiko, which cannot resolve briareus.local (mDNS
  returns only link-local IPv6). Use the LAN IP, then the tailnet name.
- pyinfra also needs the Bitwarden SSH agent to be unlocked and to approve the
  request. When it is not, the connection fails with No existing session from
  paramiko while plain ssh still works. A deploy key on disk would remove this.
- The Healthchecks probe uses /api/config. /api/hello returns 404 in OpenCode
  2.2.7. Check the route after an OpenCode upgrade.

## Manual steps for a rebuild of the agent

1. As the agent user, `opencode auth login`.
2. As the agent user, `claude auth login` and `claude auth status`.
3. Confirm `systemctl status opencode` is active and the heartbeat reports green.
