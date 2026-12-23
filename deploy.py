import io
import os
import pathlib
import shutil
import string
import subprocess
import sys
from pyinfra.operations import brew, files, python, server
from pyinfra import local

# The config renderer is shared with the homelab deploy: one template, two
# targets, so a change on the laptop cannot miss the server.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "scripts"))
from opencode_config import render as _render_opencode_config  # noqa: E402
from opencode_config import render_agents as _render_opencode_agents  # noqa: E402


def _deploy_template(dest, template_name, varnames, mode=None):
    missing = [v for v in varnames if v not in os.environ]
    if missing:
        raise SystemExit(f"Missing env vars for {dest}: {', '.join(missing)} — add them to .env")
    rendered = string.Template(
        (pathlib.Path(__file__).parent / "files" / template_name).read_text()
    ).substitute(**{v: os.environ[v] for v in varnames})
    files.put(
        name=f"Sync {dest}",
        src=io.StringIO(rendered),
        dest=os.path.expanduser(dest),
        mode=mode,
    )


# ============================================================
# BOOTSTRAP: Load local .env (gitignored, never committed)
# ============================================================
_env_path = pathlib.Path(__file__).parent / ".env"
_env_example_path = pathlib.Path(__file__).parent / ".env.example"

if not _env_path.exists():
    shutil.copy(_env_example_path, _env_path)
    raise SystemExit(
        ".env not found — created one from .env.example.\n"
        "Fill in your values and re-run: uv run pyinfra @local deploy.py"
    )

for _line in _env_path.read_text().splitlines():
    _line = _line.strip()
    if _line and not _line.startswith("#") and "=" in _line:
        _k, _v = _line.split("=", 1)
        os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))

# ============================================================
# SECTION 0: REPAIR HALF-REMOVED CASKS
# An interrupted `brew upgrade` deletes a cask's version directory
# before staging the new one, leaving Caskroom/<cask>/.metadata and
# nothing else. `brew list --cask` still lists it, but
# `brew list --cask --versions` errors, which makes the BrewCasks
# fact raise and kills the whole run at Section 2.
#
# This has to happen here rather than as a pyinfra operation:
# pyinfra builds its "Detected changes" preview by gathering every
# operation's facts BEFORE running any operation, so an early
# Section 0 op would still be too late. Same reason the `brew trust`
# loop below runs at import time. scripts/cask-doctor.sh is also the
# manual recovery path documented in the [[homebrew]] skill.
# ============================================================
_cask_doctor = pathlib.Path(__file__).resolve().parent / "scripts" / "cask-doctor.sh"

if "--dry" not in sys.argv:
    subprocess.run(["bash", str(_cask_doctor)], check=True)

# ============================================================
# DATA: All managed packages — single source of truth
# Packages defined here are installed AND protected from cleanup.
# Anything in brew but NOT listed below will be flagged for removal.
# ============================================================

TAPS = [
    "anomalyco/tap",
    "databricks/tap",
]

# ============================================================
# TAP TRUST: Ensure taps are trusted before installing packages.
# Uses os.system (real TTY) so brew can process the confirmation.
# ============================================================
for _tap in TAPS:
    os.system(f"brew trust {_tap} 2>/dev/null")

PERSONAL_CASKS = [
    "league-of-legends",  # Games
    "claude",             # Anthropic desktop app
    # Hard dependency of opencode's built-in `claude-agent` provider (2.2.3+) —
    # NOT an experiment. The provider starts `claude` from PATH with no bundled
    # fallback, so losing this cask kills Claude models outright. Keep it
    # declared so Section 7's `brew bundle cleanup` never treats it as drift.
    "claude-code",        # Anthropic Claude Code CLI
    "brave-browser",      # Privacy-focused browser
    "spotify",            # Music streaming
    "logi-options+",      # Logitech mouse/keyboard software
    "ente-auth",          # 2FA authenticator
    "ilok-license-manager", # Audio plugin licenses
]

EVAL_CASKS = [          # Trying these out — promote or drop as needed
    "zen",
    "keepingyouawake",
    "headlamp",         # docker desktop equivalent for k8s
]

