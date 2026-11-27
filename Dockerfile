# SolidCraft (on the linuxserver.io Selkies base) + its built-in MCP server
# + a web console (code-server / VS Code Web) with the Claude Code extension
# pre-installed and wired up to the running SolidCraft app.
#
# Base:      https://github.com/linuxserver/docker-baseimage-selkies
# SolidCraft: https://github.com/tangency-labs/solidcraft
FROM ghcr.io/linuxserver/baseimage-selkies:debiantrixie

ARG SOLIDCRAFT_VERSION=latest
ARG CLAUDE_CODE_VERSION=latest
ARG NODE_MAJOR=22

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
# nodejs: Claude Code CLI + code-server both need it.
# ---------------------------------------------------------------------------
RUN \
  echo "**** install nodejs (for claude code cli + code-server) ****" && \
  curl -fsSL https://deb.nodesource.com/setup_${NODE_MAJOR}.x | bash - && \
  apt-get install -y --no-install-recommends nodejs && \
  echo "**** cleanup ****" && \
  apt-get autoclean && \
  rm -rf /var/lib/apt/lists/* /var/tmp/* /tmp/*

# ---------------------------------------------------------------------------
# code-server: VS Code in the browser, used as the web console for Claude
# Code (there is no official standalone "Claude web console" image).
# ---------------------------------------------------------------------------
RUN curl -fsSL https://code-server.dev/install.sh | sh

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
