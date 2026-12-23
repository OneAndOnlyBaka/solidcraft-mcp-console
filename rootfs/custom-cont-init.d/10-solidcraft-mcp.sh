#!/usr/bin/with-contenv bash
# Wires the Claude Code project MCP config and the Claude Code code-server
# extension to SolidCraft's built-in MCP server.
# Runs on every container start (linuxserver custom-cont-init.d hook), after
# PUID/PGID remap but before SolidCraft/code-server are launched. Everything it
# touches lives under /config, which is the persisted volume, so it is safe
# to re-run idempotently on every boot.
set -e

HOME_DIR="/config"
WORKSPACE_DIR="${HOME_DIR}/workspace"
CODE_SERVER_DATA="${HOME_DIR}/.local/share/code-server"
CODE_SERVER_EXT="${CODE_SERVER_DATA}/extensions"
# Extensions for the web console, from the Open VSX registry:
#   Anthropic.claude-code   Claude Code itself
#   thingraph.cad-viewer    3D preview of STL / STEP / OBJ files
#   thingraph.gcode-viewer  toolpath preview of sliced G-code (and 3MF)
#   tomoki1207.pdf          PDF viewer (drawings, data sheets); made to run in the
#                           web console further down
CODE_SERVER_EXTENSIONS="Anthropic.claude-code thingraph.cad-viewer thingraph.gcode-viewer tomoki1207.pdf"

echo "[solidcraft-mcp-init] setting up SolidCraft MCP + Claude Code web console"

# 0. Fail closed: refuse to come up without a password when the ports are
#    published beyond loopback. Without one, anyone who reaches the ports
#    controls the desktop and a logged-in Claude Code session.
case "${BIND_ADDRESS:-127.0.0.1}" in
  127.*|localhost|::1|"[::1]") ;;
  *)
    if [ -z "${PASSWORD:-}" ] && [ "${ALLOW_NO_PASSWORD:-false}" != "true" ]; then
      echo "[solidcraft-mcp-init] ERROR: BIND_ADDRESS=${BIND_ADDRESS} publishes the web console beyond"
      echo "[solidcraft-mcp-init] this machine, but no PASSWORD is set. Set PASSWORD in .env, or"
      echo "[solidcraft-mcp-init] ALLOW_NO_PASSWORD=true if something in front already authenticates."
      echo "[solidcraft-mcp-init] Stopping the container."
      /run/s6/basedir/bin/halt
      exit 1
    fi
    ;;
esac

mkdir -p "${WORKSPACE_DIR}" "${CODE_SERVER_EXT}"

# 1. Project-level MCP config so Claude Code (CLI + extension) auto-discovers
#    SolidCraft. `solidcraft-cli mcp` finds the running app through the port
#    and token files it writes under the same user's data dir (bridged mode,
#    so changes show up live in the desktop tab); with no app running it
#    falls back to a headless session. --allow-path lets the agent open/save
#    designs anywhere in the shared workspace.
#    "crealityprint" and "bambustudio" are this image's own MCP server
#    around the console mode of each slicer, registered for the slicers the
#    image was built with; it reads models from and writes G-code to the
#    workspace.
SLICER_SERVERS=""
for SLICER in crealityprint bambustudio; do
  if [ -d "/opt/${SLICER}" ]; then
    SLICER_SERVERS="${SLICER_SERVERS},
    \"${SLICER}\": {
      \"command\": \"python3\",
      \"args\": [\"/opt/slicer-mcp/server.py\", \"--slicer\", \"${SLICER}\", \"--allow-path\", \"${WORKSPACE_DIR}\"]
    }"
  fi
done
#    "fem" is the stress check (does the part hold the load), registered if
#    the image was built with INSTALL_FEM=true.
if [ -f /opt/.fem-installed ]; then
  SLICER_SERVERS="${SLICER_SERVERS},
    \"fem\": {
      \"command\": \"python3\",
      \"args\": [\"/opt/fem-mcp/server.py\", \"--allow-path\", \"${WORKSPACE_DIR}\"]
    }"
fi
#    "review" is the other end of the SolidCraft panel in the web console:
#    Claude asks the user for a review there and receives it.
SLICER_SERVERS="${SLICER_SERVERS},
    \"review\": {
      \"command\": \"python3\",
      \"args\": [\"/opt/review-mcp/server.py\", \"--allow-path\", \"${WORKSPACE_DIR}\"]
    }"
cat > "${WORKSPACE_DIR}/.mcp.json" <<EOF
{
  "mcpServers": {
    "solidcraft": {
      "command": "solidcraft-cli",
      "args": ["mcp", "--allow-path", "${WORKSPACE_DIR}"]
    }${SLICER_SERVERS}
  }
}
EOF