GUI_CASKS = [
    "ghostty",
    "vscodium",
    "visual-studio-code",  # The editor for the homelab workflow, see vscode_setup.py
    "bruno",
    "font-jetbrains-mono-nerd-font",
    "bitwarden",
    "obsidian",
    "opencode-desktop",

    # Opensource macos cleanup tool
    "puremac",

    # VPN client for the homelab server (tailnet)
    "tailscale-app",

    # Communication tools
    "mattermost",
    "whatsapp",
    "signal",
    "discord",

    # Music
    "reaper",

    # Video editing
    "kdenlive",

    # Media player — replaces QuickTime/Apple Music/Apple TV for local files
    "iina",

    # Container management (replaces Docker Desktop)
    "podman-desktop",

    # JetBrains IDE manager
    "jetbrains-toolbox",
]

CODING_FORMULAE = [
    # NOTE: conflicts with the v1 `opencode` formula (both ship an `opencode`
    # binary). Uninstall `opencode` manually once before the first run:
    #   brew uninstall opencode && brew install anomalyco/tap/opencode-v2
    "anomalyco/tap/opencode-v2",  # OpenCode v2 CLI
]

WORK_FORMULAE = [
    "databricks",
    "awscli",
    "openbao",   # Drop-in replacement for HashiCorp Vault (alias keeps 'vault' command working)
    "jira-cli",  # Feature-rich interactive Jira CLI (ankitpokhrel/jira-cli)
    "opentofu",  # Open source and drop-in replacement for terraform
    "prek",
]

CLI_FORMULAE = [
    # Core replacements
    "eza",        # Better ls
    "bat",        # Better cat
    "zoxide",     # Better cd
    "ripgrep",    # Better grep
    "fd",         # Better find
    "fastfetch",  # System info
    "node",       # Node.js runtime & npm package manager
    # System monitors
    "dust",       # Better du
    "btop",       # Better top
    "procs",      # Better ps
    # Git & Dev Environment
    "lazygit",         # TUI for Git
    "git-delta",       # Syntax-highlighted diffs (integrates with git, lazygit, bat)
    "gitleaks",        # Scan repos for accidentally committed secrets
    "shellcheck",      # Lint shell scripts (scripts/ci.sh runs it)
    "git-filter-repo", # Rewrite/clean git history (remove files, sensitive data)
    "gh",         # GitHub CLI
    "glab",       # GitLab CLI
    "mise",       # Polyglot runtime manager (Node, Python, etc.)
    "direnv",     # Per-project environment variables
    # Shell essentials
    "atuin",      # Shell history
    "starship",   # Prompt (beautiful terminal!)
    "antidote",   # Plugin manager
    "rsync",      # Faster file copy and mirroring over SSH
    # Terminal Image & Media Tools
    "viu",        # Rust-based image viewer (like 'cat' for images)
    "lsix",       # Grid-based 'ls' for images
    "yazi",       # Rust-based terminal file manager (with image previews)
    # Extra tools that Bluefin uses
    "tealdeer",   # Better man pages (tldr)
    "television", # Bluefin's preferred fuzzy finder (replaces fzf)
    "trash-cli",  # Safe 'rm' alternative
    "dysk",       # Better disk/mount info
    "yq",         # YAML processor
    # Container & Cluster Tools
    "podman",         # Docker-compatible container runtime (rootless, daemonless)
    "podman-compose", # docker-compose compatible (aliased as docker-compose in zshrc)
    "lazydocker",  # TUI for Docker
    "k9s",         # TUI for Kubernetes
    "kubectx",     # Fast K8s context/namespace switching
    "kubectl",     # Kubernetes CLI
    "helm",        # Kubernetes package manager
    "argocd",      # GitOps controller CLI (talks to the cluster from the shell)
    # Modern Text Editor
    "micro",  # nano replacement using nano as alias
    "duti",   # Set default apps for file types from the command line
]

