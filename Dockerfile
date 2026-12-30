# SolidCraft (on the linuxserver.io Selkies base) + its built-in MCP server
# + optionally the Creality Print and Bambu Studio slicers, each with a small
#   MCP server around its console mode
# + a web console (code-server / VS Code Web) with AI assistants wired up to the
# running SolidCraft app: Claude Code, GitHub Copilot and models from Ollama.
#
# Base:      https://github.com/linuxserver/docker-baseimage-selkies
# SolidCraft: https://github.com/tangency-labs/solidcraft
FROM ghcr.io/linuxserver/baseimage-selkies:debiantrixie

# Pinned for reproducible builds; "latest" still works but may pull in a
# release with breaking changes (0.55 changed how the MCP finds the app, 0.62 made the control channel opt-in).
ARG SOLIDCRAFT_VERSION=0.62.0
ARG CLAUDE_CODE_VERSION=latest
# code-server is pinned and checked against the SHA-256 digest GitHub records
# for the release asset. To update: take version + digest from
#   gh api repos/coder/code-server/releases/latest \
#     --jq '.tag_name, (.assets[] | select(.name|test("amd64.deb$")) | .digest)'
ARG CODE_SERVER_VERSION=4.146.0
ARG CODE_SERVER_SHA256=e4825ae7afb441dfa63a4f579c121569de7c7958d2f35c3d18d803c8a3c7018f
# The slicers are optional and off by default: set either to "true" to build
# it into the image (each adds about 0.5 GB). Both are pinned to one AppImage of a
# release and checked against the SHA-256 digest GitHub records for it. To
# update: take tag, file name and digest from
#   gh api repos/CrealityOfficial/CrealityPrint/releases/latest \
#     --jq '.tag_name, (.assets[] | select(.name|test("AppImage$")) | .name, .digest)'
# (bambulab/BambuStudio for the other; use its ubuntu24.04 AppImage).
ARG INSTALL_CREALITY_PRINT=false
ARG CREALITY_PRINT_TAG=v7.3.3
ARG CREALITY_PRINT_APPIMAGE=CrealityPrint-V7.3.3.6465-x86_64-Release.AppImage
ARG CREALITY_PRINT_SHA256=24797d80a9d68642c9edcdddafea7a3bad60293757630cd7970cbec8e232df35
ARG INSTALL_BAMBU_STUDIO=false
ARG BAMBU_STUDIO_TAG=v02.09.02.65
ARG BAMBU_STUDIO_APPIMAGE=BambuStudio_ubuntu24.04-v02.09.02.65-20261208142859.AppImage
ARG BAMBU_STUDIO_SHA256=7a94fed5e851157dd6ec18877a7657dd6d6407284c592736d3144555ed5bc04c
# Stress check (FEM) of a part, with its own MCP server: optional, off by
# default. "true" adds Gmsh, NumPy and SciPy from Debian (about 0.3 GB).
ARG INSTALL_FEM=false
# Ollama's extension for the VS Code chat, used when OLLAMA_URL is set. It is
# not in the Open VSX registry, so it comes from its GitHub release, checked
# against the SHA-256 digest GitHub records for it:
#   gh api repos/ollama/ollama-vscode/releases/latest \
#     --jq '.tag_name, (.assets[] | .name, .digest)'
ARG OLLAMA_VSCODE_VERSION=0.0.14
ARG OLLAMA_VSCODE_SHA256=a811fd4b6d68b6aa6dbbf12dd0af6c75f3530789b461001add17cdb7ed1e5262

# Since 0.62 the app only opens its control channel when asked to. Without
# it `solidcraft-cli mcp` silently runs headless and the window stays empty.
ENV TITLE=SolidCraft \
    NO_GAMEPAD=true \
    PIXELFLUX_WAYLAND=true \
    SOLIDCRAFT_CONTROL_PORT=27878

