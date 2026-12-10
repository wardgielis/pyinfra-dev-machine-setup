#!/usr/bin/env bash
#
# brew-repair — repair Homebrew formulae whose links were lost.
#
# An interrupted `brew upgrade` can leave a formula in a half-done state:
#
#   * the opt link points at a Cellar version that no longer exists
#     (for example opt/antidote -> Cellar/antidote/2.4.0 when only 2.3.0 is left)
#   * the keg exists but nothing is linked into bin/ or lib/
#
# Then the binaries vanish from PATH. Shell startup fails with "command not
# found" (starship, zoxide, atuin, mise, kubectl) and "no such file" (antidote).
#
# This script finds those formulae and reinstalls them, then links them.
#
# Usage:
#   brew-repair.sh <formula> [<formula> ...]
#
# Safe by design:
#   * Formulae that are not installed are skipped. The deploy installs them.
#   * Keg-only formulae are skipped. Homebrew never links them on purpose.
#   * Healthy formulae are never touched. A clean machine prints only the
#     summary line.
#   * It never uninstalls, never runs `brew cleanup`, and never removes packages.
#     That keeps it separate from the Section 7 removal prompt in deploy.py.
#   * It always exits 0. A failed repair prints a warning and the deploy goes
#     on, so one bad formula cannot block the rest of the run.
#
# Used by deploy.py at load time, next to cask-doctor.sh.

set -uo pipefail

if ! command -v brew >/dev/null 2>&1; then
    echo "brew-repair: brew not found, skipping"
    exit 0
fi

prefix="$(brew --prefix)"
broken=()
failed=()

is_broken() {
    local formula="$1"
    local info opt_link
    info="$(brew info --json=v2 --formula "$formula" 2>/dev/null)" || return 1

    # Keg-only formulae are not linked on purpose. Skip them.
    [[ "$(jq -r '.formulae[0].keg_only' <<<"$info")" == "true" ]] && return 1

    # The formula is installed only if brew reports an installed version.
    [[ "$(jq -r '.formulae[0].installed | length' <<<"$info")" -gt 0 ]] || return 1

    # Dangling opt link: the symlink exists but its target does not.
    opt_link="$prefix/opt/$formula"
    if [[ -L "$opt_link" && ! -e "$opt_link" ]]; then
        return 0
    fi

    # Installed but not linked: binaries are missing from the prefix.
    [[ "$(jq -r '.formulae[0].linked_keg' <<<"$info")" == "null" ]]
}

for formula in "$@"; do
    if is_broken "$formula"; then
        broken+=("$formula")
    fi
done

for formula in "${broken[@]}"; do
    echo "brew-repair: repairing '$formula' (broken link or missing keg)"
    # </dev/null: brew asks y/n when stdin is a terminal, which would hang the
    # deploy. With no stdin brew proceeds without asking.
    if brew reinstall --formula "$formula" </dev/null && brew link --overwrite "$formula" </dev/null; then
        :
    else
        echo "brew-repair: WARNING could not repair '$formula'"
        failed+=("$formula")
    fi
done

# Dependency kegs are not in deploy.py, so the loop above never sees them.
# An interrupted upgrade can leave them unlinked too (brew doctor reports
# "unlinked kegs"). Relink any installed, non-keg-only formula that is not
# linked. Plain `brew link` never overwrites a file, so a conflict fails
# loudly instead of replacing a binary.
unlinked=()
while IFS= read -r name; do
    [[ -n "$name" ]] && unlinked+=("$name")
done < <(brew info --json=v2 --installed 2>/dev/null \
    | jq -r '.formulae[] | select(.linked_keg == null and .keg_only == false) | .name')

for formula in "${unlinked[@]}"; do
    echo "brew-repair: relinking unlinked keg '$formula'"
    if ! brew link "$formula" </dev/null >/dev/null 2>&1; then
        echo "brew-repair: WARNING could not link '$formula' (conflict?)"
        failed+=("$formula")
    fi
done

if [[ ${#broken[@]} -eq 0 && ${#unlinked[@]} -eq 0 ]]; then
    echo "brew-repair: all formulae healthy"
    exit 0
fi

if [[ ${#failed[@]} -gt 0 ]]; then
    echo "brew-repair: repaired ${#broken[@]} formula(s), relinked ${#unlinked[@]} keg(s), ${#failed[@]} failure(s): ${failed[*]}"
else
    echo "brew-repair: repaired ${#broken[@]} formula(s), relinked ${#unlinked[@]} keg(s)"
fi
exit 0
