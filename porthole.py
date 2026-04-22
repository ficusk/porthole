#!/usr/bin/env python3
"""porthole — dev port dashboard. Single-file, stdlib only."""

import http.server
import json
import logging
import os
import re
import subprocess
import socket
import struct
import time
from collections import defaultdict
from pathlib import Path

logging.basicConfig(
    format="%(asctime)s %(message)s",
    datefmt="%H:%M:%S",
    level=logging.INFO,
)
log = logging.getLogger("porthole")

PORT = 9000

EXCLUDED_PORTS = {
    5432,   # postgres
    5433,   # postgres alt
    6379,   # redis
    6380,   # redis alt
    8125,   # statsd
    9090,   # prometheus
    9000,   # porthole itself
}

PORT_MIN = 3000
PORT_MAX = 9999


def get_listening_ports():
    """Parse /proc/net/tcp (Linux) or use lsof (macOS) to find listening TCP ports."""
    ports = {}  # port -> pid
    try:
        # macOS: use lsof
        t0 = time.monotonic()
        out = subprocess.run(
            ["lsof", "-iTCP", "-sTCP:LISTEN", "-nP", "-F", "pcn"],
            capture_output=True, text=True, timeout=5,
        )
        log.info("lsof listening ports: %.0fms", (time.monotonic() - t0) * 1000)
        pid = None
        cmd = None
        for line in out.stdout.splitlines():
            if line.startswith("p"):
                pid = int(line[1:])
            elif line.startswith("c"):
                cmd = line[1:]
            elif line.startswith("n"):
                # n*:8080 or n127.0.0.1:8080 or n[::1]:8080
                # Only include ports bound to all interfaces (remotely reachable)
                addr_port = line[1:]
                if addr_port.startswith("127.") or addr_port.startswith("[::1]"):
                    continue
                match = re.search(r":(\d+)$", addr_port)
                if match:
                    port = int(match.group(1))
                    if PORT_MIN <= port <= PORT_MAX and port not in EXCLUDED_PORTS:
                        if port not in ports:
                            ports[port] = {"pid": pid, "cmd": cmd}
    except subprocess.TimeoutExpired:
        log.warning("lsof listening ports: TIMED OUT (5s)")
    except Exception as e:
        log.warning("lsof listening ports: error %s", e)
    return ports


def get_cwd_for_pid(pid):
    """Get the current working directory of a process."""
    try:
        t0 = time.monotonic()
        out = subprocess.run(
            ["lsof", "-a", "-p", str(pid), "-Fn", "-d", "cwd"],
            capture_output=True, text=True, timeout=3,
        )
        elapsed = (time.monotonic() - t0) * 1000
        log.info("lsof cwd pid=%s: %.0fms", pid, elapsed)
        for line in out.stdout.splitlines():
            if line.startswith("n/"):
                return line[1:]
    except subprocess.TimeoutExpired:
        log.warning("lsof cwd pid=%s: TIMED OUT (3s)", pid)
    except Exception as e:
        log.warning("lsof cwd pid=%s: error %s", pid, e)
    return None


def get_cmdline_for_pid(pid):
    """Return the process's argv as a list of whitespace-split tokens."""
    try:
        t0 = time.monotonic()
        out = subprocess.run(
            ["ps", "-p", str(pid), "-ww", "-o", "command="],
            capture_output=True, text=True, timeout=3,
        )
        log.info("ps cmdline pid=%s: %.0fms", pid, (time.monotonic() - t0) * 1000)
        return out.stdout.strip().split()
    except subprocess.TimeoutExpired:
        log.warning("ps cmdline pid=%s: TIMED OUT (3s)", pid)
    except Exception as e:
        log.warning("ps cmdline pid=%s: error %s", pid, e)
    return []


def infer_project_dir_from_cmdline(pid):
    """Look for a script path in argv and return its containing directory.

    Covers the case where a dev server is launched from a non-git cwd but
    points at a source file inside a real repo (e.g. `bun ~/projects/foo/src/cli.ts`
    run from ~/scratch).
    """
    argv = get_cmdline_for_pid(pid)
    # Skip argv[0] (the interpreter binary itself).
    for token in argv[1:]:
        if not token.startswith("/"):
            continue
        if not os.path.exists(token):
            continue
        return token if os.path.isdir(token) else os.path.dirname(token)
    return None