# ---------------------------------------------------------------------------
# SolidCraft desktop app + solidcraft-cli (headless runner and MCP server),
# from the upstream .deb release. apt pulls in its runtime deps; the mesa
# Vulkan drivers give it lavapipe (software Vulkan), since the container has
# no GPU by default, and the AMD/Intel drivers for one passed through with
# GPU_DEVICE.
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
# code-server: VS Code in the browser, used as the web console for the AI
# assistants. It brings GitHub Copilot Chat along.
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
# Ollama's extension (0.4 MB), installed at container start if OLLAMA_URL is set.
# ---------------------------------------------------------------------------
RUN \
  VSIX="ollama-vscode-${OLLAMA_VSCODE_VERSION}.vsix" && \
  mkdir -p /opt/ollama && cd /opt/ollama && \
  curl -fsSLO "https://github.com/ollama/ollama-vscode/releases/download/v${OLLAMA_VSCODE_VERSION}/${VSIX}" && \
  echo "${OLLAMA_VSCODE_SHA256}  ${VSIX}" | sha256sum -c -

# ---------------------------------------------------------------------------
# Slicers (optional): Creality Print and Bambu Studio, from the upstream
# AppImages. Each is unpacked to /opt/<name> (no FUSE in a container) and
# used through its console mode by the MCP server in /opt/slicer-mcp, to
# check that a part exported from SolidCraft prints. libwebkit2gtk and
# libswscale are the runtime libraries the AppImages do not bundle; python3
# runs the MCP server. The launchers select GTK's X11 backend: on the
# Wayland desktop the windows never appear otherwise (they run through
# Xwayland, like SolidCraft).
# ---------------------------------------------------------------------------
RUN \
  install_slicer() { \
    name="$1"; url="$2"; sha="$3"; \
    echo "**** install ${name} ****" && \
    cd /tmp && \
    curl -fsSLo slicer.AppImage "${url}" && \
    echo "${sha}  slicer.AppImage" | sha256sum -c - && \
    chmod +x slicer.AppImage && \
    ./slicer.AppImage --appimage-extract >/dev/null && \
    mv squashfs-root "/opt/${name}" && \
    rm slicer.AppImage && \
    chown -R root:root "/opt/${name}" && \
    chmod -R a+rX,go-w "/opt/${name}" && \
    printf '#!/bin/sh\nexport GDK_BACKEND="${GDK_BACKEND:-x11}"\nexec /opt/%s/AppRun "$@"\n' "${name}" \
      > "/usr/local/bin/${name}" && \
    chmod +x "/usr/local/bin/${name}"; \
  } && \
  if [ "${INSTALL_CREALITY_PRINT}" = "true" ]; then \
    install_slicer crealityprint \
      "https://github.com/CrealityOfficial/CrealityPrint/releases/download/${CREALITY_PRINT_TAG}/${CREALITY_PRINT_APPIMAGE}" \
      "${CREALITY_PRINT_SHA256}"; \
  fi && \
  if [ "${INSTALL_BAMBU_STUDIO}" = "true" ]; then \
    install_slicer bambustudio \
      "https://github.com/bambulab/BambuStudio/releases/download/${BAMBU_STUDIO_TAG}/${BAMBU_STUDIO_APPIMAGE}" \
      "${BAMBU_STUDIO_SHA256}"; \
  fi && \
  if [ -d /opt/crealityprint ] || [ -d /opt/bambustudio ]; then \
    apt-get update && \
    apt-get install -y --no-install-recommends \
      libwebkit2gtk-4.1-0 \
      libswscale8 \
      python3; \
  fi && \
  echo "**** cleanup ****" && \
  apt-get autoclean && \
  rm -rf /var/lib/apt/lists/* /var/tmp/* /tmp/*

# ---------------------------------------------------------------------------
# Stress check (optional): the MCP server in /opt/fem-mcp meshes a STEP file
# with Gmsh and solves the linear statics with NumPy/SciPy. All three come
# from Debian's signed repository; CalculiX is not packaged for this release.
# ---------------------------------------------------------------------------
RUN \
  if [ "${INSTALL_FEM}" = "true" ]; then \
    echo "**** install fem (gmsh, numpy, scipy) ****" && \
    apt-get update && \
    apt-get install -y --no-install-recommends \
      python3 \
      python3-gmsh \
      python3-numpy \
      python3-scipy && \
    touch /opt/.fem-installed && \
    apt-get autoclean && \
    rm -rf /var/lib/apt/lists/* /var/tmp/* /tmp/*; \
  fi

# ---------------------------------------------------------------------------
# Tools for the AI assistants in the web console. The user abc cannot install
# anything later (no root, no pip), so they come with the image, all from
# Debian's signed repository. /opt/python-tools/GUIDE.md lists them for the
# agent; keep the two in step.
#   acl                    setfacl, lets the init script give the host user
#                          write access to the workspace under rootless Podman
#   unzip zip              look into and repack 3MF files (ZIP archives)
#   git                    version history of the projects in the workspace
#                          (see /opt/project-skill)
#   admesh                 check and repair STL files before slicing
#   python3-trimesh        sizes, volume, sections, watertightness of meshes
#   python3-rtree          ray and point-inside tests in trimesh
#   python3-shapely, python3-mapbox-earcut, python3-networkx
#                          sections as 2D areas and extrusion in trimesh
#   python3-matplotlib     charts of results
#   python3-pint           calculating with units
#   python3-uncertainties  carrying tolerances through a calculation
#   python3-meshio         reading and converting mesh formats (VTK, ...)
#   python3-lmfit          fitting curves to measured values
# NumPy, SciPy and SymPy come along as dependencies. Together about 0.4 GB
# (less with INSTALL_FEM, which shares NumPy and SciPy).
# ---------------------------------------------------------------------------
RUN \
  apt-get update && \
  apt-get install -y --no-install-recommends \
    acl \
    git \
    unzip \
    zip \
    admesh \
    python3-trimesh \
    python3-rtree \
    python3-shapely \
    python3-mapbox-earcut \
    python3-networkx \
    python3-matplotlib \
    python3-pint \
    python3-uncertainties \
    python3-meshio \
    python3-lmfit && \
  apt-get autoclean && \
  rm -rf /var/lib/apt/lists/* /var/tmp/* /tmp/*

# ---------------------------------------------------------------------------
# Desktop defaults (autostart SolidCraft, right-click menu), the slicer and
# stress-check MCP servers, the project skill, the sharing
# of skills, agents and instructions and the s6-overlay hooks provided by the linuxserver base image.
# Menu entries of slicers that were left out are removed.
# /usr/local/bin/solidcraft-cli stands in front of the real one (/usr/bin), so
# that designs saved from the terminal show up in the SolidCraft panel, too.
# Carriage returns are stripped from the copied files: a checkout with CRLF
# line endings (Git for Windows without this repository's .gitattributes, a
# ZIP download edited on Windows) would otherwise build fine and then fail at
# start, with the password check in the init script not running at all.
# ---------------------------------------------------------------------------
COPY rootfs/opt/ /opt/
COPY rootfs/defaults/ /defaults/
COPY rootfs/custom-cont-init.d/ /custom-cont-init.d/
COPY rootfs/custom-services.d/ /custom-services.d/
RUN sed -i 's/\r$//' \
    /custom-cont-init.d/*.sh /custom-services.d/* \
    /defaults/autostart /defaults/autostart_wayland /defaults/menu.xml /defaults/menu_wayland.xml \
    /opt/slicer-mcp/* /opt/fem-mcp/* /opt/python-tools/* \
    /opt/project-skill/SKILL.md /opt/project-skill/template/* /opt/project-skill/scripts/* \
    /opt/skills-git/* /opt/ai-sync/ai-sync /opt/ai-sync/agents/* \
    /opt/review-mcp/* /opt/solidcraft-panel/*.py /opt/solidcraft-panel/extension/*.* \
    /opt/solidcraft-panel/extension/media/*.js /opt/solidcraft-panel/extension/media/*.css \
    /opt/solidcraft-panel/extension/media/*.svg && \
  chmod +x /custom-cont-init.d/*.sh /custom-services.d/* /opt/skills-git/skills-git /opt/ai-sync/ai-sync && \
  ln -s /opt/skills-git/skills-git /usr/local/bin/skills-git && \
  ln -s /opt/ai-sync/ai-sync /usr/local/bin/ai-sync && \
  [ -x /usr/bin/solidcraft-cli ] && chmod +x /opt/review-mcp/cli.py && \
  ln -s /opt/review-mcp/cli.py /usr/local/bin/solidcraft-cli && \
  [ "$(command -v solidcraft-cli)" = /usr/local/bin/solidcraft-cli ] && \
  for name in crealityprint bambustudio; do \
    [ -d "/opt/${name}" ] || sed -i "\\#/usr/local/bin/${name}<#d" /defaults/menu.xml /defaults/menu_wayland.xml; \
  done

# ---------------------------------------------------------------------------
# The SolidCraft panel: one suite under the web console's address.
#  - /opt/solidcraft-panel/extension is packed into a .vsix that the init
#    script installs into code-server (desktop as a tab, steps, review).
#  - The Claude Code hook that announces waiting feedback goes into the
#    system-wide managed settings, so no settings file of the user is touched.
#  - The desktop's web server listens on loopback only and without its own
#    basic auth: it is reached through code-server's proxy (/proxy/3000/),
#    behind the console's login. With the loopback binding a published
#    desktop port cannot reach it either. Newer base images let Selkies
#    serve the desktop itself, so its start script gets fixed flags; older
#    ones have nginx in front, whose template the base image's init copies
#    on every start. The build fails if neither is found or a check fails.
# ---------------------------------------------------------------------------
RUN \
  python3 /opt/solidcraft-panel/build_vsix.py /opt/solidcraft-panel/extension \
    /opt/solidcraft-panel/solidcraft-panel.vsix && \
  mkdir -p /etc/claude-code && \
  cp /opt/review-mcp/managed-settings.json /etc/claude-code/managed-settings.json && \
  SELKIES_RUN=/etc/s6-overlay/s6-rc.d/svc-selkies/run && \
  if [ -f /defaults/default.conf ]; then \
    sed -i \
      -e '/auth_basic/d' \
      -e '/listen \[::\]:/d' \
      -e 's/listen 3000 /listen 127.0.0.1:3000 /' \
      -e 's/listen 3001 /listen 127.0.0.1:3001 /' \
      /defaults/default.conf && \
    grep -q 'listen 127.0.0.1:3000 ' /defaults/default.conf && \
    grep -q 'listen 127.0.0.1:3001 ' /defaults/default.conf && \
    ! grep -q -E 'auth_basic|listen \[' /defaults/default.conf; \
  elif grep -q 'selkies session' "${SELKIES_RUN}"; then \
    sed -i \
      -e 's/^\( *\)LISTEN=.*/\1LISTEN="--addr=127.0.0.1"/' \
      -e 's/^\( *\)AUTH=.*/\1AUTH="--enable-basic-auth=false"/' \
      "${SELKIES_RUN}" && \
    grep -q 'LISTEN="--addr=127.0.0.1"' "${SELKIES_RUN}" && \
    grep -q 'AUTH="--enable-basic-auth=false"' "${SELKIES_RUN}" && \
    grep -q '^ *\${LISTEN} *\\$' "${SELKIES_RUN}" && \
    grep -q '^ *\${AUTH} *\\$' "${SELKIES_RUN}" && \
    ! grep -q -E -e '--public|0\.0\.0\.0|basic-auth=true' "${SELKIES_RUN}"; \
  else \
    echo "the base image's desktop web server was not found" >&2; exit 1; \
  fi

ENV CODE_SERVER_PORT=8080

EXPOSE 8080

VOLUME /config
