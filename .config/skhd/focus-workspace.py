import subprocess
import json
import sys
import os
import time
import fcntl
from pathlib import Path

HOME = Path.home()
Z = "/opt/homebrew/bin/zellij"
Y = "/opt/homebrew/bin/yabai"

os.environ.pop("ZELLIJ", None)
os.environ.pop("ZELLIJ_SESSION_NAME", None)
os.environ["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

os.chdir(HOME)

lock = open(HOME / ".config/skhd/workspace.lock", "w")
fcntl.flock(lock, fcntl.LOCK_EX)

target = sys.argv[1]

if target not in {"flowmo", "zennotes", "canban", "scratch"}:
    sys.exit("Unknown workspace tab")

def run(*args):
    return subprocess.check_output(
        args, text=True, timeout=10
    ).strip()

def action(session, *args):
    return run(Z, "--session", session, "action", *args)

def tabs(session):
    return action(session, "query-tab-names").splitlines()

def windows():
    return [
        w for w in json.loads(run(Y, "-m", "query", "--windows"))
        if w["app"] == "Ghostty"
    ]

def matching_windows(session):
    return [w for w in windows() if session in w.get("title", "")]

def launch(session, attach=False):
    command = [Z, "attach", session] if attach else [
        Z, "--session", session
    ]
    subprocess.run([
        "/usr/bin/open", "-na", "/Applications/Ghostty.app",
        "--args",
        "--title=Workspace: " + session,
        "--working-directory=" + str(HOME),
        "-e", *command
    ], check=True)

listing = subprocess.run(
    [Z, "list-sessions", "--no-formatting"],
    capture_output=True, text=True
)

matches = []

for line in listing.stdout.splitlines():
    if not line.strip() or "EXITED" in line.upper():
        continue
    session = line.split()[0]
    try:
        names = tabs(session)
        if {"flowmo", "zennotes"}.issubset(names):
            matches.append(session)
    except subprocess.SubprocessError:
        continue

if len(matches) > 1:
    focused = [
        s for s in matches
        if any(w.get("has-focus") for w in matching_windows(s))
    ]
    if len(focused) != 1:
        sys.exit("Multiple workspace sessions: " + str(matches))
    matches = focused

if matches:
    session = matches[0]
    if not matching_windows(session):
        launch(session, attach=True)
else:
    session = "workspace-" + str(int(time.time()))
    launch(session)

for attempt in range(40):
    try:
        names = tabs(session)
        found = matching_windows(session)
        if {"flowmo", "zennotes"}.issubset(names) and found:
            break
    except subprocess.SubprocessError:
        pass
    time.sleep(0.25)
else:
    sys.exit("Workspace session or window unavailable: " + session)


def scratch_processes():
    rows = {}
    for line in run("/bin/ps", "-axo", "pid,ppid,pgid,tpgid,tty,stat,comm").splitlines():
        fields = line.split(None, 6)
        if len(fields) != 7:
            continue
        pid, ppid, pgid, tpgid, tty, stat, comm = fields
        try:
            rows[int(pid)] = (int(ppid), int(pgid), int(tpgid), tty, stat, comm)
        except ValueError:
            continue
    if not rows:
        raise RuntimeError("Empty process inventory")
    return rows


def scratch_program(comm):
    return Path(comm).name.lstrip("-")


def scratch_pane_roots(session, rows):
    import re
    roots = {}
    for pid, (ppid, pgid, tpgid, tty, stat, comm) in rows.items():
        parent = rows.get(ppid)
        if not parent or scratch_program(parent[5]) != "zellij" or tty in {"?", "??", "-"} or stat.startswith("Z"):
            continue
        try:
            env = subprocess.run(["/bin/ps", "eww", "-p", str(pid), "-o", "command="],
                                 capture_output=True, text=True, errors="replace", timeout=2)
        except (OSError, subprocess.SubprocessError):
            continue
        if env.returncode:
            continue
        # Never print the environment. Match only the two relevant variables.
        if not re.search(r"(?:^|\s)ZELLIJ_SESSION_NAME=" + re.escape(session) + r"(?=\s|$)", env.stdout):
            continue
        ids = set(re.findall(r"(?:^|\s)ZELLIJ_PANE_ID=(\d+)(?=\s|$)", env.stdout))
        if len(ids) == 1:
            roots.setdefault(int(next(iter(ids))), []).append(pid)
    return roots


def scratch_idle(pane, rows, roots):
    if any(pane.get(k) for k in ("exited", "is_held", "is_suppressed")):
        return False
    pids = roots.get(pane.get("id"), [])
    if len(pids) != 1 or pids[0] not in rows:
        return False
    pid = pids[0]
    _, pgid, tpgid, tty, stat, comm = rows[pid]
    if scratch_program(comm) not in {"fish", "bash", "zsh", "sh"}:
        return False
    if not stat.startswith(("S", "I")) or pgid <= 0 or tpgid != pgid:
        return False
    # Fish can run children in the same foreground process group. Also
    # consider background jobs busy, and disregard only dead/zombie processes.
    return not any(other != pid and row[3] == tty and not row[4].startswith("Z")
                   for other, row in rows.items())


def scratch_choice(names, panes, rows, roots):
    import re
    candidates = [n for n in names if re.fullmatch(r"scratch(?:-[1-9][0-9]*)?", n)]
    for name in candidates:
        if names.count(name) != 1:
            continue
        terminals = [p for p in panes if p.get("tab_name") == name and not p.get("is_plugin")]
        if terminals and all(scratch_idle(p, rows, roots) for p in terminals):
            return name, False
    number = 1
    while True:
        name = "scratch" if number == 1 else "scratch-" + str(number)
        if name not in names:
            return name, True
        number += 1


def allocate_scratch(session):
    names = tabs(session)
    try:
        panes = json.loads(action(session, "list-panes", "--all", "--json"))
        if not isinstance(panes, list):
            raise ValueError("Unexpected pane inventory")
        rows = scratch_processes()
        roots = scratch_pane_roots(session, rows)
        name, create = scratch_choice(names, panes, rows, roots)
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as exc:
        # If inspection fails, never reuse a potentially occupied terminal.
        print("Scratch inspection unavailable:", type(exc).__name__, file=sys.stderr)
        name, create = scratch_choice(names, [], {}, {})
    if create:
        action(session, "new-tab", "--name", name, "--cwd", str(HOME))
    print("Scratch:", "created" if create else "reused", name)
    return name


if target == "scratch":
    target = allocate_scratch(session)

if target not in tabs(session):
    sys.exit("Requested tab unavailable: " + target)

window = next(
    (w for w in found if w.get("has-focus")),
    found[0]
)

space = json.loads(run(Y, "-m", "query", "--spaces", "--space"))

if space["index"] != window["space"]:
    run(Y, "-m", "space", "--focus", str(window["space"]))

for attempt in range(20):
    result = subprocess.run(
        [Y, "-m", "window", "--focus", str(window["id"])],
        capture_output=True
    )
    if result.returncode == 0:
        break
    time.sleep(0.1)
else:
    sys.exit("Could not focus workspace window")

action(session, "go-to-tab-name", target)
print("Focused:", session, target)
