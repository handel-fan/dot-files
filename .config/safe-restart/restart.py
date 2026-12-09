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

# Non-interactive safety check support
# Safe blocker navigation without switching sessions

def activate_existing(app):
    # Activate an existing application without requesting a new terminal window.
    run("/usr/bin/osascript", "-e",
        'tell application "System Events"', "-e",
        'if exists process "' + app + '" then', "-e",
        'set frontmost of process "' + app + '" to true', "-e",
        'end if', "-e", 'end tell')


def cubase_check(*, focus=False):
    if re.search(r"\"Cubase(?: 14)?\"|bundleID=\"com\.steinberg\.cubase", apps(), re.I):
        print("BLOCKED: Cubase is running")
        if focus:
            try:
                activate_existing("Cubase 14")
            except Exception as exc:
                print("Could not focus Cubase:", exc)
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

# BEGIN Zellij-only Neovim safety policy

def process_snapshot():
    # Include birth time and owner to avoid acting on a reused PID.
    rows = {}
    for line in run('/bin/ps', '-axo', 'uid=,pid=,ppid=,lstart=,comm=').splitlines():
        f = line.split(None, 8)
        if len(f) != 9 or not all(x.isdigit() for x in f[:3]):
            raise RuntimeError('Cannot parse process inventory; restart blocked')
        uid, pid, parent = map(int, f[:3])
        rows[pid] = (uid, parent, ' '.join(f[3:8]), f[8])
    if os.getpid() not in rows:
        raise RuntimeError('Incomplete process inventory; restart blocked')
    return rows


def process_location(pid, rows):
    # A Zellij pane process (or its descendants) is owned by the Zellij server.
    # An incomplete/cyclic ancestry is not proof that an editor is outside.
    visited = set()
    while pid > 1:
        if pid in visited or pid not in rows:
            return 'unknown'
        visited.add(pid)
        row = rows[pid]
        if Path(row[3]).name == 'zellij':
            return 'zellij'
        pid = row[1]
    return 'outside'


def editor_root(pid, editors, rows):
    seen = {pid}
    while rows[pid][1] in editors:
        parent = rows[pid][1]
        if parent in seen:
            raise RuntimeError('Cyclic Neovim process tree')
        seen.add(parent)
        pid = parent
    return pid


def same_editor(pid, original, rows):
    row = rows.get(pid)
    return bool(row and row[0] == os.getuid() and
                row[2:] == original[2:] and Path(row[3]).name == 'nvim')


def terminate_outside(group, original):
    import signal
    # TERM first (allows Neovim to preserve recovery data), KILL only if needed.
    # Recheck identity and ancestry immediately before every signal.
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in sorted(group, reverse=True):
            rows = process_snapshot()
            if not same_editor(pid, original[pid], rows):
                continue
            if process_location(pid, rows) != 'outside':
                raise RuntimeError(f'Neovim PID {pid} location changed; restart blocked')
            try:
                os.kill(pid, sig)
                print(f'Outside-Zellij Neovim PID {pid}: {sig.name}', flush=True)
            except ProcessLookupError:
                pass
        def gone():
            rows = process_snapshot()
            return not any(same_editor(p, original[p], rows) for p in group)
        if wait_for(gone, 4):
            return
    raise RuntimeError('Outside-Zellij Neovim did not exit; restart blocked')


