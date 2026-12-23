"""The OpenCode server, its config, and Claude Code.

Isolation comes first, because this agent runs unattended. The systemd unit, not
the permission policy, is the security boundary for shell commands.
"""

import io
import json
import os
import string
import subprocess
import sys
from pathlib import Path

from pyinfra import host, logger
from pyinfra.facts.server import Command
from pyinfra.operations import files, server, systemd
from pyinfra.operations.util import any_changed

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import opencode_config  # noqa: E402

# Paths that decide what the server renders. The sync on the server reads them from
# git, so the deploy must not run while they differ from origin/main.
RENDER_PATHS = ["files", "homelab/files", "scripts", "opencode-config"]


def _assert_pushed() -> None:
    """Stop the deploy when the server would render something different from git.

    The server config is written by opencode-sync from the main branch. A change
    that is only on this laptop would be missed or half applied, so refuse to run.
    Set ALLOW_UNPUSHED=1 to override, for example for a dry run of local work.
    """
    if os.environ.get("ALLOW_UNPUSHED") == "1":
        logger.warning("ALLOW_UNPUSHED=1: the server config may differ from this working tree.")
        return

    git = ["git", "-C", str(REPO)]
    subprocess.run([*git, "fetch", "--quiet", "origin", "main"], check=False)
    unpushed = subprocess.run(
        [*git, "diff", "--quiet", "origin/main", "HEAD", "--", *RENDER_PATHS], check=False
    ).returncode
    dirty = subprocess.run(
        [*git, "status", "--porcelain", "--", *RENDER_PATHS], capture_output=True, text=True, check=False
    ).stdout.strip()
    if unpushed or dirty:
        raise SystemExit(
            "The config files differ from origin/main. Commit and push them first, "
            "because the server renders its config from git. Details:\n" + (dirty or "unpushed commits")
        )


_assert_pushed()

ADMIN_USER = host.data.admin_user
AGENT_USER = host.data.agent_user
LAN_SUBNET = host.data.lan_subnet
LAN_GATEWAY = host.data.lan_gateway

SKILLS_SRC = REPO / "opencode-config" / "skills"
SKILLS_DEST = "/opt/opencode-skills"
CONFIG_DIR = "/etc/opencode"
SECRETS_DIR = "/etc/opencode-secrets"

# Skills that must never reach the server. A denylist, not an allowlist: a new
# tracked skill then arrives without a plan edit.
DENIED_SKILLS = ["pycharm"]


def _gitignored_entries() -> list[str]:
    """Return top-level skill names that only exist on the laptop.

    The org skills live in the private repository now, but their names stay in
    .gitignore. The deploy copies from the laptop disk, so it skips any stray
    untracked copy by name. Only skills that are in git reach the server this way.
    """
    result = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "--others", "--ignored", "--directory", "--exclude-standard"],
        capture_output=True,
        text=True,
        check=False,
    )
    prefix = "opencode-config/skills/"
    names = []
    for line in result.stdout.splitlines():
        entry = line.strip().removesuffix("/")
        if not entry.startswith(prefix):
            continue
        name = entry.removeprefix(prefix)
        # Nested entries are covered by their top-level folder.
        if "/" in name:
            continue
        names.append(name)
    return names


# ------------------------------------------------------------
# 1. Workspace
# ------------------------------------------------------------
files.directory(
    name="Create the agent workspace",
    path=f"/home/{AGENT_USER}/dev",
    user=AGENT_USER,
    group=AGENT_USER,
    mode="0755",
    _sudo=True,
)


# ------------------------------------------------------------
# 2. Skills
# Root-owned copy. The agent cannot edit its own instructions.
# ------------------------------------------------------------
if SKILLS_SRC.is_dir():
    _ignored = _gitignored_entries()
    _ignored_dirs = [name for name in _ignored if (SKILLS_SRC / name).is_dir()]
    _ignored_files = [name for name in _ignored if not (SKILLS_SRC / name).is_dir()]
    files.sync(
        name="Sync the tracked skills",
        src=str(SKILLS_SRC),
        dest=SKILLS_DEST,
        delete=True,
        exclude=[*_ignored_files, ".DS_Store"],
        exclude_dir=[*DENIED_SKILLS, *_ignored_dirs],
        # The agent user must read the skills, so the folders and files stay world-readable.
        mode="644",
        dir_mode="755",
        _sudo=True,
    )
    logger.info(
        "Skills synced to %s, skipped: %s",
        SKILLS_DEST,
        ", ".join([*DENIED_SKILLS, *_ignored]),
    )
else:
    logger.warning("No skills source at %s. Skipping the skill sync.", SKILLS_SRC)