# ============================================================
# SECTION 0B: REPAIR BROKEN BREW LINKS
# brew-repair fixes formulae whose links were lost, for example after an
# interrupted `brew upgrade` left opt/antidote pointing at a missing Cellar
# version. Then starship, zoxide, kubectl and the rest vanish from PATH and
# every new shell breaks. It runs at import time, like cask-doctor, because
# the repair must finish before any pyinfra fact reads brew state. It only
# touches broken formulae, and it always exits 0, so it cannot block a deploy.
# ============================================================
_brew_repair = pathlib.Path(__file__).resolve().parent / "scripts" / "brew-repair.sh"
_managed_formulae = [
    f.split("/")[-1] if len(f.split("/")) == 3 else f
    for f in CODING_FORMULAE + WORK_FORMULAE + CLI_FORMULAE
]

if "--dry" not in sys.argv:
    subprocess.run(["bash", str(_brew_repair), *_managed_formulae], check=False)

# ============================================================
# SECTION 1: TAPS & TRUST
# Both taps must be declared and trusted before any packages
# from those taps are installed.
# ============================================================
brew.tap(name="Tap AnomalyCo Opencode", src="anomalyco/tap")
brew.tap(name="Tap Databricks", src="databricks/tap")

server.shell(
    name="Trust managed taps",
    commands=[f"brew trust {t}" for t in TAPS],
)


# ============================================================
# SECTION 2: GUI APPS, FONTS & WORKSPACE
# ============================================================
brew.casks(
    name="Personal Apps",
    casks=PERSONAL_CASKS,
    upgrade=False,
)

brew.casks(
    name="Temporary apps under evaluation — promote or drop as needed.",
    casks=EVAL_CASKS,
)

brew.casks(
    name="Install GUI Apps, Fonts and tools",
    casks=GUI_CASKS,
)


# ============================================================
# SECTION 3: Coding Agents
# ============================================================
brew.packages(
    name="Install Coding Agents",
    packages=CODING_FORMULAE,
    update=True,
    latest=True,
)


# ============================================================
# SECTION 4: WORK CLI TOOLS (OpenBao & Databricks)
# ============================================================
brew.packages(
    name="Install Work CLI Tools",
    packages=WORK_FORMULAE,
    latest=True,
)


# ============================================================
# SECTION 5: MODERN TERMINAL (The Rust-based "Bluefin" Set)
# ============================================================
brew.packages(
    name="Install modern CLI tools",
    packages=CLI_FORMULAE,
    latest=True,
)


# ============================================================
# SECTION 6: CONFIG DEPLOYMENT
# ============================================================
# Ensure directories exist
config_dirs = [
    "~/.config/ghostty",
    "~/.config/starship",
    "~/.config/.jira",
    "~/.aws",
]

for d in config_dirs:
    files.directory(
        name=f"Ensure directory exists: {d}",
        path=os.path.expanduser(d),
        present=True,
    )

# Deploy Configuration Files
configs_to_sync = {
    "files/zshrc": "~/.zshrc",
    "files/zsh_plugins.txt": "~/.zsh_plugins.txt",
    "files/starship.toml": "~/.config/starship.toml",
    "files/ghostty_config": "~/.config/ghostty/config",
}

for src, dest in configs_to_sync.items():
    files.put(
        name=f"Sync {dest}",
        src=src,
        dest=os.path.expanduser(dest),
    )

files.put(
    name="Sync ~/.brew_tap_trust",
    src=io.StringIO("\n".join(f"brew trust {t} 2>/dev/null || true" for t in TAPS) + "\n"),
    dest=os.path.expanduser("~/.brew_tap_trust"),
)

