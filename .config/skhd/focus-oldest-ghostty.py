
import json
import subprocess
import sys
import time

YABAI = "/opt/homebrew/bin/yabai"

def run(*args):
    return subprocess.check_output(
        args, text=True, timeout=5,
        stderr=subprocess.PIPE
    ).strip()

def elapsed_seconds(value):
    days = 0
    if "-" in value:
        days, value = value.split("-", 1)
        days = int(days)

    seconds = 0
    for part in value.split(":"):
        seconds = seconds * 60 + int(part)

    return days * 86400 + seconds

def uptime(pid):
    value = run("/bin/ps", "-p", str(pid), "-o", "etime=")
    return elapsed_seconds(value)

def main():
    windows = json.loads(run(YABAI, "-m", "query", "--windows"))

    candidates = [
        w for w in windows
        if w.get("app") == "Ghostty"
        and w.get("subrole") == "AXStandardWindow"
        and w.get("root-window", True)
        and w.get("space", 0) > 0
    ]

    if not candidates:
        print("No Ghostty windows found")
        return

    ages = {}
    ranked = []

    for w in candidates:
        pid = w["pid"]

        try:
            if pid not in ages:
                ages[pid] = uptime(pid)

            ranked.append((ages[pid], w))
        except (subprocess.SubprocessError, ValueError):
            continue

    if not ranked:
        sys.exit("No running Ghostty processes found")

    ranked.sort(key=lambda item: (-item[0], item[1]["id"]))

    print("=== GHOSTTY WINDOWS BY UPTIME ===")
    for age, w in ranked:
        print(
            "Window:", w["id"],
            "| PID:", w["pid"],
            "| Uptime:", age, "seconds",
            "| Desktop:", w["space"],
            "| Title:", w["title"]
        )

    age, target = ranked[0]
    window_id = str(target["id"])
    space_id = str(target["space"])

    print("Selected oldest Ghostty:", window_id)

    if "--detect-only" in sys.argv:
        return

    current = json.loads(
        run(YABAI, "-m", "query", "--spaces", "--space")
    )

    if str(current["index"]) != space_id:
        run(YABAI, "-m", "space", "--focus", space_id)

    if target.get("is-minimized"):
        run(YABAI, "-m", "window", "--deminimize", window_id)

    for attempt in range(20):
        try:
            run(YABAI, "-m", "window", "--focus", window_id)
            print("Focused Ghostty window:", window_id)
            return
        except subprocess.SubprocessError:
            time.sleep(0.1)

    sys.exit("Could not focus oldest Ghostty window")

if __name__ == "__main__":
    main()
