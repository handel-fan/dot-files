import os
import sys
import re
import json
import time
import socket
import msgpack
import fcntl
import subprocess
from pathlib import Path

HOME = Path.home()
DATA = HOME / ".local/share/safe-restart"
STATE = DATA / "state.json"

def run(*args, check=True):
    return subprocess.run(
        args, text=True, capture_output=True,
        check=check, timeout=30
    ).stdout.strip()

def boot():
    return run("/usr/sbin/sysctl", "-n", "kern.bootsessionuuid")

def apps():
    return run("/usr/bin/lsappinfo", "list")

def running(bundle):
    return f"bundleID=\"{bundle}\"" in apps()

def desktop(number, app):
    try:
        run("/opt/homebrew/bin/yabai", "-m", "space", "--focus", str(number))
    except Exception:
        print("Desktop focus unavailable; activating application")
    run("/usr/bin/open", "-a", app)

def cubase_check():
    if re.search(r"\"Cubase(?: 14)?\"|bundleID=\"com\.steinberg\.cubase", apps(), re.I):
        print("BLOCKED: Cubase is running")
        desktop(3, "Cubase 14")
        sys.exit(1)

def sessions():
    p = subprocess.run(
        ["zellij", "list-sessions"],
        capture_output=True, text=True, timeout=15
    )
    output = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", p.stdout)
    result = []
    for line in output.splitlines():
        if "[Created" in line and "EXITED" not in line:
            result.append(line.split("[Created")[0].strip())
    if p.returncode and "No active" not in p.stdout + p.stderr:
        raise RuntimeError(p.stderr or p.stdout)
    return result

def action(session, *args):
    return run("zellij", "--session", session, "action", *args)

def panes(session):
    return json.loads(action(session, "list-panes", "--json"))

def inspect_socket(path):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(4)
        sock.connect(str(path))
        expr = "[getpid(), $ZELLIJ_SESSION_NAME, $ZELLIJ_PANE_ID, getbufinfo({\"bufmodified\":1})]"
        sock.sendall(msgpack.packb(
            [0, 1, "nvim_eval", [expr]], use_bin_type=True
        ))
        decoder = msgpack.Unpacker(raw=False, strict_map_key=False)
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                raise RuntimeError("Neovim disconnected")
            decoder.feed(chunk)
            for response in decoder:
                if response[0] == 1 and response[1] == 1:
                    if response[2]:
                        raise RuntimeError(response[2])
                    return response[3]

def check_nvim(active):
    processes = {}
    for line in run("/bin/ps", "-axo", "pid=,ppid=,comm=").splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and Path(parts[2]).name == "nvim":
            processes[int(parts[0])] = int(parts[1])

    inspected = set()
    dirty = []
    tmp = Path(os.environ.get("TMPDIR", "/tmp"))
    sockets = list(tmp.glob("nvim*/**/nvim.*"))

    for path in sockets:
        if not path.is_socket():
            continue
        try:
            pid, session, pane, buffers = inspect_socket(path)
        except Exception as exc:
            print(f"Socket unavailable: {path}: {exc}")
            continue

        inspected.add(pid)
        parent = processes.get(pid)
        while parent in processes and parent not in inspected:
            inspected.add(parent)
            parent = processes.get(parent)

        print(f"Neovim PID {pid}: {len(buffers)} modified buffers")
        if buffers:
            dirty.append((session, pane, buffers))

    if dirty:
        order = {}
        for session in active:
            for pane in panes(session):
                order[(session, str(pane["id"]))] = pane["tab_position"]

        dirty.sort(key=lambda entry: (
            entry[0] != os.environ.get("ZELLIJ_SESSION_NAME"),
            entry[0],
            order.get((entry[0], str(entry[1])), 9999)
        ))

        session, pane, buffers = dirty[0]
        print("BLOCKED: Unsaved Neovim buffers")
        for item in buffers:
            print(item.get("name") or "[Unnamed buffer]")

        desktop(2, "Ghostty")
        if session in active and str(pane).isdigit():
            current = os.environ.get("ZELLIJ_SESSION_NAME")
            if current and current != session:
                action(current, "switch-session", session)
            action(session, "focus-pane-id", f"terminal_{pane}")

        sys.exit(1)

    missing = set(processes) - inspected
    if missing:
        print("BLOCKED: Uninspected Neovim processes:", sorted(missing))
        desktop(2, "Ghostty")
        sys.exit(1)