_template_configs = [
    ("~/.secrets", "secrets", ["JIRA_API_TOKEN"], "0600"),
    ("~/.config/.jira/.config.yml", "jira_config", [
        "JIRA_LOGIN", "JIRA_SERVER", "JIRA_PROJECT_KEY", "JIRA_BOARD_ID",
    ], None),
    ("~/.databrickscfg", "databrickscfg", [
        "DATABRICKS_DEV_HOST", "DATABRICKS_PROD_HOST", "DATABRICKS_ACCOUNT_ID",
        "DATABRICKS_DEV_WORKSPACE_ID", "DATABRICKS_PROD_WORKSPACE_ID",
    ], None),
    ("~/.aws/config", "aws_config", [
        "AWS_ACCOUNT_ID", "AWS_LOGIN_EMAIL",
        "AWS_AIRFLOW_PROD_ACCESS_KEY_ID", "AWS_AIRFLOW_PROD_SECRET_ACCESS_KEY",
        "AWS_AIRFLOW_DEV_ACCESS_KEY_ID", "AWS_AIRFLOW_DEV_SECRET_ACCESS_KEY",
        "AWS_NDOR_AIRFLOW_ACCESS_KEY_ID", "AWS_NDOR_AIRFLOW_SECRET_ACCESS_KEY",
        "AWS_NDOR_DATABRICKS_ACCESS_KEY_ID", "AWS_NDOR_DATABRICKS_SECRET_ACCESS_KEY",
    ], "0600"),
]

for _dest, _tmpl, _vars, _mode in _template_configs:
    _deploy_template(_dest, _tmpl, _vars, _mode)

# Hush the macOS "Last Login" message (remove it as it is pretty ugly)
files.file(
    name="Hush macOS last login message",
    path=os.path.expanduser("~/.hushlogin"),
    present=True,
)


# ============================================================
# SECTION 7: CLEANUP UNMANAGED PACKAGES
# Generates a Brewfile from the lists above, shows a dry-run
# preview of what would be removed, and asks for confirmation
# before actually removing anything.
# ============================================================
def _short_name(f):
    parts = f.split("/")
    return parts[-1] if len(parts) == 3 else f

_brewfile_lines = (
    [f'tap "{t}"' for t in TAPS]
    + [f'brew "{_short_name(f)}"' for f in CODING_FORMULAE + WORK_FORMULAE + CLI_FORMULAE]
    + [f'cask "{c}"' for c in PERSONAL_CASKS + EVAL_CASKS + GUI_CASKS]
)

files.put(
    name="Write managed Brewfile for drift cleanup",
    src=io.StringIO("\n".join(_brewfile_lines) + "\n"),
    dest="/tmp/pyinfra-managed-brewfile",
)

_user_confirmed = [False]


def _preview_and_confirm():
    import subprocess
    for _tap in TAPS:
        os.system(f"brew trust {_tap} 2>/dev/null")
    print("\n--- Brew drift preview (packages not in deploy.py) ---")
    subprocess.run(
        ["brew", "bundle", "cleanup", "--file=/tmp/pyinfra-managed-brewfile"]
    )
    print()
    # Without a terminal there is nobody to answer, so keep the packages.
    # This lets the deploy run from CI or a plain pipe.
    if not sys.stdin.isatty():
        print("No terminal: skipping removal, keeping drifted packages.")
        return
    response = input("Proceed with removal? [y/N] ")
    _user_confirmed[0] = response.lower() == "y"


python.call(
    name="Preview packages to remove",
    function=_preview_and_confirm,
)

server.shell(
    name="Remove packages not in deploy.py",
    commands=[
        *[f"brew trust {t} 2>/dev/null || true" for t in TAPS],
        "brew bundle cleanup --force --file=/tmp/pyinfra-managed-brewfile",
        "brew autoremove",
    ],
    _if=lambda: _user_confirmed[0],
)


# ============================================================
# SECTION 8: OPENCODE CONFIG
# ============================================================
_deploy_dir = str(pathlib.Path(__file__).resolve().parent)
os.environ.setdefault(
    "OPENCODE_SKILLS_PATH",
    os.path.join(_deploy_dir, "opencode-config", "skills"),
)
# The org skills and personal skills live in the private repository
# github.com/wardgielis/opencode-private-skills. The config reads them from a clone.
os.environ.setdefault(
    "OPENCODE_PRIVATE_SKILLS_PATH",
    os.path.expanduser("~/dev/opencode-private-skills/skills"),
)
_private_skills_clone = os.path.expanduser("~/dev/opencode-private-skills")

