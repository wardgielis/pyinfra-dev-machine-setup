---
name: opencode
description: Use when editing or managing opencode in this repo — configuration (files/opencode_config.jsonc), plugins (opencode-config/plugins/), AGENTS.md (files/opencode_agents_core.md and files/opencode_agents_laptop.md), or skills (opencode-config/skills/). Covers the repo-to-live file map, the repo-first editing rule, deploy.py Section 8 sync, and the skill authoring workflow (frontmatter, naming, lifecycle, size, vendoring, validation). For generic opencode configuration (schema, agents, permissions, MCP, plugin API) use the upstream docs.
metadata:
  review_after: "2027-01-23"
  docs_url: "https://opencode.ai/docs/skills/"
---

# opencode

This skill is the operating manual for managing **opencode itself in this repo**. Every opencode asset — config, plugins, AGENTS.md, and skills — is authored as code, public and version-controlled, then deployed to `~/.config/opencode` by pyinfra.

**Goal**: a fresh machine gets exactly the same opencode setup. The repo is the single source of truth; `~/.config/opencode` is a deploy artifact.

**Upstream reference**: [opencode docs](https://opencode.ai/docs/) cover generic configuration — schema, agents, permissions, MCP, and the plugin API. This repo has no local generic-config skill; the repo-specific operating manual is this file.

---

## Repo-first rule

**Never hand-edit `~/.config/opencode/`.** Edit the repo file, then sync via `deploy.py` Section 8 (`uv run pyinfra @local deploy.py`). Direct local edits get overwritten on the next deploy and are lost on a new machine.

## Repo → live file map

| Asset | Edit here (repo) | Live path (deploy artifact) | Sync mechanism |
|---|---|---|---|
| Config | `files/opencode_config.jsonc` | `~/.config/opencode/opencode.jsonc` | `_deploy_template()` (uses `string.Template`, `$$` escapes `$`; requires `OPENCODE_SKILLS_PATH` env) |
| Plugins | `opencode-config/plugins/<id>/` | `~/.config/opencode/plugins/<id>/` | `files.sync` + `npm install` |
| Plugin deps | `opencode-config/package.json` | `~/.config/opencode/package.json` | `files.put` + `npm install` |
| AGENTS.md | `files/opencode_agents_core.md` + `files/opencode_agents_laptop.md` | `~/.config/opencode/AGENTS.md` | `files.put` (rendered) |
| Skills (public) | `opencode-config/skills/<name>/SKILL.md` | loaded via the config `skills` array (no copy) | none — read live from repo |
| Skills (private) | `skills/<name>/SKILL.md` in github.com/wardgielis/opencode-private-skills | `~/dev/opencode-private-skills/skills`, second entry in the `skills` array | deploy.py Section 8 clones or pulls `--ff-only` |

Key details:

- **Config**: the template renders `$$schema` → `$schema`, and the V2 `skills` array is substituted from `OPENCODE_SKILLS_PATH`. It defines no provider plugin: Claude runs through opencode's built-in `claude-agent` provider (see below). `opencode.jsonc` in the repo is powered by these templates, not a standalone file; keep it that way. The config is **native V2** (`policies`, `mcp.servers`, `skills` array, and `providers.*.settings` when a provider needs options) — do not reintroduce V1 keys (`plugin`, `provider.*.options`, `disabled_providers`, `skills.paths`).
- **Plugins**: repo-versioned, deploy-synced. Each plugin is a directory (`opencode-config/plugins/<id>/`) with a server entrypoint (`index.ts`) and, when it needs the terminal UI, a TUI entrypoint (`tui.ts`) importing `@opencode/plugin/tui`. The freshness plugin (`skill-freshness/`) shows a stale-skill toast from `tui.ts` on TUI startup — announced from `setup()` after a 1.5 s deferral, with `session.created` kept as a fallback and one guard shared by both, so it appears on the home screen and on resumed sessions too, at most once per run. Every run appends one line to `~/.local/share/opencode/log/skill-freshness.log` (`trigger=… stale=N toast=shown`), the quickest way to tell whether the plugin ran. When adding a plugin, put the source under `opencode-config/plugins/<id>/`, add any npm dependency to `opencode-config/package.json`, then run deploy so `npm install` picks it up.

  Entrypoints are resolved by `@opencode/plugin`'s `host.resolve`: `index.ts` is the **server** entrypoint (loads for every client), `tui.ts` the **terminal UI** entrypoint. Only the terminal CLI/TUI reconciles TUI plugins — the desktop app does not, so a toast emitted from `tui.ts` is invisible there. V2 has **no server-side** toast or log API (V1's `client.tui.showToast` / `client.app.log` are gone), so any user-facing notice must live in `tui.ts`.

  **Startup-hook gotcha**: plugins load *after* the client's event stream connects — the log shows `"event stream connected"` roughly 20 ms before `stage=setup plugin=…`. A `server.connected` listener registered in `setup()` therefore never fires (confirmed with a pty capture in which the handler never ran). Do startup work directly in `setup()`, deferred with `setTimeout` so the first frame commits before `ui.toast.show`; use `session.created` only as an extra fallback.

  **JSONC parsing gotcha**: plugins that read `opencode.jsonc` must strip comments string-aware. A naive `raw.replace(/\/\/.*$/gm, "")` corrupts `"$schema": "https://…"`, `JSON.parse` then throws, and a `try/catch` fallback silently degrades the plugin to a no-op. `skill-freshness/tui.ts` carries `parseJsonc()` for this.