def git_info(cwd):
    """Get project name and branch from a directory. Handles worktrees."""
    if not cwd:
        return None, None

    try:
        # Get the branch name
        t0 = time.monotonic()
        branch = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=3,
        )
        log.info("git branch %s: %.0fms", cwd, (time.monotonic() - t0) * 1000)
        branch_name = branch.stdout.strip() if branch.returncode == 0 else None

        if branch.returncode != 0:
            return None, None  # not a git repo

        # Get the project name — resolve through worktrees
        # git-common-dir gives us the .git dir of the main repo (even from a worktree)
        t0 = time.monotonic()
        common = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--git-common-dir"],
            capture_output=True, text=True, timeout=3,
        )
        log.info("git common-dir %s: %.0fms", cwd, (time.monotonic() - t0) * 1000)
        if common.returncode == 0:
            git_common = common.stdout.strip()
            # Resolve relative path against cwd
            git_common_path = Path(os.path.normpath(os.path.join(cwd, git_common)))
            # The project root is the parent of the .git dir
            if git_common_path.name == ".git":
                project_root = git_common_path.parent
            else:
                # bare repo or unusual layout — fall back to toplevel
                t0 = time.monotonic()
                toplevel = subprocess.run(
                    ["git", "-C", cwd, "rev-parse", "--show-toplevel"],
                    capture_output=True, text=True, timeout=3,
                )
                log.info("git toplevel %s: %.0fms", cwd, (time.monotonic() - t0) * 1000)
                project_root = Path(toplevel.stdout.strip()) if toplevel.returncode == 0 else Path(cwd)
            project_name = project_root.name
        else:
            return None, None

        return project_name, branch_name
    except subprocess.TimeoutExpired as e:
        log.warning("git timed out for %s: %s", cwd, e.cmd)
        return None, None
    except Exception as e:
        log.warning("git error for %s: %s", cwd, e)
        return None, None


PREFERRED_CONTAINER_WORKDIRS = ("/app", "/workspace", "/src", "/code")


def docker_port_to_host_path():
    """Map {host_port: host_source_path} for bind mounts of running containers.

    Covers dev-in-container setups (Docker, OrbStack) where the host-side listener
    is owned by the VM/proxy and has no useful cwd. The container's bind mount
    points back at the real source tree on the host.
    """
    result = {}
    try:
        t0 = time.monotonic()
        ids = subprocess.run(
            ["docker", "ps", "-q"],
            capture_output=True, text=True, timeout=5,
        )
        log.info("docker ps: %.0fms", (time.monotonic() - t0) * 1000)
        if ids.returncode != 0 or not ids.stdout.strip():
            return result
        container_ids = ids.stdout.split()

        t0 = time.monotonic()
        out = subprocess.run(
            ["docker", "inspect", *container_ids],
            capture_output=True, text=True, timeout=5,
        )
        log.info("docker inspect (%d containers): %.0fms",
                 len(container_ids), (time.monotonic() - t0) * 1000)
        if out.returncode != 0:
            return result

        for c in json.loads(out.stdout):
            binds = [m for m in (c.get("Mounts") or []) if m.get("Type") == "bind"]
            if not binds:
                continue

            source = None
            for dest in PREFERRED_CONTAINER_WORKDIRS:
                for m in binds:
                    if m.get("Destination") == dest:
                        source = m.get("Source")
                        break
                if source:
                    break
            if not source:
                for m in binds:
                    src = m.get("Source") or ""
                    if src.startswith("/Users/"):
                        source = src
                        break
            if not source:
                continue

            ports = (c.get("NetworkSettings") or {}).get("Ports") or {}
            for bindings in ports.values():
                for b in bindings or []:
                    try:
                        host_port = int(b.get("HostPort", ""))
                    except (ValueError, TypeError):
                        continue
                    result.setdefault(host_port, source)
    except FileNotFoundError:
        pass  # docker not installed
    except subprocess.TimeoutExpired:
        log.warning("docker: TIMED OUT")
    except Exception as e:
        log.warning("docker: error %s", e)
    return result


def scan():
    """Scan ports and return grouped data."""
    t_start = time.monotonic()
    ports_info = get_listening_ports()
    log.info("found %d ports in range %d-%d", len(ports_info), PORT_MIN, PORT_MAX)
    docker_map = docker_port_to_host_path()
    projects = defaultdict(list)

    for port, info in sorted(ports_info.items()):
        cwd = get_cwd_for_pid(info["pid"])
        project_name, branch = git_info(cwd)

        if not project_name:
            inferred = infer_project_dir_from_cmdline(info["pid"])
            if inferred:
                project_name, branch = git_info(inferred)

        if not project_name and port in docker_map:
            project_name, branch = git_info(docker_map[port])

        # Skip non-git processes (system services, apps, etc.)
        if not project_name:
            continue

        entry = {
            "port": port,
            "branch": branch or "—",
            "cmd": info.get("cmd", "?"),
            "project": project_name,
        }
        projects[entry["project"]].append(entry)

    log.info("scan complete: %d projects, %.0fms total",
             len(projects), (time.monotonic() - t_start) * 1000)
    return dict(projects)