def preflight():
    cubase_check()
    active = sessions()
    print("Active Zellij sessions:", active)
    check_nvim(active)
    print("All restart safety checks passed")
    return active

def prepare():
    active = preflight()

    for session in active:
        print("Saving Zellij session:", session)
        action(session, "save-session")

    previous = json.loads(STATE.read_text()) if STATE.exists() else {}
    chrome = running("com.google.Chrome")
    ghostty = running("com.mitchellh.ghostty")

    if previous.get("boot") == boot():
        chrome = chrome or previous.get("chrome", False)

    state = {
        "boot": boot(),
        "chrome": chrome,
        "ghostty": ghostty,
        "sessions": active,
        "apps_restored": False
    }

    STATE.write_text(json.dumps(state, indent=2))
    print("Saved restart state:", state)

    if running("com.google.Chrome"):
        print("Quitting Chrome gracefully")
        run("/usr/bin/osascript", "-e",
            "tell application id \"com.google.Chrome\" to quit")

        for _ in range(30):
            if not running("com.google.Chrome"):
                break
            time.sleep(1)
        else:
            raise RuntimeError("Chrome did not quit")

    cubase_check()
    check_nvim(active)
    print("READY TO RESTART")

def restore_apps():
    if not STATE.exists():
        return
    state = json.loads(STATE.read_text())
    if state["boot"] == boot() or state["apps_restored"]:
        return

    if state["chrome"] and not running("com.google.Chrome"):
        run("/usr/bin/open", "-a", "Google Chrome",
            "--args", "--restore-last-session")

    if state["ghostty"] and not running("com.mitchellh.ghostty"):
        run("/usr/bin/open", "-a", "Ghostty")

    with (DATA / "state.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = json.loads(STATE.read_text())
        state["apps_restored"] = True
        STATE.write_text(json.dumps(state, indent=2))

def claim_session():
    with (DATA / "state.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not STATE.exists():
            return
        state = json.loads(STATE.read_text())
        if state["boot"] == boot() or not state["sessions"]:
            return

        name = state["sessions"].pop(0)
        STATE.write_text(json.dumps(state, indent=2))
        print(name)

def resume_commands(session):
    for _ in range(60):
        try:
            items = panes(session)
            if items:
                break
        except Exception:
            pass
        time.sleep(1)
    else:
        raise RuntimeError("Session did not become available")

    for pane in items:
        if pane.get("is_plugin") or not pane.get("is_held"):
            continue

        command = pane.get("pane_command") or pane.get("terminal_command") or ""
        command = command.strip()
        pane_id = "terminal_{}".format(pane["id"])

        if re.fullmatch(r"(?:/[^ ]*/)?(?:fish|zn)(?: --login| --interactive| -l)*", command):
            action(session, "write", "--pane-id", pane_id, "13")
        elif re.match(r"^(?:/[^ ]*/)?nvim(?: |$)", command):
            action(session, "write", "--pane-id", pane_id, "13")
        else:
            print("Manual confirmation retained:", command)

def startup_check():
    output = run("/usr/bin/sfltool", "dumpbtm")
    matches = [line.strip() for line in output.splitlines()
               if "cubase" in line.lower()]
    print("Cubase login registration:", matches or "None detected")
    print("Chrome running:", running("com.google.Chrome"))
    print("Ghostty running:", running("com.mitchellh.ghostty"))
    print("SoundSource running:", running("com.rogueamoeba.soundsource"))
    print("SoundID Reference running:",
          running("com.sonarworks.soundid.reference.systemwide"))

mode = sys.argv[1]
if mode == "check":
    preflight()
elif mode == "prepare":
    prepare()
elif mode == "restore":
    restore_apps()
elif mode == "claim":
    claim_session()
elif mode == "resume":
    resume_commands(sys.argv[2])
elif mode == "startup-check":
    startup_check()

