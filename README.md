# porthole

A tiny dev port dashboard. Single-file Python HTTP server (stdlib only, no dependencies) that shows what's running on your machine — grouped by git project and labeled by branch.

Built for remote access over Tailscale: only shows ports bound to `0.0.0.0` (i.e. actually reachable from other devices).

## What it does

- Scans for listening TCP ports in the 3000–9999 range
- Resolves each port to a git project and branch using three fallbacks:
  1. the process's cwd (via `lsof`)
  2. its argv — the first existing absolute path (catches `bun /path/to/repo/src/cli.ts` run from elsewhere)
  3. `docker inspect` bind mounts — for Docker/OrbStack containers where the host listener is owned by the VM proxy
- Groups ports by project, labels each by branch name (worktrees show their branch correctly)
- Derives the hostname from the request's `Host` header, so links work over Tailscale without hardcoding
- Serves a dark-themed, mobile-friendly page with clickable `http://<host>:<port>` links

## Running it

```sh
python3 porthole.py
```

Or in the background:

```sh
nohup python3 porthole.py &
```

Then visit `http://localhost:9000` (or `http://<tailscale-hostname>:9000`).

### Running under launchd (macOS)

```sh
./install-launchd.sh
```

Generates and installs a LaunchAgent (auto-starts at login, restarts on
crash, logs to `~/Library/Logs/porthole.log`). The script prints the
`launchctl` commands for status, restart, and uninstall. Re-run it to
reinstall after editing the plist; use `launchctl kickstart -k ...` to
restart after editing `porthole.py` only.

## Configuration

Dev servers need to bind to `0.0.0.0` to show up (and to be reachable remotely). For example, in a wrangler project:

```toml
[dev]
ip = "0.0.0.0"
```

Or for Vite:

```js
export default { server: { host: '0.0.0.0' } }
```