# The org skills used to be copied from the laptop disk. Now they come from the
# private repository, and opencode-sync writes them to /opt/opencode-private-skills.
# Remove the old copies, so no skill name exists twice.
MOVED_SKILLS = [
    "naturalis-opentofu",
    "naturalis-terraform-pitfalls",
    "biocloud-databricks",
    "biocloud-pyinfra",
    "naturalis-kubernetes",
    "aws-cli",
]

for _skill in MOVED_SKILLS:
    files.directory(
        name=f"Remove the old copy of {_skill} from {SKILLS_DEST}",
        path=f"{SKILLS_DEST}/{_skill}",
        present=False,
        _sudo=True,
    )

files.directory(
    name="Create the system config folder",
    path=CONFIG_DIR,
    mode="0755",
    _sudo=True,
)

# opencode-sync runs rsync with --delete on the public skills. This list names the
# folders it must leave alone. Only the denied skills remain in it.
files.put(
    name="Write the private skills list for the server sync",
    src=io.StringIO("".join(f"{name}/\n" for name in DENIED_SKILLS)),
    dest=f"{CONFIG_DIR}/private-skills.list",
    mode="0644",
    _sudo=True,
)


# ------------------------------------------------------------
# 3. Config
# opencode-sync is the only writer of opencode.jsonc and AGENTS.md. It renders both
# from git main. The deploy runs it once, and stops earlier when the working tree
# is not pushed (see _assert_pushed).
# ------------------------------------------------------------
server.shell(
    name="Run opencode-sync to write the config from git",
    commands=["test -x /usr/local/bin/opencode-sync || { echo 'opencode-sync is missing, run PHASE=sync first' >&2; exit 1; }", "/usr/local/bin/opencode-sync"],
    _sudo=True,
)

# ------------------------------------------------------------
# 4. Secrets
# Systemd reads the file before it drops privileges. The agent can read its own
# environment, so only tokens that may be held by the agent go here.
# ------------------------------------------------------------
_secret_lines = [f"OPENCODE_PASSWORD={os.environ.get('OPENCODE_PASSWORD', '')}"]
if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
    _secret_lines.append(f"CLAUDE_CODE_OAUTH_TOKEN={os.environ['CLAUDE_CODE_OAUTH_TOKEN']}")

# MCP values, referenced from the server config as {env:NAME}. They sit here, not in
# the root-owned config file, which the agent can read. The list comes from
# scripts/opencode_config.py, and CI fails when the config names a variable that
# is missing from it.
for _mcp_var in opencode_config.SERVER_ENV_VARIABLES:
    _secret_lines.append(f"{_mcp_var}={os.environ.get(_mcp_var, '')}")

files.directory(
    name="Create the secrets folder",
    path=SECRETS_DIR,
    mode="0700",
    _sudo=True,
)

# The Jira CLI reads its settings from a file in the agent's home. The repo template
# holds only placeholders, so the values come from homelab/.env at deploy time.
_jira_template = (REPO / "files" / "jira_config").read_text(encoding="utf-8")
_jira_values = {key: os.environ.get(key, "") for key in ("JIRA_LOGIN", "JIRA_SERVER", "JIRA_PROJECT_KEY", "JIRA_BOARD_ID")}

files.directory(
    name="Create the agent Jira config folder",
    path=f"/home/{AGENT_USER}/.config/.jira",
    user=AGENT_USER,
    group=AGENT_USER,
    mode="0700",
    _sudo=True,
)

files.put(
    name="Write the agent Jira CLI config",
    src=io.StringIO(string.Template(_jira_template).safe_substitute(_jira_values)),
    dest=f"/home/{AGENT_USER}/.config/.jira/.config.yml",
    user=AGENT_USER,
    group=AGENT_USER,
    mode="0600",
    _sudo=True,
)

# Git over HTTPS for the agent. GitHub (the private skills) goes through gh, which
# reads GITHUB_TOKEN. Codeberg (pyinfra-dev-machine-setup) reads CODEBERG_TOKEN. Both
# tokens come from the service environment, so the file holds no secret. The agent
# pushes feature branches and opens pull requests. The owner merges.
files.directory(
    name="Create the agent git config folder",
    path=f"/home/{AGENT_USER}/.config/git",
    user=AGENT_USER,
    group=AGENT_USER,
    mode="0755",
    _sudo=True,
)

files.put(
    name="Write the agent git credentials for GitHub and Codeberg",
    src="files/agent_forges.gitconfig",
    dest=f"/home/{AGENT_USER}/.config/git/forges.gitconfig",
    user=AGENT_USER,
    group=AGENT_USER,
    mode="0644",
    _sudo=True,
)