# 2. Install the extensions into code-server's extension dir (each only
#    once — code-server hits the Open VSX registry over the network). The
#    marker file is named after the extension, e.g. ".claude-code-installed".
for EXT in ${CODE_SERVER_EXTENSIONS}; do
  EXT_MARKER="${CODE_SERVER_EXT}/.${EXT#*.}-installed"
  # the PDF extension's own name is just "pdf"; give its marker a clearer one
  [ "${EXT}" = "tomoki1207.pdf" ] && EXT_MARKER="${CODE_SERVER_EXT}/.pdf-viewer-installed"
  if [ ! -f "${EXT_MARKER}" ]; then
    if code-server --extensions-dir "${CODE_SERVER_EXT}" --user-data-dir "${CODE_SERVER_DATA}" \
        --install-extension "${EXT}"; then
      touch "${EXT_MARKER}"
    else
      echo "[solidcraft-mcp-init] WARNING: could not install the ${EXT} extension (offline?); will retry next boot"
    fi
  fi
done

#    The SolidCraft panel comes with the image (/opt/solidcraft-panel), not
#    from the registry: installed again whenever its version changes.
PANEL_VSIX="/opt/solidcraft-panel/solidcraft-panel.vsix"
PANEL_VERSION="$(jq -r '.version' /opt/solidcraft-panel/extension/package.json 2>/dev/null)"
PANEL_MARKER="${CODE_SERVER_EXT}/.solidcraft-panel-${PANEL_VERSION}-installed"
if [ -f "${PANEL_VSIX}" ] && [ ! -f "${PANEL_MARKER}" ]; then
  if code-server --extensions-dir "${CODE_SERVER_EXT}" --user-data-dir "${CODE_SERVER_DATA}" \
      --install-extension "${PANEL_VSIX}" --force; then
    rm -f "${CODE_SERVER_EXT}"/.solidcraft-panel-*-installed
    touch "${PANEL_MARKER}"
  else
    echo "[solidcraft-mcp-init] WARNING: could not install the SolidCraft panel extension"
  fi
fi
#    The PDF viewer declares itself a desktop-only ("ui") extension, so the
#    web console lists it as disabled although it needs nothing but the
#    extension API. remote.extensionKind in the user settings makes it run
#    on the server side. Only that one key is added; a settings file that
#    is not plain JSON (comments) is left alone.
USER_SETTINGS="${CODE_SERVER_DATA}/User/settings.json"
mkdir -p "${CODE_SERVER_DATA}/User"
[ -s "${USER_SETTINGS}" ] || echo '{}' > "${USER_SETTINGS}"
if jq -e '."remote.extensionKind"."tomoki1207.pdf"' "${USER_SETTINGS}" >/dev/null 2>&1; then
  :
elif jq --indent 4 '."remote.extensionKind" = ((."remote.extensionKind" // {}) + {"tomoki1207.pdf": ["workspace"]})' \
    "${USER_SETTINGS}" > "${USER_SETTINGS}.new" 2>/dev/null; then
  cat "${USER_SETTINGS}.new" > "${USER_SETTINGS}"
else
  echo "[solidcraft-mcp-init] WARNING: could not enable the PDF viewer: add \"remote.extensionKind\": {\"tomoki1207.pdf\": [\"workspace\"]} to the web console's user settings"
fi
rm -f "${USER_SETTINGS}.new"

#    Folder in which the panel, the review server and the Claude Code hook
#    exchange steps and reviews (outside the workspace).
PANEL_STATE="${HOME_DIR}/.local/state/solidcraft-panel"
mkdir -p "${PANEL_STATE}"

chown -R abc:abc "${WORKSPACE_DIR}" "${CODE_SERVER_DATA}" "${PANEL_STATE}"

# 3. Rootless Podman/Docker: the host user who started the container is uid 0
#    in here, and abc's files belong to a sub-uid that user cannot write to.
#    Give them access to the workspace (and only that; the Claude login lies
#    next to it), including files created later. abc stays the owner. With a
#    rootful engine uid 0 is the host's root, so there is nothing to do.
#    Done as abc, who owns the files: no root rights on paths abc controls.
HOST_UID="$(awk '$1 == 0 { print $2; exit }' /proc/self/uid_map)"
if [ "${HOST_UID:-0}" != "0" ]; then
  ABC_UID="$(id -u abc)"
  if s6-setuidgid abc setfacl -R -P \
      -m "u:0:rwX,u:${ABC_UID}:rwX,d:u:0:rwX,d:u:${ABC_UID}:rwX" "${WORKSPACE_DIR}"; then
    echo "[solidcraft-mcp-init] the host user can write to the workspace"
  else
    echo "[solidcraft-mcp-init] WARNING: could not give the host user access to all of the workspace"
  fi
fi

# 4. Put the guides of this image's own MCP servers where the user sees them
#    (refreshed on every start, only for the servers that are installed).
#    Written as abc, since the workspace belongs to that user.
put_guide() {
  s6-setuidgid abc sh -c 'mkdir -p "$2" && cp --remove-destination "$1" "$2/$3"' \
    sh "$1" "${WORKSPACE_DIR}/mcp-guides" "$2" ||
    echo "[solidcraft-mcp-init] WARNING: could not write mcp-guides/$2"
}
if [ -n "$(ls -d /opt/crealityprint /opt/bambustudio 2>/dev/null)" ]; then
  put_guide /opt/slicer-mcp/GUIDE.md slicer.md