# Clone the private skills once, then fast-forward it on every deploy. The SSH key
# comes from the Bitwarden agent. A failed pull (local changes, no network, a locked
# vault) only prints a warning, because the old skills still work.
server.shell(
    name="Clone or update the private OpenCode skills",
    commands=[
        f'if [ ! -d "{_private_skills_clone}/.git" ]; then '
        f'mkdir -p "$(dirname "{_private_skills_clone}")" && '
        f'git clone --quiet git@github.com:wardgielis/opencode-private-skills.git "{_private_skills_clone}" '
        f'|| echo "WARNING: could not clone the private skills. Check the SSH key in Bitwarden." >&2; '
        f'elif ! git -C "{_private_skills_clone}" pull --quiet --ff-only; then '
        f'echo "WARNING: could not update {_private_skills_clone}. Check for local changes or the network." >&2; '
        "fi",
    ],
)
# PyCharm's built-in MCP server (Settings > Tools > MCP Server). It is enabled per IDE
# *installation* (options/mcpServer.xml, application-level), so one entry serves every
# project open in that IDE instance; a tool call picks the target project by projectPath.
# Use the streamable-HTTP endpoint /stream, not the legacy /sse endpoint: /sse is GET-only
# and opencode's `remote` transport POSTs to it, which fails with HTTP 405.
# The port is chosen per IDE *launch*, so this default can go stale when PyCharm
# restarts: re-read it (Settings > Tools > MCP Server, or the pycharm skill's
# scripts/find-endpoint.sh) and override PYCHARM_MCP_URL in .env if it changed.
os.environ.setdefault("PYCHARM_MCP_URL", "http://127.0.0.1:64462/stream")

# Argo CD MCP server (argoproj-labs/mcp-for-argocd, run via `npx argocd-mcp`). No sensible
# default exists for these — leave blank until you generate an API token in Argo CD
# (Settings > Accounts, or `argocd account generate-token`) and set both in .env. Blank
# values mean the MCP server is wired but inert (it'll fail to auth, not break the deploy).
os.environ.setdefault("ARGOCD_BASE_URL", "")
os.environ.setdefault("ARGOCD_API_TOKEN", "")

# ClickHouse MCP servers (ClickHouse/mcp-clickhouse, run via `uvx mcp-clickhouse`), one per
# environment. Blank until set in .env; use read-only ClickHouse users. Needs EduVPN.
for _ch_var in (
    "CLICKHOUSE_DEV_USER",
    "CLICKHOUSE_DEV_PASSWORD",
    "CLICKHOUSE_PROD_USER",
    "CLICKHOUSE_PROD_PASSWORD",
):
    os.environ.setdefault(_ch_var, "")

# Grafana MCP server (grafana/mcp-grafana, run via `uvx mcp-grafana`). Set the instance URL and
# a service account token in .env. The server runs WITH write tools enabled, so the token's
# folder permissions are the only limit on what an agent can change: scope it to one folder.
# Blank values mean the server is wired but inert.
os.environ.setdefault("GRAFANA_URL", "")
os.environ.setdefault("GRAFANA_SERVICE_ACCOUNT_TOKEN", "")

files.directory(
    name="Ensure ~/.config/opencode exists",
    path=os.path.expanduser("~/.config/opencode"),
    present=True,
)

files.directory(
    name="Remove legacy ~/.config/opencode/skills (repo is source of truth)",
    path=os.path.expanduser("~/.config/opencode/skills"),
    present=False,
)

files.put(
    name="Sync OpenCode config",
    src=io.StringIO(_render_opencode_config("laptop")),
    dest=os.path.expanduser("~/.config/opencode/opencode.jsonc"),
)

files.put(
    name="Sync OpenCode AGENTS.md",
    src=io.StringIO(_render_opencode_agents("laptop")),
    dest=os.path.expanduser("~/.config/opencode/AGENTS.md"),
)

_opencode_package = files.put(
    name="Sync OpenCode package.json",
    src=str(pathlib.Path(__file__).parent / "opencode-config" / "package.json"),
    dest=os.path.expanduser("~/.config/opencode/package.json"),
)

