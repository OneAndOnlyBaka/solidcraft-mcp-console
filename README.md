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
| `BIND_ADDRESS` | `127.0.0.1` | Address the web ports are published on. `0.0.0.0` exposes them to the network; read [Security](#security) first. |
| `DESKTOP_PORT` | `3001` | Host port of the SolidCraft desktop. |
| `CONSOLE_PORT` | `8080` | Host port of the Claude Code web console. |
| `PUID` / `PGID` | `1000` | User and group the apps run as inside the container. |
| `TZ` | `Etc/UTC` | Timezone. |
| `SOLIDCRAFT_VERSION` | `latest` | SolidCraft release installed at build time, e.g. `0.28.0`. The package is checked against the release's `SHA256SUMS.txt`. Rebuild after changing it. |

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

**Neither web port asks for a password by default**, and whoever reaches them controls the desktop
and a Claude Code session logged in to your account. That is why both ports are published on
`127.0.0.1` only.

Before setting `BIND_ADDRESS=0.0.0.0`:

- Uncomment `PASSWORD` in `compose.yml`. It puts a password on the code-server console; the Selkies
  base image documents the same variable for HTTP basic auth on the desktop (user `abc`, or
  `CUSTOM_USER`).
- Keep it on a trusted network or behind a reverse proxy with TLS. Do not expose it to the
  internet directly.

The container runs with `seccomp=unconfined`, as the Selkies base image recommends for desktop
apps. SolidCraft's control channel listens on `127.0.0.1` inside the container only and requires a
per-launch token. The MCP server may only touch files in `/config/workspace`, plus the folders of
designs it opens or saves and SolidCraft's recovery folder; change the `--allow-path` argument in
`rootfs/custom-cont-init.d/10-solidcraft-mcp.sh` to widen that.

## How it works

```
solidcraft-mcp-console/
├── Dockerfile                    # Selkies base + SolidCraft .deb + Node.js + code-server + Claude Code CLI
├── compose.yml                   # ports, volume, environment
├── .env.example                  # optional settings
└── rootfs/
    ├── defaults/                              # autostart SolidCraft, right-click menu
    ├── custom-cont-init.d/10-solidcraft-mcp.sh  # on every start: writes .mcp.json, installs the extension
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
