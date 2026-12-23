"""Daily sync of skills and config from git.

The clone is root-owned and lives inside /srv, which the OpenCode unit hides, so
the agent cannot edit its own instructions. The sync never touches the systemd
unit: a restart kills the running session, so the restart stays manual and only
happens in a deploy.
"""

from pyinfra import host, logger
from pyinfra.facts.server import Command
from pyinfra.operations import files, python, server, systemd
from pyinfra.operations.util import any_changed

REPO_URL = "https://codeberg.org/wardgielis/pyinfra-dev-machine-setup.git"
CLONE = "/srv/opencode-src"

# The private skills. Root reads them with a read-only GitHub deploy key. The key
# and the host keys sit in their own files, so the root known_hosts stays untouched.
PRIVATE_REPO_URL = "git@github.com:wardgielis/opencode-private-skills.git"
PRIVATE_CLONE = "/srv/opencode-private-skills"
PRIVATE_SKILLS_DEST = "/opt/opencode-private-skills"
DEPLOY_KEY = "/root/.ssh/opencode-private-skills"
GITHUB_KNOWN_HOSTS = "/root/.ssh/github_known_hosts"
# opencode-sync uses the same command. Keep the two in step.
PRIVATE_GIT_SSH = (
    f"ssh -i {DEPLOY_KEY} -o IdentitiesOnly=yes -o UserKnownHostsFile={GITHUB_KNOWN_HOSTS} -o StrictHostKeyChecking=yes"
)

# ------------------------------------------------------------
# 1. Root-owned clone of the public repository
# Anonymous HTTPS: the repository is public, so no key and no secret.
# ------------------------------------------------------------
files.directory(
    name="Create /srv",
    path="/srv",
    mode="0755",
    _sudo=True,
)

_clone = host.get_fact(Command, command=f"test -d {CLONE}/.git && echo yes || true")

if not _clone:
    server.shell(
        name="Clone the homelab repository",
        commands=[f"git clone --quiet --branch main {REPO_URL} {CLONE}"],
        _sudo=True,
    )

_owner = host.get_fact(Command, command=f"stat -c %U {CLONE} 2>/dev/null || true") or ""
if _owner.strip() not in ("", "root"):
    server.shell(
        name="Make the clone root-owned",
        commands=[f"chown -R root:root {CLONE}"],
        _sudo=True,
    )

# ------------------------------------------------------------
# 1b. Root-owned clone of the private skills repository
# GitHub must hold the public key as a read-only deploy key before the clone can
# work. The first run prints the key and skips the clone. Run the phase again
# after you add the key.
# ------------------------------------------------------------
files.directory(
    name="Create /root/.ssh",
    path="/root/.ssh",
    user="root",
    group="root",
    mode="0700",
    _sudo=True,
)

DEPLOY_KEY_HINT = "Add this key as a read-only deploy key on github.com/wardgielis/opencode-private-skills: %s"

# The public key is not a secret. Print it on every run, so it is easy to find.
_public_key = host.get_fact(Command, command=f"cat {DEPLOY_KEY}.pub 2>/dev/null || true", _sudo=True) or ""

if _public_key.strip():
    logger.info(DEPLOY_KEY_HINT, _public_key.strip())
else:
    _new_key = server.shell(
        name="Create the deploy key for the private skills",
        commands=[
            f'ssh-keygen -q -t ed25519 -N "" -C opencode-private-skills@briareus -f {DEPLOY_KEY}',
            f"cat {DEPLOY_KEY}.pub",
        ],
        _sudo=True,
    )

    def _log_new_public_key() -> None:
        """Print the new deploy key after the deploy created it."""
        logger.info(DEPLOY_KEY_HINT, _new_key.stdout.strip())

    python.call(name="Print the new deploy key for GitHub", function=_log_new_public_key)

# GitHub's published host keys, checked against the fingerprints on docs.github.com.
# A fresh ssh-keyscan would trust whatever answers.
files.put(
    name="Install the GitHub host keys for root",
    src="files/github_known_hosts",
    dest=GITHUB_KNOWN_HOSTS,
    user="root",
    group="root",
    mode="0644",
    _sudo=True,
)

_private_clone = host.get_fact(Command, command=f"test -d {PRIVATE_CLONE}/.git && echo yes || true")

if not _private_clone:
    # The clone fails until GitHub knows the deploy key. That must not stop the
    # rest of the deploy, so the error is only a warning.
    server.shell(
        name="Clone the private skills repository",
        commands=[f"git clone --quiet --branch main {PRIVATE_REPO_URL} {PRIVATE_CLONE}"],
        _env={"GIT_SSH_COMMAND": PRIVATE_GIT_SSH},
        _sudo=True,
        _ignore_errors=True,
    )

files.directory(
    name="Create the private skills folder for the sync",
    path=PRIVATE_SKILLS_DEST,
    user="root",
    group="root",
    mode="0755",
    _sudo=True,
)

# ------------------------------------------------------------
# 2. The sync script and the pending-change notice
# ------------------------------------------------------------
files.directory(
    name="Create the system config folder for the sync",
    path="/etc/opencode",
    mode="0755",
    _sudo=True,
)

files.directory(
    name="Create the skills folder for the sync",
    path="/opt/opencode-skills",
    mode="0755",
    _sudo=True,
)

files.put(
    name="Install the opencode-sync script",
    src="files/opencode-sync",
    dest="/usr/local/bin/opencode-sync",
    mode="0755",
    _sudo=True,
)

files.put(
    name="Install the pending-change notice",
    src="files/opencode_pending.sh",
    dest="/etc/profile.d/99-opencode-pending.sh",
    mode="0644",
    _sudo=True,
)

# ------------------------------------------------------------
# 3. The timer
# Daily at 04:10, and once after boot when the machine was off at 04:10.
# ------------------------------------------------------------
_sync_service = files.put(
    name="Install opencode-sync.service",
    src="files/opencode-sync.service",
    dest="/etc/systemd/system/opencode-sync.service",
    mode="0644",
    _sudo=True,
)

_sync_timer = files.put(
    name="Install opencode-sync.timer",
    src="files/opencode-sync.timer",
    dest="/etc/systemd/system/opencode-sync.timer",
    mode="0644",
    _sudo=True,
)

systemd.daemon_reload(
    name="Reload systemd after the sync unit change",
    _if=any_changed(_sync_service, _sync_timer),
    _sudo=True,
)

systemd.service(
    name="Enable the opencode-sync timer",
    service="opencode-sync.timer",
    running=True,
    enabled=True,
    _sudo=True,
)