fi
if [ -f /opt/.fem-installed ]; then
  put_guide /opt/fem-mcp/GUIDE.md fem.md
fi
#    The tools for own calculations are always in the image.
put_guide /opt/python-tools/GUIDE.md python-tools.md
#    So is the review server with the SolidCraft panel.
put_guide /opt/review-mcp/GUIDE.md review.md

# 5. A CLAUDE.md for the workspace that points Claude Code to the guides.
#    Created once: it is the user's file from then on and never overwritten.
if [ ! -e "${WORKSPACE_DIR}/CLAUDE.md" ]; then
  s6-setuidgid abc cp /opt/python-tools/CLAUDE.md "${WORKSPACE_DIR}/CLAUDE.md" ||
    echo "[solidcraft-mcp-init] WARNING: could not write CLAUDE.md"
fi

# 6. Version history for the projects. The skill "new-project" tells Claude
#    Code how a project is set up, committed and what Git ignores; like the
#    guides it is refreshed on every start. Other skills in that folder are
#    the user's and are not touched.
SKILL_DIR="${WORKSPACE_DIR}/.claude/skills/new-project"
s6-setuidgid abc sh -c 'mkdir -p "$2" && rm -rf "$2" && cp -r "$1" "$2"' \
  sh /opt/project-skill "${SKILL_DIR}" ||
  echo "[solidcraft-mcp-init] WARNING: could not write the skill new-project"
#    The skill "share-skills" explains the command skills-git the same way.
s6-setuidgid abc sh -c 'rm -rf "$2" && mkdir -p "$2" && cp "$1" "$2/"' \
  sh /opt/skills-git/SKILL.md "${WORKSPACE_DIR}/.claude/skills/share-skills" ||
  echo "[solidcraft-mcp-init] WARNING: could not write the skill share-skills"
#    Git settings of the user abc (in /config, so they persist). Name and
#    e-mail are only set if there are none yet: a commit needs them.
#    diff.sc.textconv makes "git diff" show a SolidCraft design (a ZIP
#    archive) as text for files marked "diff=sc": the CLI prints the design
#    and leaves out the caches that every save writes afresh.
git_abc() { HOME="${HOME_DIR}" s6-setuidgid abc git config --global "$@"; }
if command -v git >/dev/null 2>&1; then
  git_abc --get user.name >/dev/null || git_abc user.name "${GIT_USER_NAME:-SolidCraft Workspace}"
  git_abc --get user.email >/dev/null || git_abc user.email "${GIT_USER_EMAIL:-workspace@localhost}"
  git_abc init.defaultBranch main
  git_abc diff.sc.textconv "solidcraft-cli textconv"
fi

#    Skills shared through a Git repository (SKILLS_REPO): connect on the first
#    start, fetch on the later ones. Never uploads, and a repository that
#    cannot be reached does not keep the container from starting.
if [ -n "${SKILLS_REPO:-}" ]; then
  skills-git connect "${SKILLS_REPO}" ||
    echo "[solidcraft-mcp-init] WARNING: the shared skills were not updated, see above"
fi

# 7. The desktop's autostart file is copied into the volume once, on the first
#    start. One written by an image built from a checkout with CRLF line
#    endings keeps SolidCraft from starting ("solidcraft\r: not found") even
#    after a rebuild, so carriage returns are taken out of it here. Rewritten
#    in place: owner and mode stay as they are.
for AUTOSTART in "${HOME_DIR}/.config/labwc/autostart" "${HOME_DIR}/.config/openbox/autostart"; do
  if [ -f "${AUTOSTART}" ] && grep -q $'\r' "${AUTOSTART}"; then
    FIXED="$(tr -d '\r' < "${AUTOSTART}")"
    printf '%s\n' "${FIXED}" > "${AUTOSTART}"
    echo "[solidcraft-mcp-init] removed Windows line endings from ${AUTOSTART}"
  fi
done

# 8. Say in the log whether a GPU passed through with GPU_DEVICE is usable by
#    the user the apps run as. Without access they silently render in software.
for NODE in /dev/dri/renderD*; do
  [ -e "${NODE}" ] || continue
  if s6-setuidgid abc sh -c '[ -r "$1" ] && [ -w "$1" ]' sh "${NODE}"; then
    echo "[solidcraft-mcp-init] GPU ${NODE} is accessible"
  else
    echo "[solidcraft-mcp-init] WARNING: no access to the GPU ${NODE}, rendering stays in software; see README, Troubleshooting"
  fi
done

# mkdir -p above runs as root and creates the parents root-owned; SolidCraft
# (running as abc) must be able to create ~/.local/share/solidcraft there for
# its control port/token files, or the MCP server cannot find the app.
chown abc:abc "${HOME_DIR}/.local" "${HOME_DIR}/.local/share" "${HOME_DIR}/.local/state"

echo "[solidcraft-mcp-init] done"
