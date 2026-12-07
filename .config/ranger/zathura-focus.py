#!/opt/homebrew/bin/python3
import json
import subprocess
import sys
import time
from pathlib import Path
from datetime import datetime

YABAI = "/opt/homebrew/bin/yabai"
ZATHURA = "/opt/homebrew/bin/zathura"
LOG = Path.home() / "Library/Logs/ranger-zathura-focus.log"

def log(message):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as output:
        print(datetime.now().isoformat(), message, file=output)

def run(args):
    return subprocess.run(
        args, capture_output=True, text=True, timeout=3
    )

def focus(process):
    pid = process.pid
    deadline = time.monotonic() + 15
    activated = False
    q = chr(34)

    log(f"Started Zathura PID={pid}")

    while time.monotonic() < deadline:
        if process.poll() is not None:
            log(f"PID={pid} exited before focus")
            return False

        try:
            if not activated:
                script = (
                    f"tell application {q}System Events{q} "
                    f"to set frontmost of "
                    f"(first process whose unix id is {pid}) to true"
                )
                result = run(["/usr/bin/osascript", "-e", script])
                activated = result.returncode == 0

                if activated:
                    log(f"Activated PID={pid}")

            result = run([YABAI, "-m", "query", "--windows"])

            if result.returncode == 0:
                windows = json.loads(result.stdout)
                candidates = [
                    w for w in windows
                    if w.get("pid") == pid
                    and w.get("has-ax-reference")
                ]

                for window in candidates:
                    wid = str(window["id"])

                    if window.get("has-focus"):
                        log(f"SUCCESS PID={pid} WINDOW={wid}")
                        return True

                    run([YABAI, "-m", "window", "--focus", wid])
                    check = run([
                        YABAI, "-m", "query",
                        "--windows", "--window"
                    ])

                    if check.returncode == 0:
                        focused = json.loads(check.stdout)
                        if focused.get("id") == window["id"]:
                            log(f"SUCCESS PID={pid} WINDOW={wid}")
                            return True

        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            log(str(error))

        time.sleep(0.15)

    log(f"TIMEOUT PID={pid} activation={activated}")
    return False

def main():
    processes = [
        subprocess.Popen([ZATHURA, "--", filename])
        for filename in sys.argv[1:]
    ]

    if processes:
        focus(processes[-1])

    for process in processes:
        process.wait()

if __name__ == "__main__":
    main()