server.shell(
    name="Install OpenCode plugins",
    commands=["cd ~/.config/opencode && npm install --silent"],
    # Re-run when package.json changed (dependency bump) as well as on a fresh
    # machine; otherwise a dependency change would never be installed.
    _if=lambda: _opencode_package.did_change()
    or not os.path.exists(os.path.expanduser("~/.config/opencode/node_modules")),
)

files.directory(
    name="Ensure ~/.config/opencode/plugins exists",
    path=os.path.expanduser("~/.config/opencode/plugins"),
    present=True,
)

# Pre-V2 plugin layout was a single file; V2 uses a directory per plugin with a
# server (`index.ts`) and optional TUI (`tui.ts`) entrypoint.
files.file(
    name="Remove legacy single-file skill-freshness plugin",
    path=os.path.expanduser("~/.config/opencode/plugins/skill-freshness.ts"),
    present=False,
)

files.sync(
    name="Sync skill-freshness plugin",
    src=str(pathlib.Path(__file__).parent / "opencode-config" / "plugins" / "skill-freshness"),
    dest=os.path.expanduser("~/.config/opencode/plugins/skill-freshness"),
    delete=True,
)

# opencode 2.2.3 replaced the `@khalilgharbaoui/opencode-claude-code-plugin`
# with the built-in `claude-agent` provider. Remove the plugin's package cache
# and its Claude-session mapping so machines that used it converge cleanly.
# The `claude` / `claude-code` casks stay: the native provider needs them.
for _legacy_claude_data in (
    "~/.cache/opencode/npm/@khalilgharbaoui",
    "~/.local/state/opencode-claude-code-plugin",
):
    files.directory(
        name=f"Remove legacy Claude Code plugin data ({_legacy_claude_data})",
        path=os.path.expanduser(_legacy_claude_data),
        present=False,
    )


# ============================================================
# SECTION 8A: VS CODE (app, extensions, settings, homelab SSH host)
# Lives in its own file so that it can also run alone:
#   uv run pyinfra @local vscode_setup.py
# ============================================================
local.include("vscode_setup.py")


# ============================================================
# SECTION 9: REAPER CONFIG
# ============================================================
_reaper_dir = os.path.expanduser("~/Library/Application Support/REAPER")

files.directory(
    name="Ensure REAPER ColorThemes dir exists",
    path=os.path.join(_reaper_dir, "ColorThemes"),
    present=True,
)

files.put(
    name="Sync Reapertips theme",
    src=str(pathlib.Path(__file__).parent / "reaper-config" / "ColorThemes" / "Reapertips Theme.ReaperThemeZip"),
    dest=os.path.join(_reaper_dir, "ColorThemes", "Reapertips Theme.ReaperThemeZip"),
)

files.put(
    name="Sync reaper-themeconfig.ini",
    src=str(pathlib.Path(__file__).parent / "reaper-config" / "reaper-themeconfig.ini"),
    dest=os.path.join(_reaper_dir, "reaper-themeconfig.ini"),
)

files.put(
    name="Sync reaper-mouse.ini",
    src=str(pathlib.Path(__file__).parent / "reaper-config" / "reaper-mouse.ini"),
    dest=os.path.join(_reaper_dir, "reaper-mouse.ini"),
)



# ============================================================
# SECTION 10: MACOS SYSTEM PREFERENCES (GNOME-LIKE SETUP)
# ============================================================

server.shell(
    name="Configure Dock (GNOME-like)",
    commands=[
        # Auto-hide the Dock — like GNOME's hidden bottom bar
        "defaults write com.apple.dock autohide -bool true",
        # Don't show recent apps in Dock
        "defaults write com.apple.dock show-recents -bool false",
        # Faster Dock show/hide animation (snappier like GNOME)
        "defaults write com.apple.dock autohide-delay -float 0.0",
        "defaults write com.apple.dock autohide-time-modifier -float 0.4",
        # Faster Mission Control / Expose animation
        "defaults write com.apple.dock expose-animation-duration -float 0.1",
        # Don't auto-rearrange Spaces — GNOME keeps workspaces in fixed order
        "defaults write com.apple.dock mru-spaces -bool false",
        # Hot corner: top-left = Mission Control (like GNOME Activities overview)
        "defaults write com.apple.dock wvous-tl-corner -int 2",
        "defaults write com.apple.dock wvous-tl-modifier -int 0",
        "killall Dock",
    ],
)

