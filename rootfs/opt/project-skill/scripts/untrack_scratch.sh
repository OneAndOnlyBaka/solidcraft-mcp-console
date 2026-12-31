#!/bin/sh
# Takes working states (reviews, previews, measuring sheets, check results) out of a
# project's Git repository. The files stay on disk, the history stays as it is.
#   sh untrack_scratch.sh [--dry-run] <project folder>
# Puts the block "working states" of the template into the project's .gitignore, stops
# tracking the files it covers, and commits only that. Running it again changes nothing.
set -eu

DRY=no
if [ "${1:-}" = "--dry-run" ]; then DRY=yes; shift; fi
if [ "$#" -ne 1 ]; then
  echo "usage: sh untrack_scratch.sh [--dry-run] <project folder>" >&2
  exit 2
fi
TEMPLATE="$(cd "$(dirname "$0")/.." && pwd)/template/gitignore"
cd "$1"
if [ ! -e .git ]; then
  echo "error: $1 is not the top folder of a Git repository" >&2
  exit 1
fi
GIT_DIR="$(git rev-parse --absolute-git-dir)"

for state in MERGE_HEAD CHERRY_PICK_HEAD REVERT_HEAD rebase-merge rebase-apply index.lock; do
  if [ -e "${GIT_DIR}/${state}" ]; then
    echo "error: Git is in the middle of something here (${state}); nothing changed" >&2
    exit 1
  fi
done
if ! git rev-parse -q --verify HEAD >/dev/null; then
  echo "error: no commit yet; nothing changed" >&2
  exit 1
fi
if ! git diff --cached --quiet; then
  echo "error: changes are staged for a commit; commit or unstage them first; nothing changed" >&2
  exit 1
fi
if [ -n "$(git status --porcelain -- .gitignore)" ]; then
  echo "error: .gitignore has changes that are not committed; nothing changed" >&2
  exit 1
fi

WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT

# The new .gitignore: the template's block first, then what was there without an older block.
BEGIN='# >>> working states'
END='# <<< working states'
awk -v b="${BEGIN}" -v e="${END}" 'index($0, b) == 1 { on = 1 } on { print } index($0, e) == 1 { on = 0 }' \
  "${TEMPLATE}" > "${WORK}/ignore"
if [ ! -s "${WORK}/ignore" ]; then
  echo "error: no block \"working states\" in ${TEMPLATE}" >&2
  exit 1
fi
if [ -f .gitignore ]; then
  if [ "$(grep -c "^${BEGIN}" .gitignore)" != "$(grep -c "^${END}" .gitignore)" ]; then
    echo "error: the block \"working states\" in .gitignore is damaged; nothing changed" >&2
    exit 1
  fi
  echo >> "${WORK}/ignore"
  awk -v b="${BEGIN}" -v e="${END}" '
    index($0, b) == 1 { on = 1 }
    !on && (started || $0 != "") { print; started = 1 }
    index($0, e) == 1 { on = 0 }' .gitignore >> "${WORK}/ignore"
fi

# Which tracked files does the block cover? Only the block: what the project's own rules
# ignore and somebody added on purpose (git add -f) stays.
awk -v e="${END}" '{ print } index($0, e) == 1 { exit }' "${WORK}/ignore" > "${WORK}/block"
git ls-files -z -c -i --exclude-from="${WORK}/block" > "${WORK}/files"
COUNT="$(tr -dc '\0' < "${WORK}/files" | wc -c | tr -d ' ')"

SAME=no
if [ -f .gitignore ] && cmp -s .gitignore "${WORK}/ignore"; then SAME=yes; fi
if [ "${SAME}" = yes ] && [ "${COUNT}" = 0 ]; then
  echo "nothing to do"
  exit 0
fi
[ "${SAME}" = yes ] || echo ".gitignore: rules for working states"
echo "no longer tracked, kept on disk: ${COUNT} files"
tr '\0' '\n' < "${WORK}/files" | sed -E 's|/[^/]*$|/|' | sort | uniq -c
if [ "${DRY}" = yes ]; then
  echo "dry run: nothing changed"
  exit 0
fi

[ "${SAME}" = yes ] || cat "${WORK}/ignore" > .gitignore
git add .gitignore
[ "${COUNT}" = 0 ] || git --literal-pathspecs rm -q --cached --pathspec-from-file="${WORK}/files" --pathspec-file-nul
MESSAGE="${UNTRACK_MESSAGE:-Stop tracking working states (reviews, previews, checks)}"
git commit -q -m "${MESSAGE}"
echo "committed: $(git log -1 --format='%h %s')"