files.file(
    name="Make sure the agent has a gitconfig",
    path=f"/home/{AGENT_USER}/.gitconfig",
    user=AGENT_USER,
    group=AGENT_USER,
    mode="0644",
    present=True,
    _sudo=True,
)

files.block(
    name="Include the forge credentials in the agent gitconfig",
    path=f"/home/{AGENT_USER}/.gitconfig",
    content=f"[include]\n\tpath = /home/{AGENT_USER}/.config/git/forges.gitconfig\n",
    marker="# {mark} FORGE CREDENTIALS MANAGED BY PYINFRA",
    present=True,
    _sudo=True,
    _sudo_user=AGENT_USER,
)

files.put(
    name="Install the codeberg-pr helper",
    src="files/codeberg-pr",
    dest="/usr/local/bin/codeberg-pr",
    mode="0755",
    _sudo=True,
)

# The oc helper joins the server from an SSH or VS Code remote shell as the agent
# user. The agent already holds this password in its own environment, so a file in
# its home adds no new access.
files.put(
    name="Install the oc helper",
    src="files/oc",
    dest="/usr/local/bin/oc",
    mode="0755",
    _sudo=True,
)

files.put(
    name="Write the agent password file for oc",
    src=io.StringIO(os.environ.get("OPENCODE_PASSWORD", "") + "\n"),
    dest=f"/home/{AGENT_USER}/.config/opencode-password",
    user=AGENT_USER,
    group=AGENT_USER,
    mode="0600",
    _sudo=True,
)

# VS Code Remote-SSH to the agent user. The official OpenCode extension opens a terminal
# and types a plain "opencode". A plain opencode starts the agent user's own background
# service, which is a second server. This function makes a bare "opencode" join the shared
# server like the oc helper does. Anything with arguments (auth, mcp, run) runs unchanged.
# Debian's ~/.bashrc returns early for a non-interactive shell, so the OpenCode service
# and its tools never see the function.
_vscode_server = f"/home/{AGENT_USER}/.vscode-server"

# The function lives in its own file, which is written as it is. A block written into
# ~/.bashrc would have its dollar signs expanded by the shell during the write.
files.put(
    name="Write the opencode shell function for the agent user",
    src=io.StringIO(
        "# Managed by the homelab deploy. Sourced from ~/.bashrc.\n"
        "# A bare opencode joins the shared server. Commands with arguments run unchanged.\n"
        "opencode() {\n"
        '    if [ "$#" -eq 0 ]; then\n'
        "        oc\n"
        "    else\n"
        '        PATH="/home/linuxbrew/.linuxbrew/bin:$PATH" command opencode "$@"\n'
        "    fi\n"
        "}\n"
    ),
    dest=f"/home/{AGENT_USER}/.config/opencode-shell.sh",
    user=AGENT_USER,
    group=AGENT_USER,
    mode="0644",
    _sudo=True,
)

# No dollar signs in this block, for the same reason. No parentheses or other regex
# characters in the marker, or the block is appended on every run.
files.block(
    name="Source the opencode shell function in the agent bashrc",
    path=f"/home/{AGENT_USER}/.bashrc",
    content=f"[ -r /home/{AGENT_USER}/.config/opencode-shell.sh ] && . /home/{AGENT_USER}/.config/opencode-shell.sh\n",
    marker="# {mark} OPENCODE SHARED SERVER MANAGED BY PYINFRA",
    present=True,
    _sudo=True,
    _sudo_user=AGENT_USER,
)

# SQLTools connections for the Remote-SSH window. The two ClickHouse tunnels (see
# tasks/naturalis.py) listen on this host, so the connections need no SSH tunnel. The
# password is never written: SQLTools asks for it when you connect. The user names come
# from homelab/.env, the same accounts as the MCP servers.
_machine_settings = f"{_vscode_server}/data/Machine/settings.json"

# Create each level by itself, so every folder belongs to the agent user. One sudo call
# for the whole path would leave the parents owned by root, and VS Code Server could not
# write into them.
for _level in ("", "/data", "/data/Machine"):
    files.directory(
        name=f"Create the VS Code Server folder {_vscode_server}{_level}",
        path=f"{_vscode_server}{_level}",
        user=AGENT_USER,
        group=AGENT_USER,
        mode="0755",
        _sudo=True,
    )

_sqltools_connections = [
    {
        "name": f"ClickHouse {_label} (server tunnel)",
        "driver": "ClickHouse",
        "server": "http://127.0.0.1",
        "port": _port,
        "database": "default",
        "username": os.environ.get(_user_var, ""),
        "passwordMode": "Ask on connect",
        "requestTimeout": 30000,
        "enableTls": False,
    }
    for _label, _port, _user_var in (
        ("production", 8123, "CLICKHOUSE_PROD_USER"),
        ("development", 8124, "CLICKHOUSE_DEV_USER"),
    )
]

