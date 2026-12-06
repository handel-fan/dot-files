
import json
import os
import subprocess
import sys
from pathlib import Path

YABAI = "/opt/homebrew/bin/yabai"
ZELLIJ = "/opt/homebrew/bin/zellij"
VIEWER = Path.home() / ".config/skhd/show-shortcuts.py"

os.environ.pop("ZELLIJ", None)
os.environ.pop("ZELLIJ_SESSION_NAME", None)

def run(*args):
    return subprocess.check_output(
        args, text=True, timeout=3, stderr=subprocess.PIPE
    ).strip()

def detect():
    try:
        window = json.loads(run(YABAI, "-m", "query", "--windows", "--window"))

        if window.get("app") != "Ghostty":
            return "global", "Focused application: " + window.get("app", "unknown")

        title = window.get("title", "")
        sessions = run(ZELLIJ, "list-sessions", "--no-formatting")

        matches = [
            line.split()[0]
            for line in sessions.splitlines()
            if line.strip()
            and "EXITED" not in line.upper()
            and line.split()[0] in title
        ]

        if len(matches) != 1:
            return "global", "Cannot identify unique session from window: " + title

        session = matches[0]

        try:
            tab = json.loads(run(
                ZELLIJ, "--session", session,
                "action", "current-tab-info", "--json"
            ))["name"]
        except Exception:
            tabs = json.loads(run(
                ZELLIJ, "--session", session,
                "action", "list-tabs", "--json"
            ))
            active = [t["name"] for t in tabs if t.get("active")]
            if len(active) != 1:
                return "global", "Cannot identify unique active tab"
            tab = active[0]

        page = "zennotes" if tab.lower() == "zennotes" else "global"
        return page, f"Session: {session}; Active tab: {tab}"

    except Exception as exc:
        return "global", str(exc)

page, reason = detect()
print(f"Detected page: {page}; {reason}", flush=True)

if "--detect-only" not in sys.argv:
    command = [
        "/usr/bin/open", "-na", "Ghostty",
        "--args", "--title=Shortcuts",
        "-e", "/opt/homebrew/bin/python3", str(VIEWER)
    ]

    if page == "zennotes":
        command.append("--zennotes")

    subprocess.run(command, check=True)
