# solidcraft-mcp-console

[![M8ven Score](https://m8ven.ai/badge/mcp/oneandonlybaka-solidcraft-mcp-console-4jfc8z?v=f0dd37242d1836287ba65c83f6ab14a0)](https://m8ven.ai/mcp/oneandonlybaka-solidcraft-mcp-console-4jfc8z?s=readme)

SolidCraft, its MCP server and a Claude Code web console in a single container: describe a part in
plain language and watch Claude build it live in the CAD app, all from a browser.

The container wires three things together:

1. **[SolidCraft](https://github.com/tangency-labs/solidcraft) desktop**, a parametric CAD app,
   installed from the upstream `.deb` release on top of
   [`linuxserver/baseimage-selkies`](https://github.com/linuxserver/docker-baseimage-selkies) and
   streamed to the browser.
2. **SolidCraft's built-in MCP server** (`solidcraft-cli mcp`). It attaches to the running app, so
   every change the agent makes shows up in the desktop tab. With no app running it falls back to a
   headless session.
3. **A web console for Claude Code**: [code-server](https://github.com/coder/code-server) (VS Code
   in the browser) with the `Anthropic.claude-code` extension. The workspace it opens already
   registers the `solidcraft` MCP server.

All three run in the same container as the same user, so the MCP server reaches the app over
`localhost` and no cross-container networking is needed.

> This is an unofficial community project. It is not affiliated with or endorsed by Anthropic,
> Tangency Labs, LinuxServer.io or Coder.

## Requirements

- A Linux x86_64 host (SolidCraft is installed from its `linux-x86_64` package).
- Docker with the Compose plugin, or Podman with `podman-compose`.
- Internet access during the build and on first start (the Claude Code extension is downloaded
  then).
- A Claude account to log in to Claude Code.
- About 5 GB of disk space for the image.

## Quick start

```bash
git clone https://github.com/OneAndOnlyBaka/solidcraft-mcp-console.git
cd solidcraft-mcp-console
docker compose up -d --build      # or: podman-compose up -d --build
```

The first build takes a few minutes. Then open:

| URL | What |
|---|---|
| `http://localhost:3001/` | SolidCraft desktop in the browser |
| `http://localhost:8080/` | Claude Code web console (VS Code Web) |

### Connect Claude Code to SolidCraft

1. Open the web console on port 8080. It opens `/config/workspace`, which contains a `.mcp.json`
   registering the `solidcraft` MCP server.
2. Open a terminal (``Ctrl+` ``), run `claude` and log in (once; the login is kept in the volume).
3. Approve the `solidcraft` MCP server when asked. `claude mcp list` shows "Pending approval" until
   you do.
4. Ask for something, e.g. *"create a 40×20×10 mm block with a 6 mm hole through the middle"*, and
   watch it happen in the SolidCraft tab on port 3001.

## Configuration

Copy `.env.example` to `.env` to change any of these. All are optional.

| Variable | Default | Meaning |
|---|---|---|
| `BIND_ADDRESS` | `127.0.0.1` | Address the web ports are published on. `0.0.0.0` exposes them to the network and then requires `PASSWORD`; read [Security](#security) first. |
| `PASSWORD` | *(empty)* | Password for the console and the desktop (user `abc`). Required unless `BIND_ADDRESS` is loopback. |
| `ALLOW_NO_PASSWORD` | `false` | Skip the password requirement, e.g. behind an authenticating reverse proxy. |
| `DESKTOP_PORT` | `3001` | Host port of the SolidCraft desktop. |
| `CONSOLE_PORT` | `8080` | Host port of the Claude Code web console. |
| `PUID` / `PGID` | `1000` | User and group the apps run as inside the container. |
| `TZ` | `Etc/UTC` | Timezone. |
| `SOLIDCRAFT_VERSION` | `0.28.0` | SolidCraft release installed at build time (`latest` = newest; newer releases are untested here). The package is checked against the release's `SHA256SUMS.txt`. Rebuild after changing it. |

### Your data

Everything persistent lives in `solidcraft-config/` next to the compose file, bind-mounted to
`/config`: the Claude Code login, app settings, code-server data and your designs
(`solidcraft-config/workspace/`). It survives `compose down` and rebuilds, and it is excluded from
git and from the image build. Back it up like any other project folder.

With rootless Podman the files in it belong to a sub-UID of your user. Use `podman unshare` to
reach them from the host, e.g. `podman unshare ls solidcraft-config/workspace`.

The volume is mounted with `:Z`, which SELinux hosts (Fedora, RHEL) need. If your container
runtime rejects the option, remove it in `compose.yml`.

### Rendering

No GPU is passed through, so SolidCraft renders with Mesa's software Vulkan driver (lavapipe). That
works, but large assemblies are slow. To use a host GPU, pass `/dev/dri` through as described in
the [Selkies base image docs](https://github.com/linuxserver/docker-baseimage-selkies).

## Security

Whoever reaches the two web ports controls the desktop and a Claude Code session logged in to your
account, so the defaults are conservative:

- **Loopback only.** Both ports are published on `127.0.0.1` unless you set `BIND_ADDRESS`.
- **Password required on the network.** With any other `BIND_ADDRESS` the container refuses to
  start until `PASSWORD` is set in `.env`. It protects the code-server console and, as HTTP basic
  auth, the desktop (user `abc`, or `CUSTOM_USER`). If a reverse proxy in front already handles
  authentication, set `ALLOW_NO_PASSWORD=true` instead.
- **No root inside the container.** The base image gives user `abc` password-less `sudo`;
  `DISABLE_SUDO=true` turns that off and `no-new-privileges` stops `sudo`, `su` and other setuid
  programs from raising privileges, so neither the console nor Claude Code can become root.
- **Reduced capabilities.** `NET_RAW`, `MKNOD`, `AUDIT_WRITE`, `SYS_CHROOT` and `SETFCAP` are
  dropped, the default seccomp profile stays on and the process count is capped (`pids_limit`).
- **Pinned, verified downloads.** SolidCraft (pinned to `0.28.0`, checked against the release's
  `SHA256SUMS.txt`) and code-server (pinned, checked against the release asset's SHA-256) are
  installed from `.deb` files; no install script is piped into a shell. Node.js comes from the
  signed apt repository already configured in the base image.

Password and basic auth travel in plain HTTP. Off your own machine, keep the container on a
trusted network or behind a reverse proxy with TLS, and do not expose it to the internet directly.

SolidCraft's control channel listens on `127.0.0.1` inside the container only and requires a
per-launch token. The MCP server may only touch files in `/config/workspace`, plus the folders of
designs it opens or saves and SolidCraft's recovery folder; change the `--allow-path` argument in
`rootfs/custom-cont-init.d/10-solidcraft-mcp.sh` to widen that.

If the desktop misbehaves with some app, the Selkies base image suggests
`seccomp=unconfined`; a commented line for it is in `compose.yml`.

## How it works

```
solidcraft-mcp-console/
├── Dockerfile                    # Selkies base + SolidCraft .deb + Node.js + code-server .deb + Claude Code CLI
├── compose.yml                   # ports, volume, environment
├── .env.example                  # optional settings
└── rootfs/
    ├── defaults/                              # autostart SolidCraft, right-click menu
    ├── custom-cont-init.d/10-solidcraft-mcp.sh  # on every start: password check, writes .mcp.json, installs the extension
    └── custom-services.d/code-server            # runs code-server as a supervised service
```

On start, SolidCraft launches in the Selkies desktop and writes its control port and token under
`/config/.local/share/solidcraft`. Claude Code starts `solidcraft-cli mcp` from the workspace's
`.mcp.json`; the CLI reads those files and bridges to the running app.

## Troubleshooting

- **Is the app up?** `docker exec solidcraft-mcp-console cat /config/.local/share/solidcraft/control/current.port`
  prints the control port once SolidCraft is running.
- **Claude does not see the MCP server.** Run `claude mcp list` in `/config/workspace`. "Pending
  approval" means you still have to approve it in Claude Code.
- **The Claude Code extension is missing.** It is installed on first start and needs network
  access; the container log (`docker logs solidcraft-mcp-console`) says so if it failed. It is
  retried on every start.
- **Update SolidCraft or Claude Code.** Rebuild without the cache:
  `docker compose build --no-cache && docker compose up -d`.

## License

The files in this repository are released under the [MIT License](LICENSE). SolidCraft, the
LinuxServer.io base image, code-server, Claude Code and its extension are separate projects under
their own licenses and terms; building the image downloads them from their publishers.
