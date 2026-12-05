# SolidCraft (on the linuxserver.io Selkies base) + its built-in MCP server
# + a web console (code-server / VS Code Web) with the Claude Code extension
# pre-installed and wired up to the running SolidCraft app.
#
# Base:      https://github.com/linuxserver/docker-baseimage-selkies
# SolidCraft: https://github.com/tangency-labs/solidcraft
FROM ghcr.io/linuxserver/baseimage-selkies:debiantrixie

# Pinned for reproducible builds; "latest" still works but may pull in a
# release with breaking changes (0.55 changed how the MCP finds the app).
ARG SOLIDCRAFT_VERSION=0.28.0
ARG CLAUDE_CODE_VERSION=latest
# code-server is pinned and checked against the SHA-256 digest GitHub records
# for the release asset. To update: take version + digest from
#   gh api repos/coder/code-server/releases/latest \
#     --jq '.tag_name, (.assets[] | select(.name|test("amd64.deb$")) | .digest)'
ARG CODE_SERVER_VERSION=4.146.0
ARG CODE_SERVER_SHA256=e4825ae7afb441dfa63a4f579c121569de7c7958d2f35c3d18d803c8a3c7018f

ENV TITLE=SolidCraft \
    NO_GAMEPAD=true \
    PIXELFLUX_WAYLAND=true

# ---------------------------------------------------------------------------
# SolidCraft desktop app + solidcraft-cli (headless runner and MCP server),
# from the upstream .deb release. apt pulls in its runtime deps; the mesa
# Vulkan drivers give it lavapipe (software Vulkan) since the container has
# no GPU by default.
# ---------------------------------------------------------------------------
RUN \
  echo "**** install solidcraft ****" && \
  if [ "${SOLIDCRAFT_VERSION}" = "latest" ]; then \
    SOLIDCRAFT_VERSION=$(curl -fsSL https://api.github.com/repos/tangency-labs/solidcraft/releases/latest \
      | jq -r '.tag_name' | sed 's/^v//'); \
  fi && \
  DEB="solidcraft-${SOLIDCRAFT_VERSION}-linux-x86_64.deb" && \
  BASE_URL="https://github.com/tangency-labs/solidcraft/releases/download/v${SOLIDCRAFT_VERSION}" && \
  cd /tmp && \
  curl -fsSLO "${BASE_URL}/${DEB}" && \
  curl -fsSLO "${BASE_URL}/SHA256SUMS.txt" && \
  grep " ${DEB}\$" SHA256SUMS.txt | sha256sum -c - && \
  apt-get update && \
  apt-get install -y --no-install-recommends \
    "/tmp/${DEB}" \
    mesa-vulkan-drivers \
    libegl-mesa0 && \
  echo "**** add icon ****" && \
  cp /usr/share/icons/hicolor/256x256/apps/io.tangencylabs.solidcraft.png \
    /usr/share/selkies/www/icon.png && \
  echo "**** cleanup ****" && \
  apt-get autoclean && \
  rm -rf /var/lib/apt/lists/* /var/tmp/* /tmp/*

# ---------------------------------------------------------------------------
# nodejs: the Claude Code CLI needs it. The base image already ships the
# signed NodeSource apt repository (node 22), so no setup script is piped
# into a shell here.
# ---------------------------------------------------------------------------
RUN \
  echo "**** install nodejs (for claude code cli) ****" && \
  apt-get update && \
  apt-get install -y --no-install-recommends nodejs && \
  echo "**** cleanup ****" && \
  apt-get autoclean && \
  rm -rf /var/lib/apt/lists/* /var/tmp/* /tmp/*

# ---------------------------------------------------------------------------
# code-server: VS Code in the browser, used as the web console for Claude
# Code (there is no official standalone "Claude web console" image).
# Installed from the pinned release .deb after a checksum check, instead of
# piping the install script into a shell.
# ---------------------------------------------------------------------------
RUN \
  echo "**** install code-server ****" && \
  DEB="code-server_${CODE_SERVER_VERSION}_amd64.deb" && \
  cd /tmp && \
  curl -fsSLO "https://github.com/coder/code-server/releases/download/v${CODE_SERVER_VERSION}/${DEB}" && \
  echo "${CODE_SERVER_SHA256}  ${DEB}" | sha256sum -c - && \
  apt-get update && \
  apt-get install -y --no-install-recommends "/tmp/${DEB}" && \
  echo "**** cleanup ****" && \
  apt-get autoclean && \
  rm -rf /var/lib/apt/lists/* /var/tmp/* /tmp/*

# ---------------------------------------------------------------------------
# Claude Code CLI, which the "Anthropic.claude-code" VS Code/code-server
# extension drives. The extension itself is installed at container start
# (custom-cont-init.d), once /config is mounted, so it survives on the
# persisted volume instead of being wiped by the /config VOLUME mount.
# ---------------------------------------------------------------------------
RUN npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}

# ---------------------------------------------------------------------------
# Desktop defaults (autostart SolidCraft, right-click menu) and the s6-overlay
# hooks provided by the linuxserver base image.
# ---------------------------------------------------------------------------
COPY rootfs/defaults/ /defaults/
COPY rootfs/custom-cont-init.d/ /custom-cont-init.d/
COPY rootfs/custom-services.d/ /custom-services.d/
RUN chmod +x /custom-cont-init.d/*.sh /custom-services.d/*

ENV CODE_SERVER_PORT=8080

EXPOSE 3000 8080

VOLUME /config
