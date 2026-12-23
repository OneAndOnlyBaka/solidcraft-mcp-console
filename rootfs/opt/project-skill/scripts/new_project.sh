#!/bin/sh
# Creates a project folder in the workspace with its own Git repository.
#   sh new_project.sh <folder> <MainFile>
#   <folder>    lower case with hyphens, e.g. tablet-stand
#   <MainFile>  name of the main design without ".sc", e.g. TabletStand
# The design itself is created afterwards, in SolidCraft.
set -eu

if [ "$#" -ne 2 ]; then
  echo "usage: sh new_project.sh <folder> <MainFile>" >&2
  exit 2
fi
FOLDER="$1"
MAIN="${2%.sc}"
WORKSPACE="${WORKSPACE:-/config/workspace}"
SKILL_DIR="$(cd "$(dirname "$0")/.." && pwd)"
TARGET="${WORKSPACE}/${FOLDER}"

case "${FOLDER}" in
  *[!a-z0-9-]*|-*|"")
    echo "error: folder name must be lower case letters, digits and hyphens: ${FOLDER}" >&2
    exit 2 ;;
esac
case "${MAIN}" in
  *[!A-Za-z0-9_-]*|"")
    echo "error: main file name must be letters, digits, _ and -: ${MAIN}" >&2
    exit 2 ;;
esac
if ! command -v git >/dev/null 2>&1; then
  echo "error: git is not installed in this container; rebuild the image" >&2
  exit 1
fi
if [ -e "${TARGET}" ]; then
  echo "error: ${TARGET} already exists; nothing changed" >&2
  exit 1
fi

mkdir "${TARGET}"
cp "${SKILL_DIR}/template/gitignore" "${TARGET}/.gitignore"
cp "${SKILL_DIR}/template/gitattributes" "${TARGET}/.gitattributes"
sed -e "s/{{NAME}}/${FOLDER}/g" -e "s/{{MAIN}}/${MAIN}/g" \
  "${SKILL_DIR}/template/AGENTS.md" > "${TARGET}/AGENTS.md"
# Claude Code reads CLAUDE.md, the other AIs AGENTS.md: one includes the other
echo "@AGENTS.md" > "${TARGET}/CLAUDE.md"

cd "${TARGET}"
git init -q -b main
git add .gitignore .gitattributes AGENTS.md CLAUDE.md
git commit -q -m "Start project ${FOLDER}"

echo "created ${TARGET}"
echo "main design: ${TARGET}/${MAIN}.sc (create and save it in SolidCraft, then commit)"