HTML_TEMPLATE = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>porthole</title>
<style>
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
    background: #0d1117;
    color: #c9d1d9;
    padding: 1rem;
    max-width: 40rem;
    margin: 0 auto;
  }
  header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 1.5rem;
    padding-bottom: 0.75rem;
    border-bottom: 1px solid #21262d;
  }
  h1 {
    font-size: 1.25rem;
    font-weight: 600;
    color: #e6edf3;
    letter-spacing: -0.01em;
  }
  button {
    background: #21262d;
    color: #c9d1d9;
    border: 1px solid #30363d;
    border-radius: 6px;
    padding: 0.4rem 0.75rem;
    font-size: 0.8rem;
    cursor: pointer;
    transition: background 0.15s;
  }
  button:hover { background: #30363d; }
  button:active { background: #3a424b; }
  .project {
    margin-bottom: 1.25rem;
  }
  .project-name {
    font-size: 0.75rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: #8b949e;
    margin-bottom: 0.4rem;
    padding-left: 0.125rem;
  }
  .entries {
    background: #161b22;
    border: 1px solid #21262d;
    border-radius: 8px;
    overflow: hidden;
  }
  a.entry {
    display: flex;
    align-items: baseline;
    gap: 0.75rem;
    padding: 0.75rem 1rem;
    text-decoration: none;
    color: inherit;
    border-bottom: 1px solid #21262d;
    min-height: 2.75rem;
    transition: background 0.1s;
  }
  a.entry:last-child { border-bottom: none; }
  a.entry:hover { background: #1c2129; }
  a.entry:active { background: #21262d; }
  .branch {
    font-weight: 600;
    color: #e6edf3;
    font-size: 0.95rem;
    flex-shrink: 0;
  }
  .meta {
    font-size: 0.75rem;
    color: #6e7681;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .empty {
    text-align: center;
    color: #6e7681;
    padding: 3rem 1rem;
    font-size: 0.9rem;
  }
</style>
</head>
<body>
<header>
  <h1>porthole</h1>
  <button onclick="location.reload()">refresh</button>
</header>
<div id="root"></div>
<script>
const data = __DATA__;
const host = __HOST__;
const root = document.getElementById("root");

const projects = Object.keys(data).sort();
if (projects.length === 0) {
  root.innerHTML = '<div class="empty">No dev servers detected (ports 3000\u20139999)</div>';
} else {
  projects.forEach(name => {
    const div = document.createElement("div");
    div.className = "project";

    const h = document.createElement("div");
    h.className = "project-name";
    h.textContent = name;
    div.appendChild(h);

    const entries = document.createElement("div");
    entries.className = "entries";

    data[name].sort((a, b) => a.port - b.port).forEach(e => {
      const a = document.createElement("a");
      a.className = "entry";
      a.href = "http://" + host + ":" + e.port;
      a.target = "_blank";
      a.innerHTML =
        '<span class="branch">' + esc(e.branch) + '</span>' +
        '<span class="meta">:' + e.port + ' · ' + esc(e.cmd) + '</span>';
      entries.appendChild(a);
    });

    div.appendChild(entries);
    root.appendChild(div);
  });
}

function esc(s) {
  const d = document.createElement("span");
  d.textContent = s;
  return d.innerHTML;
}
</script>
</body>
</html>
"""


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        host_header = self.headers.get("Host", "localhost")
        # Strip port from host header if present
        hostname = host_header.rsplit(":", 1)[0] if ":" in host_header else host_header

        projects = scan()

        html = HTML_TEMPLATE.replace(
            "__DATA__", json.dumps(projects)
        ).replace(
            "__HOST__", json.dumps(hostname)
        )

        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(html.encode())

    def log_message(self, format, *args):
        # Quiet logging — just method and path
        pass


def main():
    server = http.server.HTTPServer(("", PORT), Handler)
    print(f"porthole listening on http://localhost:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down")
        server.server_close()


if __name__ == "__main__":
    main()