def check_nvim(active, *, focus=False, cleanup=False):
    rows = process_snapshot()
    editors = {p for p, row in rows.items()
               if row[0] == os.getuid() and Path(row[3]).name == 'nvim'}
    live = {}
    for session in active:
        for pane in panes(session):
            if not pane.get('is_plugin') and not pane.get('exited'):
                live[(session, str(pane['id']))] = pane
    groups = {}
    for pid in editors:
        groups.setdefault(editor_root(pid, editors, rows), set()).add(pid)
    reports = {}
    tmp = Path(os.environ.get('TMPDIR', '/tmp'))
    for path in tmp.glob('nvim*/**/nvim.*'):
        try:
            if not path.is_socket() or path.stat().st_uid != os.getuid():
                continue
            pid, session, pane, buffers = inspect_socket(path)
            if pid in editors:
                reports[pid] = (session, str(pane), buffers)
        except Exception as exc:
            print(f'Neovim socket unavailable: {path}: {exc}')
    dirty = []
    unknown = []
    outside = []
    for root, group in sorted(groups.items()):
        locations = {process_location(pid, rows) for pid in group}
        items = [(pid, reports[pid]) for pid in sorted(group) if pid in reports]
        # Conflicting evidence must never cause a potentially reachable editor
        # to be killed. A stale session name after rename is handled below.
        claimed_live = any((s, p) in live for _, (s, p, _) in items)
        if locations == {'outside'} and not claimed_live:
            outside.append(group)
            print(f'Outside Zellij: Neovim PIDs {sorted(group)}; '
                  + ('will terminate' if cleanup else 'would terminate during safe_restart'))
            continue
        if locations != {'zellij'} or not items:
            unknown.extend(sorted(group))
            continue
        covered = set()
        for pid, (session, pane, buffers) in items:
            p = pid
            while p in group and p not in covered:
                covered.add(p)
                p = rows[p][1]
            key = (session, pane)
            # Renamed sessions can leave stale names in running pane environments.
            # Only resolve by pane ID when exactly one live session exists.
            if key not in live and session not in active and len(active) == 1:
                key = (active[0], pane)
            if key not in live:
                unknown.append(pid)
                continue
            print(f'Neovim PID {pid}: {len(buffers)} modified buffers '
                  f'({key[0]} / {live[key]["tab_name"]} / terminal_{key[1]})')
            if buffers:
                dirty.append((key, pid, buffers))
        unknown.extend(sorted(group - covered))

    if cleanup:
        # The user explicitly authorized terminating editors outside Zellij,
        # including modified buffers. Never signal a Zellij-owned editor.
        for group in outside:
            terminate_outside(group, rows)

    if dirty or unknown:
        if dirty:
            print('BLOCKED: Unsaved Neovim buffers')
        current = os.environ.get('ZELLIJ_SESSION_NAME', '')
        dirty.sort(key=lambda item: (item[0][0] != current, item[0][0],
                   live[item[0]].get('tab_position', 9999), item[1]))
        for (session, pane), pid, buffers in dirty:
            print(f'  PID {pid} | {session} | {live[(session, pane)]["tab_name"]} | terminal_{pane}')
            for item in buffers:
                print('    ' + (item.get('name') or '[Unnamed buffer]'))
        if unknown:
            print('BLOCKED: Could not safely inspect/map Zellij or ambiguous Neovim PIDs:', sorted(set(unknown)))
        if focus and dirty:
            (session, pane), _, _ = dirty[0]
            try:
                # No Ghostty activation, session switching, or new terminal windows.
                action(session, 'focus-pane-id', 'terminal_' + pane)
                clients = action(session, 'list-clients')
                if any(re.match(r'^\s*\d+\s+terminal_' + re.escape(pane) + r'(?:\s|$)', line)
                       for line in clients.splitlines()):
                    print(f'Focused Neovim pane {pane} in {session}')
                else:
                    print(f'Pane focus not verified; attach to {session}, tab {live[(session, pane)]["tab_name"]}')
            except Exception as exc:
                print('Could not focus Zellij pane:', exc)
        sys.exit(1)

    # If a new editor appeared during cleanup, block rather than risk missing it.
    if cleanup:
        latest = process_snapshot()
        new_editors = [p for p, row in latest.items()
                       if row[0] == os.getuid() and Path(row[3]).name == 'nvim'
                       and (p not in editors or not same_editor(p, rows[p], latest))]
        if new_editors:
            print('BLOCKED: New Neovim processes appeared during safety check:', new_editors)
            sys.exit(1)

# END Zellij-only Neovim safety policy


def preflight(*, focus=False):
    cubase_check(focus=focus)
    active = sessions()
    print("Active Zellij sessions:", active)
    check_nvim(active, focus=focus, cleanup=focus)
    print("All restart safety checks passed")
    return active

