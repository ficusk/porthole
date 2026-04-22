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

For a "just always be there" install, drop a LaunchAgent plist at
`~/Library/LaunchAgents/<reverse-dns>.porthole.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>us.fic.porthole</string>
    <key>ProgramArguments</key>
    <array>
        <string>/usr/bin/python3</string>
        <string>/Users/ficus/projects/porthole/porthole.py</string>
    </array>
    <key>WorkingDirectory</key>
    <string>/Users/ficus/projects/porthole</string>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    </dict>
    <key>StandardOutPath</key>
    <string>/Users/ficus/Library/Logs/porthole.log</string>
    <key>StandardErrorPath</key>
    <string>/Users/ficus/Library/Logs/porthole.log</string>
</dict>
</plist>
```

`PATH` needs `/opt/homebrew/bin` and/or `/usr/local/bin` so the `docker` CLI
resolves under launchd's minimal environment — without it the container
fallback silently does nothing.

Then:

```sh
# install
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/us.fic.porthole.plist

# restart (after editing porthole.py)
launchctl kickstart -k gui/$(id -u)/us.fic.porthole

# status / pid / last exit
launchctl print gui/$(id -u)/us.fic.porthole

# logs
tail -f ~/Library/Logs/porthole.log

# uninstall
launchctl bootout gui/$(id -u)/us.fic.porthole
```

Editing the plist itself requires a `bootout` + `bootstrap` cycle; `kickstart`
only re-runs the program.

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