server.shell(
    name="Configure Finder (GNOME-like)",
    commands=[
        # Show hidden files — Linux default behavior
        "defaults write com.apple.finder AppleShowAllFiles -bool true",
        # List view as default — closer to Nautilus list view
        "defaults write com.apple.finder FXPreferredViewStyle -string 'Nlsv'",
        # Show external drives on Desktop
        "defaults write com.apple.finder ShowExternalHardDrivesOnDesktop -bool true",
        # Show path bar at bottom — like Nautilus breadcrumb bar
        "defaults write com.apple.finder ShowPathbar -bool true",
        # Show status bar at bottom (item count, disk space)
        "defaults write com.apple.finder ShowStatusBar -bool true",
        # Search current folder by default (not whole Mac) — Nautilus behavior
        "defaults write com.apple.finder FXDefaultSearchScope -string 'SCcf'",
        # Keep folders on top when sorting by name
        "defaults write com.apple.finder _FXSortFoldersFirst -bool true",
        # Always show file extensions
        "defaults write NSGlobalDomain AppleShowAllExtensions -bool true",
        # Disable warning when changing file extension
        "defaults write com.apple.finder FXEnableExtensionChangeWarning -bool false",
        # Show full POSIX path in Finder window title
        "defaults write com.apple.finder _FXShowPosixPathInTitle -bool true",
        "killall Finder",
    ],
)

server.shell(
    name="Configure global macOS settings (GNOME-like)",
    commands=[
        # Dark mode
        "defaults write NSGlobalDomain AppleInterfaceStyle -string 'Dark'",
        # Double-click title bar maximizes window — GNOME default behavior
        "defaults write NSGlobalDomain AppleActionOnDoubleClick -string 'Maximize'",
        # Disable swipe back/forward in browsers (conflicts with workspace gestures)
        "defaults write NSGlobalDomain AppleEnableSwipeNavigateWithScrolls -bool false",
        # Always use tabs when opening documents
        "defaults write NSGlobalDomain AppleWindowTabbingMode -string 'always'",
        # Full keyboard access — Tab cycles through all UI controls, not just text fields
        "defaults write NSGlobalDomain AppleKeyboardUIMode -int 3",
        # Faster key repeat — Linux/GNOME terminal feel
        "defaults write NSGlobalDomain KeyRepeat -int 2",
        "defaults write NSGlobalDomain InitialKeyRepeat -int 25",
        # Disable automatic window animations (snappier)
        "defaults write NSGlobalDomain NSAutomaticWindowAnimationsEnabled -bool false",
        # Custom menu keyboard shortcuts: Cmd+L = Lock Screen, Cmd+. = Emoji & Symbols
        "defaults write NSGlobalDomain NSUserKeyEquivalents -dict-add 'Lock Screen' '@l' 'Emoji & Symbols' '@.'",
    ],
)

server.shell(
    name="Configure trackpad (GNOME-like)",
    commands=[
        # Tap to click — common on Linux trackpads
        "defaults write com.apple.AppleMultitouchTrackpad Clicking -bool true",
        "defaults write com.apple.driver.AppleBluetoothMultitouch.trackpad Clicking -bool true",
    ],
)

server.shell(
    name="Enable Ghostty Finder services",
    commands=[
        # Activate Ghostty's built-in macOS services in the Finder right-click menu
        "defaults write pbs NSServicesStatus -dict-add 'com.mitchellh.ghostty - New Ghostty Window Here - openWindow' '{enabled_context_menu = 1; enabled_services_menu = 1;}'",
        "defaults write pbs NSServicesStatus -dict-add 'com.mitchellh.ghostty - New Ghostty Tab Here - openTab' '{enabled_context_menu = 1; enabled_services_menu = 1;}'",
        "/System/Library/CoreServices/pbs -update",
    ],
)

