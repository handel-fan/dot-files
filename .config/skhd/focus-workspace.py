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

if target not in {"flowmo", "zennotes", "scratch"}:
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

if target == "scratch" and target not in names:
    action(session, "new-tab", "--name", "scratch", "--cwd", str(HOME))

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
