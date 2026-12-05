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
EXT_MARKER="${CODE_SERVER_EXT}/.claude-code-installed"

echo "[solidcraft-mcp-init] setting up SolidCraft MCP + Claude Code web console"

# 0. Fail closed: refuse to come up without a password when the ports are
#    published beyond loopback. Without one, anyone who reaches the ports
#    controls the desktop and a logged-in Claude Code session.
case "${BIND_ADDRESS:-127.0.0.1}" in
  127.*|localhost|::1|"[::1]") ;;
  *)
    if [ -z "${PASSWORD:-}" ] && [ "${ALLOW_NO_PASSWORD:-false}" != "true" ]; then
      echo "[solidcraft-mcp-init] ERROR: BIND_ADDRESS=${BIND_ADDRESS} publishes the web ports beyond"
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
cat > "${WORKSPACE_DIR}/.mcp.json" <<EOF
{
  "mcpServers": {
    "solidcraft": {
      "command": "solidcraft-cli",
      "args": ["mcp", "--allow-path", "${WORKSPACE_DIR}"]
    }
  }
}
EOF

# 2. Install the Claude Code extension into code-server's extension dir
#    (only once — code-server hits the Open VSX registry over the network).
if [ ! -f "${EXT_MARKER}" ]; then
  if code-server --extensions-dir "${CODE_SERVER_EXT}" --user-data-dir "${CODE_SERVER_DATA}" \
      --install-extension Anthropic.claude-code; then
    touch "${EXT_MARKER}"
  else
    echo "[solidcraft-mcp-init] WARNING: could not install the Claude Code extension (offline?); will retry next boot"
  fi
fi

chown -R abc:abc "${WORKSPACE_DIR}" "${CODE_SERVER_DATA}"
# mkdir -p above runs as root and creates the parents root-owned; SolidCraft
# (running as abc) must be able to create ~/.local/share/solidcraft there for
# its control port/token files, or the MCP server cannot find the app.
chown abc:abc "${HOME_DIR}/.local" "${HOME_DIR}/.local/share"

echo "[solidcraft-mcp-init] done"