server.shell(
    name="Disable noisy Apple services",
    commands=[
        # Disable Siri service and menu bar icon
        "defaults write com.apple.assistant.support 'Assistant Enabled' -bool false",
        "defaults write com.apple.Siri StatusMenuVisible -bool false",
        "defaults write com.apple.Siri SiriPrefStashedStatusMenuVisible -bool false",
        # Disable Siri Suggestions and web search in Spotlight — local results only
        (
            "defaults write com.apple.spotlight orderedItems -array"
            " '{enabled = 1; name = APPLICATIONS;}'"
            " '{enabled = 1; name = SYSTEM_PREFS;}'"
            " '{enabled = 1; name = DIRECTORIES;}'"
            " '{enabled = 1; name = PDF;}'"
            " '{enabled = 1; name = FONTS;}'"
            " '{enabled = 1; name = DOCUMENTS;}'"
            " '{enabled = 1; name = MESSAGES;}'"
            " '{enabled = 1; name = CONTACT;}'"
            " '{enabled = 1; name = EVENT_TODO;}'"
            " '{enabled = 1; name = IMAGES;}'"
            " '{enabled = 1; name = BOOKMARKS;}'"
            " '{enabled = 0; name = MUSIC;}'"
            " '{enabled = 0; name = MOVIES;}'"
            " '{enabled = 0; name = PRESENTATIONS;}'"
            " '{enabled = 0; name = SPREADSHEETS;}'"
            " '{enabled = 0; name = SOURCE;}'"
            " '{enabled = 0; name = MENU_DEFINITION;}'"
            " '{enabled = 0; name = MENU_OTHER;}'"
            " '{enabled = 0; name = MENU_CONVERSION;}'"
            " '{enabled = 0; name = MENU_EXPRESSION;}'"
            " '{enabled = 0; name = MENU_WEBSEARCH;}'"
            " '{enabled = 0; name = MENU_SPOTLIGHT_SUGGESTIONS;}'"
        ),
        # Disable Game Center menu bar icon
        "defaults write com.apple.GameCenter GKShowOnMenuBar -bool false",
        # Silent crash reporter — no more popup dialogs
        "defaults write com.apple.CrashReporter DialogType -string 'none'",
        # Prevent .DS_Store files on network and USB/external volumes
        "defaults write com.apple.desktopservices DSDontWriteNetworkStores -bool true",
        "defaults write com.apple.desktopservices DSDontWriteUSBStores -bool true",
    ],
)

server.shell(
    name="Disable autocorrect and smart punctuation",
    commands=[
        # Disable spell autocorrect
        "defaults write NSGlobalDomain NSAutomaticSpellingCorrectionEnabled -bool false",
        # Disable auto-capitalisation
        "defaults write NSGlobalDomain NSAutomaticCapitalizationEnabled -bool false",
        # Disable smart dashes (-- → —)
        "defaults write NSGlobalDomain NSAutomaticDashSubstitutionEnabled -bool false",
        # Disable period insertion on double-space
        "defaults write NSGlobalDomain NSAutomaticPeriodSubstitutionEnabled -bool false",
        # Disable smart quotes (" → "")
        "defaults write NSGlobalDomain NSAutomaticQuoteSubstitutionEnabled -bool false",
    ],
)

files.put(
    name="Deploy global gitignore",
    src=str(pathlib.Path(__file__).parent / "files" / "gitignore_global"),
    dest=os.path.expanduser("~/.gitignore_global"),
    mode="0644",
)

server.shell(
    name="Configure global gitignore",
    commands=[
        "git config --global core.excludesfile ~/.gitignore_global",
    ],
)

files.put(
    name="Deploy file type associations (duti)",
    src=str(pathlib.Path(__file__).parent / "files" / "duti"),
    dest=os.path.expanduser("~/.duti"),
    mode="0644",
)

server.shell(
    name="Apply file type associations",
    commands=[
        "duti ~/.duti",
    ],
)