- **AGENTS.md**: always edit `files/opencode_agents_core.md` (shared) or `files/opencode_agents_laptop.md` (laptop only).

## Claude Agent provider

Claude models run through opencode's **built-in** provider since 2.2.3 (PR #58782): no
plugin, no npm dependency, no config entry. It starts the installed `claude` CLI through
the official Claude Agent SDK, and opencode keeps its own tools, permissions, AGENTS.md,
skills, MCP servers and compaction.

- **Provider id**: `claude-agent` ("Claude Agent"). Models are `claude-agent/opus`,
  `claude-agent/sonnet`, `claude-agent/haiku` plus full ids, with effort as a variant:
  `claude-agent/opus#high` (`low|medium|high|xhigh|max`).
- **Requirements**: Claude Code ≥ 2.1.248 on `PATH` (declared in `deploy.py` as the
  `claude-code` cask) and a `claude auth login`. Local only — skipped in remote workspaces.
- **One-time connect**: `/connect` → Claude Agent, or
  `opencode auth login claude-agent --method claude-login`. That records the choice in
  `auth.json`; the login itself stays with `claude`.
- **Config is optional**: `providers.claude-agent.settings` / `headers` / `body` exist only
  for gateways (`baseURL` → `ANTHROPIC_BASE_URL`, `apiKey`, `authToken`, timeouts).
  `OPENCODE_CLAUDE_PATH` selects a non-PATH `claude`.
- **Not read**: `~/.claude` settings, `CLAUDE.md`, hooks, MCP servers and skills. Rules
  come from `AGENTS.md`; nothing Claude-Code-side should be relied on.
