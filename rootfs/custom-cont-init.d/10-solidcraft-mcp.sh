#!/usr/bin/with-contenv bash
# Wires the AI assistants of the web console (Claude Code, the VS Code chat with
# Copilot or Ollama models) to SolidCraft's built-in MCP server.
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
#   Anthropic.claude-code   Claude Code itself (Copilot Chat is part of
#                           code-server, the Ollama extension of this image)
#   thingraph.cad-viewer    3D preview of STL / STEP / OBJ files
#   thingraph.gcode-viewer  toolpath preview of sliced G-code (and 3MF)
#   tomoki1207.pdf          PDF viewer (drawings, data sheets); made to run in the
#                           web console further down
CODE_SERVER_EXTENSIONS="Anthropic.claude-code thingraph.cad-viewer thingraph.gcode-viewer tomoki1207.pdf"

echo "[solidcraft-mcp-init] setting up SolidCraft MCP + web console"

# 0. Fail closed: refuse to come up without a password when the ports are
#    published beyond loopback. Without one, anyone who reaches the ports
#    controls the desktop and the AI assistants logged in there.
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

# 1. Project-level MCP config: Claude Code (CLI + extension) and the VS Code
#    chat both read .mcp.json in the workspace and find SolidCraft there.
#    `solidcraft-cli mcp` finds the running app through the port and token
#    files it writes under the same user's data dir (bridged mode, so changes
#    show up live in the desktop tab); with no app running it falls back to a
#    headless session. --allow-path lets the agent open/save designs anywhere
#    in the shared workspace.
#    "crealityprint" and "bambustudio" are this image's own MCP server
#    around the console mode of each slicer, registered for the slicers the
#    image was built with; it reads models from and writes G-code to the
#    workspace.
#    The CAD servers run behind tap.py, which passes everything through and
#    writes the calls down as the steps of the SolidCraft panel.
tapped() { printf '"command": "python3",\n      "args": ["/opt/review-mcp/tap.py", "--server", "%s", "--"' "$1"; }
SLICER_SERVERS=""
for SLICER in crealityprint bambustudio; do
  if [ -d "/opt/${SLICER}" ]; then
    SLICER_SERVERS="${SLICER_SERVERS},
    \"${SLICER}\": {
      $(tapped "${SLICER}"), \"python3\", \"/opt/slicer-mcp/server.py\", \"--slicer\", \"${SLICER}\", \"--allow-path\", \"${WORKSPACE_DIR}\"]
    }"
  fi
done
#    "fem" is the stress check (does the part hold the load), registered if
#    the image was built with INSTALL_FEM=true.
if [ -f /opt/.fem-installed ]; then
  SLICER_SERVERS="${SLICER_SERVERS},
    \"fem\": {
      $(tapped fem), \"python3\", \"/opt/fem-mcp/server.py\", \"--allow-path\", \"${WORKSPACE_DIR}\"]
    }"
fi
#    "review" is the other end of the SolidCraft panel in the web console:
#    the AI asks the user for a review there and receives it.
SLICER_SERVERS="${SLICER_SERVERS},
    \"review\": {
      \"command\": \"python3\",
      \"args\": [\"/opt/review-mcp/server.py\", \"--allow-path\", \"${WORKSPACE_DIR}\"]
    }"