# BEGIN verified safe-restart restoration
CHROME_STATE = HOME / "Library/Application Support/Google/Chrome/Local State"
CHROME_BIN = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
ZCACHE = HOME / "Library/Caches/org.Zellij-Contributors.Zellij/contract_version_1/session_info"
FISH = "/opt/homebrew/bin/fish"
ZELLIJ = "/opt/homebrew/bin/zellij"
WORKSPACE = HOME / ".config/zellij/layouts/startup-workspace.kdl"
WORK_COMMANDS = {
    "flowmo": "flowmo; exec fish",
    "zennotes": "zn tui --vault ~/Dropbox/notes/keep; exec fish",
}


def write_state(state):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n")
    tmp.replace(STATE)


def chrome_profiles():
    data = json.loads(CHROME_STATE.read_text())["profile"]
    known = data.get("info_cache", {})
    return list(dict.fromkeys(p for p in data.get("last_active_profiles", [])
                              if p in known and Path(p).name == p))


def wait_for(test, seconds=30):
    deadline = time.monotonic() + seconds
    while True:
        try:
            if test():
                return True
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(1)


# BEGIN timestamped Zellij session names

def restart_session_name():
    return time.strftime("%y%m%d%H%M")


def choose_restart_names(state):
    # Allocate short names while leaving all running sessions untouched.
    used = {p.name for p in ZCACHE.iterdir()} if ZCACHE.exists() else set()
    used.update(sessions())
    base = restart_session_name()
    names = {}
    for old in state["sessions"]:
        if not (ZCACHE / old / "session-layout.kdl").is_file():
            raise RuntimeError("No saved layout for " + old + "; restart blocked")
        for suffix in [""] + list("abcdefghijklmnopqrstuvwxyz"):
            new = base + suffix
            if new not in used:
                break
        else:
            raise RuntimeError("No unused short session name; restart blocked")
        # Ask the local CLI to validate the exact name without creating a session.
        probe = subprocess.run([ZELLIJ, "--session", new, "action", "list-clients"],
                               capture_output=True, text=True, timeout=15)
        if "invalid value" in probe.stderr.lower() or "session name must" in probe.stderr.lower():
            raise RuntimeError("Zellij rejected short name: " + new)
        names[old] = new
        used.add(new)
    state["session_renames"] = names


def assign_saved_names(state):
    # Called only after a different boot has been confirmed by restore_apps.
    # Keep the source layout until it can be renamed atomically after shutdown.
    for old, new in list(state.get("session_renames", {}).items()):
        if old not in state.get("sessions", []):
            continue
        if not re.fullmatch(r"[0-9]{10}[a-z]?", new) or Path(old).name != old or old in (".", ".."):
            raise RuntimeError("Invalid saved session naming plan")
        if old in sessions():
            # A session already restored independently must not be disturbed.
            print("Keeping already-active session name:", old, flush=True)
            continue
        source, destination = ZCACHE / old, ZCACHE / new
        if source.exists():
            if destination.exists() or new in sessions():
                raise RuntimeError("Short session name already exists: " + new)
            if not (source / "session-layout.kdl").is_file():
                raise RuntimeError("Missing saved layout: " + old)
            source.rename(destination)
        if not (destination / "session-layout.kdl").is_file():
            raise RuntimeError("Saved session not found under either name: " + old)
        state["sessions"][state["sessions"].index(old)] = new
        write_state(state)
        print("Saved session renamed after reboot:", old, "->", new, flush=True)

# END timestamped Zellij session names

def prepare():
    active = preflight(focus=True)
    previous = json.loads(STATE.read_text()) if STATE.exists() else {}
    current_boot = boot()
    chrome = running("com.google.Chrome")
    ghostty = running("com.mitchellh.ghostty")
    profiles, chrome_windows = capture_chrome() if chrome else ([], [])
    # If a previous preparation quit Chrome but the restart was canceled,
    # keep that snapshot instead of silently discarding it.
    if not chrome and previous.get("boot") == current_boot and previous.get("chrome"):
        if "chrome_profiles" not in previous or "chrome_window_signatures" not in previous:
            raise RuntimeError("Previous Chrome snapshot has no profile list; reopen Chrome before retrying")
        chrome = True
        profiles = previous["chrome_profiles"]
        chrome_windows = previous["chrome_window_signatures"]

    cubase_check(focus=True)
    check_nvim(active, focus=True, cleanup=True)

    for session in active:
        print("Saving Zellij session:", session, flush=True)
        action(session, "save-session")

    state = {"boot": current_boot, "chrome": chrome,
             "chrome_profiles": profiles, "chrome_window_signatures": chrome_windows,
             "ghostty": ghostty,
             "sessions": active, "apps_restored": False}
    choose_restart_names(state)
    write_state(state)
    print("Saved restart state:", state, flush=True)
    if running("com.google.Chrome"):
        print("Quitting Chrome gracefully", flush=True)
        run("/usr/bin/osascript", "-e", 'tell application id "com.google.Chrome" to quit')
        if not wait_for(lambda: not running("com.google.Chrome"), 30):
            raise RuntimeError("Chrome did not quit")
    print("READY TO RESTART", flush=True)