- **Legacy**: the pre-2.2.3 `@khalilgharbaoui/opencode-claude-code-plugin` (and
  openchamber's archived `opencode-claude`) is superseded. `deploy.py` Section 8 removes
  its cache and state; the casks stay because the native provider needs them.
- **Troubleshooting**: "If the `claude-agent` provider dies" in `files/opencode_agents_laptop.md`
  (missing/outdated `claude`, `OPENCODE_CLAUDE_PATH`, cask-doctor).

## Skills lifecycle

### Where skills live (single source of truth)

- **Repo path**: `opencode-config/skills/<name>/SKILL.md` for public skills, and `skills/<name>/SKILL.md` in the private repo github.com/wardgielis/opencode-private-skills for org and personal skills. These are the only locations we author skills in. Both are registered through the config `skills` array, which has the highest precedence. Skill names must be unique across the two repos.
- **opencode reads more than that.** V2 also discovers `~/.claude/skills` and `~/.agents/skills` (global compatibility sources, lowest precedence), `~/.config/opencode/skills`, and project `.opencode/skills` / `.claude/skills` / `.agents/skills`. Claude Desktop syncs skills into `~/.claude/skills/synced/`, so they show up in `<available_skills>` too.
- **Duplicate IDs are deterministic, not random**: the source registered later wins, so a repo skill overrides a same-ID skill from `~/.claude/skills`. Keep IDs unique anyway, to avoid surprises.
- **Hide skills you do not want** with `skill.use` deny policies in `files/opencode_config.jsonc` (action `skill.use`; the older `skill` action name is rejected by the schema). Claude-app-only skills (browser panes, computer use, Docs and Drive connectors, memory import) are denied there.
- **`~/.config/opencode/skills` is deprecated** — deploy.py removes it (`files.directory present=False`). Never put skills there.

### Creating or updating a skill

1. Create directory `opencode-config/skills/<name>/SKILL.md`.
2. **Name rules**: lowercase alphanumeric + single hyphens, 1-64 chars, must EXACTLY match the directory name, matching `^[a-z0-9]+(-[a-z0-9]+)*$`.
3. **Frontmatter** (YAML at top, starts with `---`):
   - `name` — required, validated (see above)
   - `description` — required, 1-1024 chars; specific enough for the agent to choose correctly, starting with "Use when ..."
   - `license`, `compatibility`, `metadata` — optional
   - Custom repo metadata keys: `review_after` (ISO date, consumed by the skill-freshness plugin to flag out-of-date skills), `docs_url` (reference link), and `version_pinned` (the tool/runtime version the skill targets, e.g. `3.12+` or `polars >= 2.0`). Set `review_after` ~1 month out when authoring/updating.
4. **Body structure**: start with `# <name>`, then a goal, then short sections. Cross-link related skills with a `**Related skills**:` line and route to alternatives (e.g. [[spark]] vs [[polars]]). Use existing skills (e.g. [[pyinfra]], [[homebrew]]) as the style reference.
5. **Size**: keep the skill in one `SKILL.md` up to ~500 lines. Past that, move depth into `references/<topic>.md`, link it from the skill body, and open every reference file with a `## Contents` line so it can be skimmed.

### Lifecycle: generic vs org-specific

- **Generic skills** (public, safe for anyone): commit them — the repo is public and mirrors to GitHub.
- **Org-specific and personal skills** (internal infrastructure, workspace URLs, org names): put them in the private repo github.com/wardgielis/opencode-private-skills under `skills/<name>/SKILL.md`, on a branch, through a pull request. Never in this public repo. The config reads them from `${OPENCODE_PRIVATE_SKILLS_PATH}` (laptop `~/dev/opencode-private-skills/skills`, server `/opt/opencode-private-skills`, synced daily from main by `opencode-sync`). Never put a secret in any skill. The six old org skill names stay in `.gitignore` as a guard.

### Vendored skills

When a skill is copied from an upstream project (e.g. the official Polars skill):

- Keep the upstream `LICENSE` next to `SKILL.md`.
- Add `VENDORED.md` with the source repository, tag, commit, copy date, the files copied, and every local change.
- Patch upstream examples for the pinned version and record each patch in `VENDORED.md`.
- Keep the upstream text where it is still correct; put local additions in clearly marked sections.

### Validation checklist

- `SKILL.md` spelled in all caps
- frontmatter present with `name` + `description`; `name` exactly matches the directory and is unique across ALL locations
- `description` starts with "Use when", is at most 1024 chars, and names the class of work so it triggers even when the user does not name the tool
- every file under `opencode-config/skills/`, never under `~/.config/opencode/skills`
- code fences balanced; every cross-link to another skill points to an existing skill directory
- examples executed against the installed versions, including each example patched in a vendored skill
- three realistic sample prompts run through the skill and the output checked against it; for a rigorous version (baseline comparison, assertions, benchmark, review viewer, description tuning) use [[skill-creator]], and run its `scripts/quick_validate.py`, which automates the checks above

## Reloading

Skills are injected into `<available_skills>` at session start. After adding/updating a skill you must restart opencode (or start a new session) before an agent can see it. Loading is on-demand via the `skill` tool; an agent reads the full SKILL.md by its `<location>` path only when relevant.

Plugin *code* is hot-reloaded by the file watcher, but provider/provider-settings are read when the server starts. **Quitting chat sessions does not restart the app** — the background service (`pgrep -f 'opencode-cli serve'`) and the desktop app keep running. To force a clean re-read, fully quit and relaunch OpenCode, or run `opencode service restart` / `opencode reload`.