cat > "${WORKSPACE_DIR}/.mcp.json" <<EOF
{
  "mcpServers": {
    "solidcraft": {
      $(tapped solidcraft), "solidcraft-cli", "mcp", "--allow-path", "${WORKSPACE_DIR}"]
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
#    Models from an Ollama server in the VS Code chat, if OLLAMA_URL names one.
#    Ollama's extension is not in the Open VSX registry and comes with the image.
OLLAMA_VSIX="$(ls /opt/ollama/*.vsix 2>/dev/null | head -n 1)"
OLLAMA_MARKER="${CODE_SERVER_EXT}/.$(basename "${OLLAMA_VSIX:-none}" .vsix)-installed"
if [ -n "${OLLAMA_URL:-}" ] && [ -n "${OLLAMA_VSIX}" ] && [ ! -f "${OLLAMA_MARKER}" ]; then
  if code-server --extensions-dir "${CODE_SERVER_EXT}" --user-data-dir "${CODE_SERVER_DATA}" \
      --install-extension "${OLLAMA_VSIX}" --force; then
    rm -f "${CODE_SERVER_EXT}"/.ollama-vscode-*-installed
    touch "${OLLAMA_MARKER}"
  else
    echo "[solidcraft-mcp-init] WARNING: could not install the Ollama extension"
  fi
fi
#    Settings of the web console. Each is only added if the user has none of
#    that name, except the address of the Ollama server, which follows
#    OLLAMA_URL. A settings file that is not plain JSON (comments) is left alone.
#     - The PDF viewer declares itself a desktop-only ("ui") extension, so the
#       web console lists it as disabled although it needs nothing but the
#       extension API; remote.extensionKind makes it run on the server side.
#     - The VS Code chat would read agents and instructions twice, from the
#       folders for Claude Code as well as from its own (see ai-sync), and the
#       workspace's rules from AGENTS.md and CLAUDE.md.
#     - With Ollama: its models only work in the chat's local mode in a web
#       console. Extra requests such as chat titles are off: a local model
#       answers one after the other, so they would hold up the actual work.
USER_SETTINGS="${CODE_SERVER_DATA}/User/settings.json"
mkdir -p "${CODE_SERVER_DATA}/User"
[ -s "${USER_SETTINGS}" ] || echo '{}' > "${USER_SETTINGS}"
if jq --indent 4 --arg ollama "${OLLAMA_URL:-}" '
      def default(key; value): if has(key) then . else .[key] = value end;
      ."remote.extensionKind" = ({"tomoki1207.pdf": ["workspace"]} + (."remote.extensionKind" // {}))
      | default("chat.agentFilesLocations"; {".github/agents": true, ".claude/agents": false})
      | default("chat.instructionsFilesLocations"; {".github/instructions": true, ".claude/rules": false})
      | default("chat.useClaudeMdFile"; false)
      | if $ollama == "" then . else
          ."ollama.endpoint" = $ollama
          | default("chat.defaultToCopilotHarness"; false)
          | default("chat.editor.preferCopilotHarness"; false)
          | default("chat.byokUtilityModelDefault"; "none")
        end' "${USER_SETTINGS}" > "${USER_SETTINGS}.new" 2>/dev/null; then
  [ "$(jq -Sc . "${USER_SETTINGS}.new")" = "$(jq -Sc . "${USER_SETTINGS}")" ] || cat "${USER_SETTINGS}.new" > "${USER_SETTINGS}"
else
  echo "[solidcraft-mcp-init] WARNING: the web console's user settings are not plain JSON and were left alone; doc/ai-assistants.md lists what to add"
fi
rm -f "${USER_SETTINGS}.new"
if [ -n "${OLLAMA_URL:-}" ]; then
  if curl -fsS -m 5 "${OLLAMA_URL%/}/api/version" >/dev/null 2>&1; then
    echo "[solidcraft-mcp-init] Ollama answers at ${OLLAMA_URL}"
  else
    echo "[solidcraft-mcp-init] WARNING: no answer from Ollama at ${OLLAMA_URL}; see doc/ai-assistants.md"
  fi
fi

#    Folder in which the panel, the review server, tap.py and the Claude Code
#    hook exchange steps and reviews (outside the workspace).
PANEL_STATE="${HOME_DIR}/.local/state/solidcraft-panel"
mkdir -p "${PANEL_STATE}"

chown -R abc:abc "${WORKSPACE_DIR}" "${CODE_SERVER_DATA}" "${PANEL_STATE}"

# 3. Rootless Podman/Docker: the host user who started the container is uid 0
#    in here, and abc's files belong to a sub-uid that user cannot write to.
#    Give them access to the workspace (and only that; the logins of the AI
#    assistants lie next to it), including files created later. abc stays the owner. With a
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

# 5. The workspace's rules for the AI: AGENTS.md, which most of them read, and
#    a CLAUDE.md that includes it for Claude Code. Created once: they are the
#    user's files from then on and never overwritten. A workspace that has a
#    CLAUDE.md only gets AGENTS.md as a link to it.
s6-setuidgid abc sh -c '
  cd "$1" || exit 1
  if [ -e AGENTS.md ] && [ ! -e CLAUDE.md ]; then echo "@AGENTS.md" > CLAUDE.md
  elif [ -e CLAUDE.md ] && [ ! -e AGENTS.md ]; then ln -sfn CLAUDE.md AGENTS.md
  elif [ ! -e CLAUDE.md ]; then cp /opt/python-tools/AGENTS.md AGENTS.md && echo "@AGENTS.md" > CLAUDE.md
  fi' sh "${WORKSPACE_DIR}" ||
  echo "[solidcraft-mcp-init] WARNING: could not write AGENTS.md and CLAUDE.md"

# 6. Skills, agents and instructions, kept once in .agents for every AI.
#    ai-sync moves .claude/skills there (once) and writes the files each AI
#    reads. The skill "new-project" says how a project is set up, committed and
#    what Git ignores, "share-skills" explains the command skills-git, and the
#    agent "solidcraft" is a short set of tools for small models; like the
#    guides they are refreshed on every start. Everything else in there is the
#    user's and is not touched.
AGENTS_DIR="${WORKSPACE_DIR}/.agents"
ai_sync() { HOME="${HOME_DIR}" s6-setuidgid abc ai-sync || echo "[solidcraft-mcp-init] WARNING: ai-sync failed, see above"; }
# as root the parent folder would be created root-owned
chown abc:abc "${HOME_DIR}/.local" "${HOME_DIR}/.local/state"
s6-setuidgid abc mkdir -p "${AGENTS_DIR}"
ai_sync
s6-setuidgid abc sh -c 'rm -rf "$2" && cp -r "$1" "$2"' \
  sh /opt/project-skill "${AGENTS_DIR}/skills/new-project" ||
  echo "[solidcraft-mcp-init] WARNING: could not write the skill new-project"
s6-setuidgid abc sh -c 'rm -rf "$2" && mkdir -p "$2" && cp "$1" "$2/"' \
  sh /opt/skills-git/SKILL.md "${AGENTS_DIR}/skills/share-skills" ||
  echo "[solidcraft-mcp-init] WARNING: could not write the skill share-skills"
s6-setuidgid abc cp --remove-destination /opt/ai-sync/agents/solidcraft.md "${AGENTS_DIR}/agents/solidcraft.md" ||
  echo "[solidcraft-mcp-init] WARNING: could not write the agent solidcraft"
ai_sync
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

#    Skills, agents and instructions shared through a Git repository
#    (SKILLS_REPO): connect on the first start, fetch on the later ones. Never uploads, and a repository that
#    cannot be reached does not keep the container from starting.
if [ -n "${SKILLS_REPO:-}" ]; then
  skills-git connect "${SKILLS_REPO}" ||
    echo "[solidcraft-mcp-init] WARNING: the shared skills, agents and instructions were not updated, see above"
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