# BEGIN native Chrome restart integration

def chrome_window_signatures():
    # Store only hashes and tab counts, never the browsing URLs.
    import hashlib
    if not running("com.google.Chrome"):
        raise RuntimeError("Chrome is not running; cannot inspect windows")
    code = """JSON.stringify(Application("Google Chrome").windows().map(
        w => ({mode: w.mode(), urls: w.tabs().map(t => t.url())})
    ))"""
    p = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", code],
                       capture_output=True, text=True, timeout=15)
    if p.returncode:
        raise RuntimeError("Chrome window inspection failed (Apple Events permission or availability)")
    items = json.loads(p.stdout)
    result = []
    for w in items:
        if w["mode"] != "normal":
            raise RuntimeError("Non-normal Chrome window detected; cannot guarantee restoration")
        urls = w["urls"]
        if not all(isinstance(u, str) for u in urls):
            raise RuntimeError("Chrome returned an unreadable tab URL")
        digest = hashlib.sha256(json.dumps(urls, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        result.append([len(urls), digest])
    return sorted(result)


def capture_chrome():
    if not running("com.google.Chrome"):
        return [], []
    windows = chrome_window_signatures()
    profiles = chrome_profiles() if windows else []
    if windows and not profiles:
        raise RuntimeError("Chrome has windows but no recorded active profiles; restart blocked")
    print("Chrome snapshot:", profiles, "window tab counts:", [w[0] for w in windows], flush=True)
    return profiles, windows


def set_chrome_restart_flag(wanted):
    import shutil
    import tempfile
    if running("com.google.Chrome"):
        raise RuntimeError("Chrome already running; refusing to edit Local State")
    data = json.loads(CHROME_STATE.read_text())
    profile = data["profile"]
    if any(p not in profile.get("info_cache", {}) for p in wanted):
        raise RuntimeError("A saved Chrome profile is no longer present")
    backup = DATA / "chrome-native-backups"
    backup.mkdir(mode=0o700, exist_ok=True)
    # Back up the original file privately. Never modify Preferences or picker setting.
    with tempfile.NamedTemporaryFile(dir=backup, prefix="Local-State-", delete=False) as f:
        f.write(CHROME_STATE.read_bytes())
    print("Chrome Local State backup:", f.name, flush=True)
    profile["last_active_profiles"] = wanted
    data.setdefault("was", {})["restarted"] = True
    fd, temp = tempfile.mkstemp(dir=CHROME_STATE.parent, prefix=".safe-restart-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        shutil.copymode(CHROME_STATE, temp)
        if running("com.google.Chrome"):
            raise RuntimeError("Chrome started during preparation; refusing to overwrite Local State")
        os.replace(temp, CHROME_STATE)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    print("One-time Chrome restart flag set; picker preference unchanged", flush=True)


def chrome_window_difference(expected, actual):
    from collections import Counter
    want = Counter(map(tuple, expected))
    have = Counter(map(tuple, actual))
    return sum((want - have).values()), sum((have - want).values())


def restore_chrome(state):
    if not state.get("chrome"):
        return True
    if "chrome_window_signatures" not in state:
        print("Legacy Chrome snapshot: exact verification unavailable; no session files changed", flush=True)
        return False
    wanted = state["chrome_profiles"]
    expected = state["chrome_window_signatures"]
    print("Chrome profiles to restore:", wanted, "expected tab counts:", [w[0] for w in expected], flush=True)
    if not running("com.google.Chrome"):
        if expected:
            set_chrome_restart_flag(wanted)
            # Native mechanism verified independently; request background launch.
            run("/usr/bin/open", "-g", "-a", "Google Chrome", "--args", "--restore-last-session")
        else:
            # Chrome was open with no normal windows (e.g. profile picker).
            run("/usr/bin/open", "-g", "-a", "Google Chrome")
    if not wait_for(lambda: running("com.google.Chrome"), 30):
        raise RuntimeError("Chrome failed to launch")
    if not expected:
        return True
    deadline = time.monotonic() + 60
    while True:
        try:
            actual = chrome_window_signatures()
            active = chrome_profiles()
            flag = json.loads(CHROME_STATE.read_text()).get("was", {}).get("restarted", False)
            missing, extra = chrome_window_difference(expected, actual)
            print("Chrome verification: profiles", active, "missing windows", missing,
                  "additional windows", extra, "restart flag", flag, flush=True)
            if not missing and set(wanted) <= set(active) and not flag:
                print("Chrome restored: all original window contents verified; extra windows retained", flush=True)
                return True
        except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
            print("Chrome verification unavailable:", exc, flush=True)
        if time.monotonic() >= deadline:
            print("Chrome restoration not verified; no running windows will be closed", flush=True)
            return False
        time.sleep(3)

# END native Chrome restart integration


def normalize_layout_text(text):
    # Match Zellij 0.45.1's generated simple command-pane blocks only.
    # Never remove arbitrary panes, rewrite unrelated commands, or run all commands.
    tabs = re.compile(r'(?ms)^    tab name="([^"\n]+)"[^\n]*\{\n.*?^    \}')
    pane = re.compile(r'(?m)^([ \t]*)pane command="([^"\n]+)"([^\n{]*)\{\n'
                      r'((?:(?!^[ \t]*\}).*\n)*?)^\1\}')
    fixed = []
    def edit_tab(match):
        name = match.group(1)
        block = match.group(0)
        primary = True
        def edit_pane(p):
            nonlocal primary
            indent, command, attrs, body = p.groups()
            first = primary
            primary = False
            args = re.search(r'(?m)^\s*args (.*)$', body)
            arg_text = args.group(1) if args else ""
            basename = Path(command).name
            restart_args = json.dumps(str(HOME / ".config/safe-restart/restart.py")) + ' "prepare"'
            if arg_text == restart_args and basename.lower().startswith("python"):
                fixed.append(name + ": restart command replaced with Fish")
                return (indent + 'pane command=' + json.dumps(FISH) + attrs + '{\n' +
                        indent + '    start_suspended false\n' + indent + '}')
            expected = '"-lc" ' + json.dumps(WORK_COMMANDS.get(name, ""))
            if first and name in WORK_COMMANDS and (
                    (basename == "fish" and arg_text in ("", expected)) or
                    (name == "zennotes" and basename == "zn" and not arg_text)):
                fixed.append(name + ": startup command restored")
                return (indent + 'pane command=' + json.dumps(FISH) + attrs + '{\n' +
                        indent + '    args ' + expected + '\n' +
                        indent + '    start_suspended false\n' + indent + '}')
            return p.group(0)
        return pane.sub(edit_pane, block)
    result = tabs.sub(edit_tab, text)
    return result, fixed


def repair_saved_layout(session):
    if Path(session).name != session or session in (".", ".."):
        raise RuntimeError("Unexpected session name")
    path = ZCACHE / session / "session-layout.kdl"
    if not path.is_file():
        print("No cached layout at expected location:", path, flush=True)
        return
    before = path.read_text()
    after, fixed = normalize_layout_text(before)
    if after != before:
        import shutil
        backup = DATA / "layout-backups" / session
        backup.mkdir(parents=True, exist_ok=True)
        target = backup / ("session-layout-" + str(time.time_ns()) + ".kdl")
        shutil.copy2(path, target)
        tmp = path.with_suffix(".repair.tmp")
        tmp.write_text(after)
        tmp.replace(path)
        print("Saved original layout:", target, flush=True)
    for note in fixed:
        print("Layout repair:", note, flush=True)


def connected(session):
    if session not in sessions():
        return False
    output = action(session, "list-clients")
    return any(re.match(r"^\s*\d+\s+", line) for line in output.splitlines())


def launch_workspace(session):
    if connected(session):
        print("Zellij already attached:", session, flush=True)
        return
    if session not in sessions():
        repair_saved_layout(session)
    # A dedicated Ghostty instance guarantees a terminal starts even if macOS
    # already opened Ghostty without executing its Fish prompt hook.
    import shlex
    cmd = "exec " + shlex.join([ZELLIJ, "attach", "--create", session])
    run("/usr/bin/open", "-na", "Ghostty", "--args", "-e", FISH, "-lc", cmd)
    if not wait_for(lambda: connected(session), 60):
        raise RuntimeError("Zellij did not acquire a client: " + session)
    print("Zellij client verified:", session, flush=True)


def resume_commands(session):
    # Zellij owns ordinary pane resurrection. Only resume mandatory workspace panes.
    import shlex
    for pane in panes(session):
        name = pane.get("tab_name")
        if name not in WORK_COMMANDS or pane.get("is_plugin") or pane.get("is_floating") or not pane.get("is_held"):
            continue
        command = (pane.get("terminal_command") or pane.get("pane_command") or "").strip()
        try:
            argv = shlex.split(command)
        except ValueError:
            continue
        if argv and Path(argv[0]).name == "fish" and argv[1:] == ["-lc", WORK_COMMANDS[name]]:
            action(session, "write", "--pane-id", "terminal_" + str(pane["id"]), "13")
            print("Resumed workspace:", name, flush=True)
    def workspace_ready():
        items = panes(session)
        for name in WORK_COMMANDS:
            terminals = [p for p in items if p.get("tab_name") == name and not p.get("is_plugin") and not p.get("is_floating")]
            if terminals and not any(not p.get("is_held") and not p.get("exited") for p in terminals):
                return False
        return True
    if not wait_for(workspace_ready, 15):
        raise RuntimeError("A workspace tab is still suspended: " + session)
    tabs = sorted(json.loads(action(session, "list-tabs", "--json")), key=lambda x: x["position"])
    names = [t["name"] for t in tabs]
    print("Restored tab order:", names, flush=True)
    if all(name in names for name in WORK_COMMANDS) and names[:2] != list(WORK_COMMANDS):
        raise RuntimeError("Workspace tab order differs from flowmo, zennotes")


def restore_apps():
    # One restoration process at a time; state is retained on any failed step.
    with (DATA / "restore-run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not STATE.exists():
            return
        state = json.loads(STATE.read_text())
        if state["boot"] == boot():
            print("No restart has occurred since preparation", flush=True)
            return
        if state.get("apps_restored") and not state.get("sessions"):
            print("Already restored", flush=True)
            return
        state["apps_restored"] = False
        write_state(state)
        errors = []
        try:
            chrome_ok = restore_chrome(state)
        except Exception as exc:
            chrome_ok = False
            errors.append("Chrome: " + str(exc))
        state["chrome_verified"] = chrome_ok
        write_state(state)
        assign_saved_names(state)
        pending = list(state.get("sessions", []))
        if not pending and state.get("ghostty") and not state.get("ghostty_verified"):
            pending = [restart_session_name()]
            state["sessions"] = pending.copy()
            write_state(state)
        for session in pending:
            try:
                launch_workspace(session)
                resume_commands(session)
                state["sessions"].remove(session)
                state["restored_sessions"] = list(dict.fromkeys(state.get("restored_sessions", []) + [session]))
                write_state(state)
            except Exception as exc:
                errors.append("Zellij " + session + ": " + str(exc))
        state["ghostty_verified"] = not state.get("sessions") and (
            not state.get("ghostty") or running("com.mitchellh.ghostty"))
        state["apps_restored"] = bool(chrome_ok and state["ghostty_verified"] and not errors)
        write_state(state)
        print("Restoration result:", state, flush=True)
        for error in errors:
            print("RESTORE FAILED:", error, flush=True)
        if errors or (not chrome_ok and "chrome_profiles" in state):
            raise RuntimeError("Restoration incomplete; pending state retained")


def claim_session():
    # Compatibility for a Fish shell which had loaded the old hook before installation.
    # Do not let it consume the pending session or compete with explicit restoration.
    return

# END verified safe-restart restoration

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
    preflight(focus=False)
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