# OpenChamber (a VS Code extension, used in the Remote-SSH window) must use the shared
# OpenCode server. Without an address it starts its own second server, which has no MCP
# servers, no skills, no policy and no systemd sandbox. The password reaches it through
# server-env-setup below.
_machine_settings_content = {
    "sqltools.connections": _sqltools_connections,
    "openchamber.apiUrl": "http://127.0.0.1:4096",
    "openchamber.opencodeBinary": "/home/linuxbrew/.linuxbrew/bin/opencode",
}

files.put(
    name="Write the VS Code Server machine settings",
    src=io.StringIO(json.dumps(_machine_settings_content, indent=2) + "\n"),
    dest=_machine_settings,
    user=AGENT_USER,
    group=AGENT_USER,
    mode="0644",
    _sudo=True,
)

# VS Code Server runs this script before it starts. It gives the extension host the
# OpenCode password, read from the file that the oc helper uses, so this file holds no
# secret. Every process in the remote window, terminals included, gets the variable. The
# agent user already holds that password. It also puts Homebrew on the PATH, which a
# non-interactive SSH shell does not have.
files.put(
    name="Write the VS Code Server environment script",
    src=io.StringIO(
        "# Managed by the homelab deploy. Sourced by VS Code Server before it starts.\n"
        'export PATH="/home/linuxbrew/.linuxbrew/bin:$PATH"\n'
        'if [ -r "$HOME/.config/opencode-password" ]; then\n'
        '    OPENCODE_PASSWORD="$(cat "$HOME/.config/opencode-password")"\n'
        "    export OPENCODE_PASSWORD\n"
        "fi\n"
    ),
    dest=f"{_vscode_server}/server-env-setup",
    user=AGENT_USER,
    group=AGENT_USER,
    mode="0600",
    _sudo=True,
)

_secrets = files.put(
    name="Write the OpenCode environment file",
    src=io.StringIO("\n".join(_secret_lines) + "\n"),
    dest=f"{SECRETS_DIR}/opencode.env",
    mode="0600",
    _sudo=True,
)


# ------------------------------------------------------------
# 5. The service
# ------------------------------------------------------------
_unit = files.template(
    name="Install the opencode unit",
    src="files/opencode.service.j2",
    dest="/etc/systemd/system/opencode.service",
    mode="0644",
    agent_user=AGENT_USER,
    lan_subnet=LAN_SUBNET,
    lan_gateway=LAN_GATEWAY,
    _sudo=True,
)

systemd.service(
    name="Enable and start the opencode service",
    service="opencode",
    running=True,
    enabled=True,
    _sudo=True,
)

# A restart kills a running session, so only restart when something changed. The
# deploy is a chosen time; the daily sync never restarts. Two reasons to restart:
# the unit or the secrets changed (pyinfra knows), or the sync staged a new config
# (it leaves a marker file). The first restart removes the marker, so the second
# check does not restart again.
# Accepted exception to the guard rule: a server.shell always reports a change, but
# its command only restarts when the marker exists.
_changed = any_changed(_unit, _secrets)

systemd.daemon_reload(
    name="Reload systemd after the opencode unit change",
    _if=_changed,
    _sudo=True,
)

server.shell(
    name="Restart opencode after a unit or secrets change",
    commands=["systemctl restart opencode", "rm -f /run/opencode-config-pending"],
    _if=_changed,
    _sudo=True,
)

server.shell(
    name="Restart opencode when the sync staged a config change",
    commands=[
        "if [ -e /run/opencode-config-pending ]; then "
        "systemctl restart opencode && rm -f /run/opencode-config-pending; fi"
    ],
    _sudo=True,
)


# ------------------------------------------------------------
# 6. Remote access
# 443 belongs to Traefik in v2, so use 8443. The password stays on: the tailnet
# ACL protects the network, the password protects the app.
# ------------------------------------------------------------
_tailnet_up = bool(host.get_fact(Command, command="tailscale ip -4 2>/dev/null || true"))
_serve = host.get_fact(Command, command="tailscale serve status 2>/dev/null || true") or ""

if _tailnet_up and "8443" not in _serve:
    server.shell(
        name="Publish OpenCode on port 8443 over tailscale serve",
        commands=["tailscale serve --bg --https=8443 http://127.0.0.1:4096"],
    )
elif not _tailnet_up:
    logger.warning("Tailscale is not up. Skipping tailscale serve for OpenCode.")

if not os.environ.get("OPENCODE_PASSWORD"):
    logger.warning("OPENCODE_PASSWORD is empty. The server is reachable without a password.")
