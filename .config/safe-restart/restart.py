import os
import sys
import re
import json
import time
import socket
import msgpack
import fcntl
import subprocess
import uuid
import datetime
import threading
from pathlib import Path

HOME = Path.home()
DATA = HOME / ".local/share/safe-restart"
STATE = DATA / "state.json"
STARTUP_SECONDS = 60.0
STARTUP_DEADLINE = None
LOG_DIR = HOME / ".config/safe-restart/logs"
ACTIVE_LOG_ID = None
LOG_LOCK = threading.RLock()

def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')

def event(message):
    message = re.sub(r'https?://[^\s"\']+', '[URL]', str(message))
    message = re.sub(r'(?i)(window title|"title"\s*[:=])[^,}\n]*', r'\1[redacted]', message)
    print(f'[{utc_now()}] {message}', flush=True)
    if ACTIVE_LOG_ID:
        path = LOG_DIR / (ACTIVE_LOG_ID + '.log')
        with LOG_LOCK:
            LOG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(LOG_DIR, 0o700)
            with path.open('a', encoding='utf-8') as out:
                os.chmod(path, 0o600)
                out.write(f'[{utc_now()}] {message}\n')
                out.flush()
                os.fsync(out.fileno())

def begin_run(run_id=None):
    global ACTIVE_LOG_ID
    ACTIVE_LOG_ID = run_id or (datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S') + 'Z-' + uuid.uuid4().hex[:8])
    LOG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(LOG_DIR, 0o700)
    event('RUN ' + ACTIVE_LOG_ID)

def finish_run():
    if not ACTIVE_LOG_ID:
        return
    event('CYCLE COMPLETE')
    records = []
    for path in LOG_DIR.glob('????????T??????Z-????????.log'):
        try:
            text = path.read_text(encoding='utf-8', errors='replace')
            if 'RUN ' + path.stem in text and 'CYCLE COMPLETE' in text:
                records.append(path)
        except OSError:
            continue
    records.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for old in records[3:]:
        old.unlink(missing_ok=True)

class StartupDeadline(RuntimeError):
    pass

def remaining():
    return float('inf') if STARTUP_DEADLINE is None else max(0.0, STARTUP_DEADLINE - time.monotonic())

def bounded(seconds):
    available = min(seconds, remaining())
    if available <= 0:
        raise StartupDeadline('Global 60-second startup deadline reached')
    return available

def poll_sleep(seconds):
    time.sleep(min(seconds, remaining()))

def retry_note(label, exc):
    print('RETRY:', label, str(exc), 'remaining:', round(remaining(), 1), flush=True)


def run(*args, check=True):
    result = subprocess.run(args, text=True, capture_output=True, check=False, timeout=bounded(30))
    if check and result.returncode:
        raise RuntimeError(f'{args[0]} exited {result.returncode}: {result.stderr.strip() or result.stdout.strip()}')
    return result.stdout.strip()

def boot():
    return run("/usr/sbin/sysctl", "-n", "kern.bootsessionuuid")

def apps():
    return run("/usr/bin/lsappinfo", "list")

def running(bundle):
    return any(x.casefold() == bundle.casefold()
               for x in re.findall(r'bundleID="([^"\n]+)"', apps()))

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



# BEGIN Ableton Live restart safety guard
ABLETON_INVENTORY_JS = r"""
ObjC.import('AppKit');
var apps = $.NSWorkspace.sharedWorkspace.runningApplications;
var result = [];
for (var i = 0; i < Number(apps.count); i++) {
    var app = apps.objectAtIndex(i);
    var bundle = '', name = '', path = '';
    try { bundle = ObjC.unwrap(app.bundleIdentifier) || ''; } catch (e) {}
    try { name = ObjC.unwrap(app.localizedName) || ''; } catch (e) {}
    try { path = ObjC.unwrap(app.bundleURL.lastPathComponent) || ''; } catch (e) {}
    result.push({bundle: bundle, name: name, path: path,
                 pid: Number(app.processIdentifier)});
}
JSON.stringify(result);
"""


def ableton_running():
    items = json.loads(run('/usr/bin/osascript', '-l', 'JavaScript', '-e', ABLETON_INVENTORY_JS))
    if not isinstance(items, list) or not any(str(a.get('bundle', '')).casefold() == 'com.apple.finder' for a in items):
        raise RuntimeError('Cannot verify Ableton Live: incomplete application inventory; restart blocked')
    def is_live(a):
        bundle = str(a.get('bundle', '')).casefold()
        name = str(a.get('name', ''))
        path = str(a.get('path', ''))
        # Match the main application, not Ableton background helpers.
        return bundle == 'com.ableton.live' or bool(
            re.fullmatch(r'Ableton Live(?:\s+\d+(?:\.\d+)*)?(?:\s+(?:Intro|Lite|Standard|Suite|Beta))?(?:\.app)?', path or name, re.I)
        )
    return [a for a in items if is_live(a)]


def focus_ableton(app):
    pid = int(app['pid'])
    # Focus an existing window, including one on another desktop, if Yabai can see it.
    try:
        windows = [w for w in all_windows() if w.get('pid') == pid and not w.get('is-minimized')]
        if windows:
            window = next((w for w in windows if w.get('has-focus')), windows[0])
            run(YABAI, '-m', 'window', '--focus', str(window['id']))
    except Exception as exc:
        print('Ableton window focus fallback:', exc, flush=True)
    # Address the running process by PID. Never launch or quit Ableton.
    verify = ('tell application "System Events" to return unix id of first application process whose frontmost is true')
    activate = ('tell application "System Events" to set frontmost of (first application process whose unix id is ' + str(pid) + ') to true')
    for attempt in range(4):
        if run('/usr/bin/osascript', '-e', verify).strip() == str(pid):
            return
        run('/usr/bin/osascript', '-e', activate)
        time.sleep(0.25)
    if run('/usr/bin/osascript', '-e', verify).strip() != str(pid):
        raise RuntimeError('Ableton did not become the foreground application')


def ableton_check(*, focus=False):
    found = ableton_running()
    if not found:
        return
    print('BLOCKED: Ableton Live is running: ' + ', '.join(str(a.get('name') or a.get('path') or a['bundle']) for a in found), flush=True)
    if focus:
        try:
            focus_ableton(found[0])
            print('Ableton Live focus verified', flush=True)
        except Exception as exc:
            print('Could not focus Ableton Live; restart remains blocked:', exc, flush=True)
    sys.exit(1)
# END Ableton Live restart safety guard


def cubase_check(*, focus=False):
    ableton_check(focus=focus)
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
        capture_output=True, text=True, timeout=bounded(15)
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


def check_nvim(active, *, focus=False, cleanup=False, shell_cwds=None):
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
            elif shell_cwds is not None:
                # The editor's cwd is not necessarily the parent shell's cwd.
                capture_editor_shell(key, pid, rows, live, shell_cwds)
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
    "canban": "/Users/handelmac/.cargo/bin/canban; exec fish",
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
    deadline = time.monotonic() + min(seconds, remaining())
    while time.monotonic() < deadline:
        try:
            if test():
                return True
        except StartupDeadline:
            return False
        except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
            if STARTUP_DEADLINE is not None:
                retry_note('readiness probe', exc)
        time.sleep(max(0, min(1, deadline - time.monotonic(), remaining())))
    return False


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
                               capture_output=True, text=True, timeout=bounded(15))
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
        for field in ('shell_cwds', 'expected_tabs'):
            values = state.get(field, {})
            if old in values:
                values[new] = values.pop(old)
        write_state(state)
        print("Saved session renamed after reboot:", old, "->", new, flush=True)

# END timestamped Zellij session names


# BEGIN desktop readiness coordination
GHOST = "com.mitchellh.ghostty"
CHROME = "com.google.chrome"
SCHEMA = 3
CHROME_APP_PREFIX = "com.google.chrome.app."
YABAI = "/opt/homebrew/bin/yabai"
WHITELIST = HOME / '.config/safe-restart/desktop-whitelist.json'
DEFAULT_WHITELIST = [GHOST, CHROME, 'com.sonarworks.soundid.reference.systemwide',
                     'com.robinlu.mac.Tooth-Fairy', 'net.briankendall.QuietYou']

def whitelist():
    values = json.loads(WHITELIST.read_text())
    if not isinstance(values, list) or not all(isinstance(v, str) and re.fullmatch(r'[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+', v) for v in values):
        raise RuntimeError('Invalid desktop whitelist: ' + str(WHITELIST))
    ids = {v.casefold(): v for v in values}
    if not {GHOST, CHROME} <= set(ids):
        raise RuntimeError('Ghostty and Chrome must remain in desktop whitelist')
    if any(k.startswith(CHROME_APP_PREFIX) for k in ids):
        raise RuntimeError('Chrome web app shims are not supported as independent startup applications')
    return list(ids.values())

INVENTORY_JS = r'''
ObjC.import('AppKit');
var all = $.NSWorkspace.sharedWorkspace.runningApplications;
var result = [];
for (var i = 0; i < Number(all.count); i++) {
    var app = all.objectAtIndex(i);
    var id = ObjC.unwrap(app.bundleIdentifier);
    if (typeof id === 'string' && id.length) {
        result.push({bundle: id, pid: Number(app.processIdentifier),
                     policy: Number(app.activationPolicy),
                     ready: Boolean(app.isFinishedLaunching)});
    }
}
JSON.stringify(result);
'''


def inventory():
    result = json.loads(run('/usr/bin/osascript', '-l', 'JavaScript', '-e', INVENTORY_JS))
    if not isinstance(result, list) or not any(a['bundle'].casefold() == 'com.apple.finder' and a['ready'] for a in result):
        raise RuntimeError('Incomplete GUI application inventory')
    return result




def capture_editor_shell(key, pid, rows, live, result):
    session, pane_id = key
    pane = live[key]
    name = pane['tab_name']
    if name in WORK_COMMANDS:
        return
    ancestor = rows[pid][1]
    seen = set()
    shell = None
    while ancestor in rows and ancestor > 1 and ancestor not in seen:
        seen.add(ancestor)
        row = rows[ancestor]
        basename = Path(row[3]).name.lstrip('-')
        if basename == 'zellij':
            break
        if basename == 'fish':
            shell = ancestor
        ancestor = row[1]
    else:
        raise RuntimeError('Cannot trace editor to Zellij server: ' + name)
    if shell is None:
        return  # standalone editor, not an ordinary Fish pane
    matches = [p for (s, _), p in live.items() if s == session and p['tab_name'] == name]
    if len(matches) != 1 or pane.get('is_floating'):
        raise RuntimeError('Cannot safely preserve editor parent shell in multi-pane tab: ' + name)
    data = run('/usr/sbin/lsof', '-a', '-p', str(shell), '-d', 'cwd', '-Fn')
    paths = [line[1:] for line in data.splitlines() if line.startswith('n/')]
    if len(paths) != 1 or not Path(paths[0]).is_dir():
        raise RuntimeError('Cannot determine parent Fish cwd: ' + name)
    by_tab = result.setdefault(session, {})
    if name in by_tab and by_tab[name] != paths[0]:
        raise RuntimeError('Conflicting parent shell directories: ' + name)
    by_tab[name] = paths[0]
    print('Preserving shell:', session, name, paths[0], flush=True)

def restore_shell_tabs(text, overrides):
    fixed = []
    for name, cwd in overrides.items():
        # Generated Zellij 0.45 layout, single normal terminal pane only.
        tab = re.compile(r'(?ms)^    tab name=' + re.escape(json.dumps(name)) + r'[^\n]*\{\n.*?^    \}')
        matches = list(tab.finditer(text))
        if len(matches) != 1:
            raise RuntimeError('Cannot uniquely identify saved shell tab: ' + name)
        block = matches[0].group(0)
        candidates = list(re.finditer(r'(?m)^        pane\b[^\n]*', block))
        terminals = [m for m in candidates if not re.match(r'^        pane\s+size=1\s+borderless=true\s*\{\s*$', m.group(0))]
        if len(terminals) != 1:
            raise RuntimeError('Cannot safely repair saved shell tab: ' + name)
        m = terminals[0]
        end = m.end()
        if m.group(0).rstrip().endswith('{'):
            close = re.search(r'(?m)^        \}', block[end:])
            if close is None:
                raise RuntimeError('Unterminated saved shell pane: ' + name)
            end += close.end()
        # Preserve scrollback contents if present, and focus. Use an ordinary shell pane.
        contents = re.search(r'\bcontents_file="(?:[^"\\]|\\.)*"', m.group(0))
        focus = ' focus=true' if re.search(r'\bfocus=true\b', m.group(0)) else ''
        line = '        pane cwd=' + json.dumps(cwd, ensure_ascii=False) + focus
        if contents:
            line += ' ' + contents.group(0)
        changed = block[:m.start()] + line + block[end:]
        text = text[:matches[0].start()] + changed + text[matches[0].end():]
        fixed.append(name + ': original Fish cwd restored')
    return text, fixed


def is_chrome_app(bundle):
    return bundle.casefold().startswith(CHROME_APP_PREFIX)


def quit_matching(predicate, reason):
    # Use actual case-preserved identifiers. Never force quit. One failed
    # application must not prevent checking or closing all the other exclusions.
    errors = []
    for bundle in sorted({a['bundle'] for a in inventory() if predicate(a['bundle'].casefold())}):
        try:
            if running(bundle):
                print('Quitting ' + reason + ':', bundle, flush=True)
                run('/usr/bin/osascript', '-e', 'tell application id ' + json.dumps(bundle) + ' to quit')
                if not wait_for(lambda: not running(bundle), 20):
                    raise RuntimeError('Application did not quit: ' + bundle)
        except Exception as exc:
            errors.append(bundle + ': ' + str(exc))
    remaining = [a['bundle'] for a in inventory() if predicate(a['bundle'].casefold())]
    if remaining:
        errors.append('Applications still running: ' + ', '.join(remaining))
    if errors:
        raise RuntimeError('; '.join(errors))


def app_plan(state):
    return [b for b in state['desktop_apps'] if b.casefold() not in {CHROME, GHOST, 'com.apple.finder'}]


def all_windows():
    return json.loads(run(YABAI, '-m', 'query', '--windows'))


def ready_app(bundle):
    return any(a['bundle'].casefold() == bundle.casefold() and a['ready'] for a in inventory())


def launch_allowed_app(bundle):
    # Native login items can race explicit open requests. Recheck actual readiness.
    deadline = time.monotonic() + min(60, remaining())
    launch_requested = False
    last = 'not observed'
    while time.monotonic() < deadline:
        try:
            if ready_app(bundle):
                print('Application ready:', bundle, flush=True)
                return True
            if not running(bundle) and not launch_requested:
                launch_requested = True
                event('APP LAUNCH REQUEST: ' + bundle)
                try:
                    run('/usr/bin/open', '-g', '-b', bundle)
                except Exception as exc:
                    event('APP LAUNCH COMMAND ERROR: ' + bundle + ': ' + str(exc))
            last = 'application not yet finished launching'
        except Exception as exc:
            last = str(exc)
            retry_note(bundle, exc)
        poll_sleep(1)
    event('APP READINESS TIMEOUT: ' + bundle + '; last observation: ' + last)
    raise RuntimeError('Application not ready: ' + bundle + '; last observation: ' + last)


def stable_desktop(state, seconds=60, quiet=3):
    required = {b.casefold() for b in state['desktop_apps']}
    deadline = time.monotonic() + min(seconds, remaining())
    last = None
    since = time.monotonic()
    detail = 'no inventory yet'
    while time.monotonic() < deadline:
        try:
            items = inventory()
            selected = [a for a in items if a['bundle'].casefold() in required]
            pids = {a['pid'] for a in selected}
            signature = (tuple(sorted((a['bundle'].casefold(), a['pid'], a['ready']) for a in selected)),
                         tuple(sorted((w['id'], w['pid'], w.get('space'), w.get('is-visible')) for w in all_windows() if w['pid'] in pids)))
            missing = required - {a['bundle'].casefold() for a in selected if a['ready']}
            detail = 'missing/unready: ' + ', '.join(sorted(missing))
            if missing or signature != last:
                since = time.monotonic()
                last = signature
            elif time.monotonic() - since >= quiet:
                print('Whitelisted desktop apps ready; quiet period passed', flush=True)
                return
        except Exception as exc:
            last = None
            detail = str(exc)
            retry_note('desktop settling', exc)
        poll_sleep(0.5)
    raise RuntimeError('Whitelisted desktop did not settle; ' + detail)

def verify_tabs(session, expected):
    actual = [t['name'] for t in sorted(json.loads(action(session, 'list-tabs', '--json')),
                                         key=lambda t: t['position'])]
    if actual != expected:
        raise RuntimeError('Restored tabs differ in ' + session + ': ' + repr(actual) + ' expected ' + repr(expected))


def focus_workspace(state):
    restored = state.get('restored_sessions', [])
    if not restored:
        raise RuntimeError('No verified Zellij workspace to focus')
    session = restored[0]
    deadline = time.monotonic() + min(60, remaining())
    consecutive = 0
    last_id = None
    detail = 'no window observed'
    while time.monotonic() < deadline:
        try:
            matches = [w for w in all_windows() if w['app'] == 'Ghostty' and session in w.get('title', '')]
            if len(matches) != 1:
                raise RuntimeError('Expected one Ghostty workspace window; found ' + str(len(matches)))
            w = matches[0]
            wid = w['id']
            if wid != last_id:
                consecutive = 0
                last_id = wid
            if w['space'] != 2:
                consecutive = 0
                run(YABAI, '-m', 'window', str(wid), '--space', '2')
            else:
                space = json.loads(run(YABAI, '-m', 'query', '--spaces', '--space'))
                if space['index'] != 2:
                    consecutive = 0
                    run(YABAI, '-m', 'space', '--focus', '2')
                current = json.loads(run(YABAI, '-m', 'query', '--windows', '--window'))
                if current['id'] == wid and current['space'] == 2 and current['has-focus']:
                    consecutive += 1
                    if consecutive >= 3:
                        print('Final Ghostty focus verified:', wid, flush=True)
                        return
                else:
                    consecutive = 0
                    run(YABAI, '-m', 'window', '--focus', str(wid))
            detail = 'window ' + str(wid) + ' not yet stably focused'
        except Exception as exc:
            consecutive = 0
            detail = str(exc)
            retry_note('Ghostty focus', exc)
        poll_sleep(0.5)
    raise RuntimeError('Could not verify final Ghostty focus: ' + detail)


def signal_startup(ok, warnings=None):
    sound = 'Glass' if ok else None
    title = ('Startup ready with warnings' if warnings else 'Startup complete') if ok else 'Startup finished with errors'
    message = ('OK - Workspace ready; Chrome contents not fully verified. See the safe restart log.' if warnings else 'OK - Workspace ready') if ok else 'Startup checks remain incomplete; see the safe restart log.'
    print('SIGNAL:', title, flush=True)
    from concurrent.futures import ThreadPoolExecutor
    commands = ([('/usr/bin/afplay', '/System/Library/Sounds/' + sound + '.aiff')] if sound else []) + [
                ('/usr/bin/osascript', '-e', 'display notification ' + json.dumps(message) + ' with title ' + json.dumps(title))]
    def emit(args):
        try:
            p = subprocess.run(args, capture_output=True, text=True, timeout=4)
            if p.returncode:
                raise RuntimeError(p.stderr.strip() or p.stdout.strip())
            event('NOTIFICATION COMMAND SUCCEEDED: ' + args[0])
        except Exception as exc:
            event('NOTIFICATION COMMAND FAILED: ' + args[0] + ': ' + str(exc))
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(emit, commands))
    event('Notification command results do not verify that a banner was visible')

# END desktop readiness coordination

def prepare():
    ableton_check(focus=True)
    compatibility_check()
    active = preflight(focus=True)
    if len(active) > 1:
        raise RuntimeError('Multiple Zellij sessions; single Ghostty restoration is ambiguous')
    previous = json.loads(STATE.read_text()) if STATE.exists() else {}
    current_boot = boot()
    desktop_apps = whitelist()
    chrome = running(CHROME)
    ghostty = True  # Always start the requested primary workspace after a managed restart.
    profiles, chrome_windows = capture_chrome() if chrome else ([], [])
    # If a previous preparation quit Chrome but the restart was canceled,
    # keep that snapshot instead of silently discarding it.
    if not chrome and previous.get("schema") == SCHEMA and previous.get("boot") == current_boot and previous.get("chrome"):
        if "chrome_profiles" not in previous or "chrome_window_signatures" not in previous:
            raise RuntimeError("Previous Chrome snapshot has no profile list; reopen Chrome before retrying")
        chrome = True
        profiles = previous["chrome_profiles"]
        chrome_windows = previous["chrome_window_signatures"]

    cubase_check(focus=True)
    shell_cwds = {}
    check_nvim(active, focus=True, cleanup=True, shell_cwds=shell_cwds)
    expected_tabs = {}
    for session in active:
        expected_tabs[session] = [t['name'] for t in sorted(
            json.loads(action(session, 'list-tabs', '--json')), key=lambda t: t['position'])]

    for session in active:
        print("Saving Zellij session:", session, flush=True)
        action(session, "save-session")
        # Validate the exact cached layout before reboot; do not edit the active cache.
        layout = (ZCACHE / session / 'session-layout.kdl').read_text()
        normalized, _ = normalize_layout_text(layout)
        restore_shell_tabs(normalized, shell_cwds.get(session, {}))

    run_id = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S') + 'Z-' + uuid.uuid4().hex[:8]
    state = {"schema": SCHEMA, "run_id": run_id, "prepared": False, "boot": current_boot, "chrome": True,
             "chrome_profiles": profiles, "chrome_window_signatures": chrome_windows,
             "ghostty": ghostty,
             "sessions": active, "apps_restored": False,
             "desktop_apps": desktop_apps, "shell_cwds": shell_cwds,
             "expected_tabs": expected_tabs, "desktop_verified": False}
    choose_restart_names(state)
    write_state(state)
    print("Saved restart state:", state, flush=True)
    begin_run(run_id)
    event('PREPARATION SNAPSHOT SAVED')
    # Gracefully stop Chrome and its running shims for Chrome session capture.
    # All other apps are handled by macOS shutdown; never quit unknown utilities.
    quit_matching(is_chrome_app, 'Chrome web app')
    if running("com.google.Chrome"):
        print("Quitting Chrome gracefully", flush=True)
        run("/usr/bin/osascript", "-e", 'tell application id "com.google.Chrome" to quit')
        if not wait_for(lambda: not running("com.google.Chrome"), 30):
            raise RuntimeError("Chrome did not quit")
    remaining = [a['bundle'] for a in inventory()
                 if a['bundle'].casefold() == CHROME or is_chrome_app(a['bundle'])]
    if remaining:
        raise RuntimeError('Apps relaunched during preparation; restart blocked: ' + ', '.join(remaining))
    state["prepared"] = True
    write_state(state)
    event('PREPARATION COMPLETE; awaiting native restart confirmation')
    print("READY TO RESTART - uncheck Reopen windows when logging back in in the native restart dialog", flush=True)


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
                       capture_output=True, text=True, timeout=bounded(15))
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
    if not isinstance(profile, dict) or not isinstance(profile.get("info_cache"), dict) or not isinstance(data.get("was", {}), dict):
        raise RuntimeError("Unsupported Chrome Local State schema")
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
    wanted = state.get('chrome_profiles', [])
    expected = state.get('chrome_window_signatures', [])
    if not running(CHROME):
        if expected:
            try:
                set_chrome_restart_flag(wanted)
            except Exception as exc:
                print('Chrome native flag unavailable; trying documented CLI:', exc, flush=True)
            try:
                run('/usr/bin/open', '-g', '-a', 'Google Chrome', '--args', '--restore-last-session')
            except Exception as exc:
                retry_note('Chrome open', exc)
        else:
            run('/usr/bin/open', '-g', '-a', 'Google Chrome')
    if not wait_for(lambda: ready_app(CHROME), 60):
        raise RuntimeError('Chrome failed to launch')
    if not expected:
        return {'ready': True, 'exact': None, 'warning': None}
    deadline = time.monotonic() + min(60, remaining())
    last = None
    detail = 'No readable Chrome window snapshot'
    while True:
        try:
            actual = chrome_window_signatures()
            active = chrome_profiles()
            missing, extra = chrome_window_difference(expected, actual)
            profile_ok = set(wanted) <= set(active)
            # Redirects change exact URL signatures; distinguish this from missing windows.
            want_counts = sorted((w[0] for w in expected), reverse=True)
            have_counts = sorted((w[0] for w in actual), reverse=True)
            structural = profile_ok and len(have_counts) >= len(want_counts) and all(h >= w for h,w in zip(have_counts,want_counts))
            detail = 'expected tab counts=' + repr(want_counts) + ' actual=' + repr(have_counts) + ' profiles=' + repr(active)
            print('Chrome readiness:', detail, 'exact missing:', missing, flush=True)
            if profile_ok and not missing:
                return {'ready': True, 'exact': True, 'warning': None}
            if structural and last == have_counts:
                return {'ready': True, 'exact': False, 'warning': 'Chrome window/tab counts restored; exact URL contents unverified'}
            last = have_counts if structural else None
        except Exception as exc:
            detail = str(exc)
            last = None
        if time.monotonic() >= deadline:
            return {'ready': False, 'exact': False, 'warning': 'Chrome window restoration incomplete or unverifiable: ' + detail}
        poll_sleep(2)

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


def repair_saved_layout(session, shell_cwds=None):
    if Path(session).name != session or session in (".", ".."):
        raise RuntimeError("Unexpected session name")
    path = ZCACHE / session / "session-layout.kdl"
    if not path.is_file():
        print("No cached layout at expected location:", path, flush=True)
        return
    before = path.read_text()
    after, fixed = normalize_layout_text(before)
    after, shell_notes = restore_shell_tabs(after, shell_cwds or {})
    fixed.extend(shell_notes)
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


def ghostty_new_window(command):
    # Ghostty 1.3+ public AppleScript interface. No simulated keystrokes or shell injection.
    script = r'''on run argv
        tell application "Ghostty"
            set cfg to new surface configuration
            set command of cfg to item 1 of argv
            set initial working directory of cfg to item 2 of argv
            set wait after command of cfg to false
            set win to new window with configuration cfg
        end tell
    end run'''
    run('/usr/bin/osascript', '-e', script, command, str(HOME))


def launch_workspace(session, shell_cwds=None):
    if connected(session):
        print("Zellij already attached:", session, flush=True)
        return []
    warnings = []
    if session not in sessions():
        try:
            repair_saved_layout(session, shell_cwds)
        except Exception as exc:
            # Never sacrifice the workspace because an optional layout repair failed.
            warnings.append('Layout repair failed: ' + str(exc))
    import shlex
    cmd = "exec " + shlex.join(["/usr/bin/env", "-u", "ZELLIJ", "-u", "ZELLIJ_SESSION_NAME", "-u", "ZELLIJ_PANE_ID", ZELLIJ, "attach", "--create", session])
    already_running = running(GHOST)
    try:
        if already_running:
            ghostty_new_window(shlex.join([FISH, '-lc', cmd]))
        else:
            run('/usr/bin/open', '-a', 'Ghostty', '--args', '-e', FISH, '-lc', cmd)
    except Exception as exc:
        print('Single-instance Ghostty launch failed:', exc, flush=True)
    ready = wait_for(lambda: connected(session), 12)
    if not ready:
        event('WORKSPACE READINESS TIMEOUT: ' + session + '; launch request was not repeated')
        raise RuntimeError('Zellij did not acquire a client: ' + session)
    print('Zellij client verified:', session, flush=True)
    return warnings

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
    if all(name in names for name in WORK_COMMANDS) and names[:len(WORK_COMMANDS)] != list(WORK_COMMANDS):
        raise RuntimeError("Workspace tab order differs from flowmo, zennotes, canban")


def restore_workspace(state):
    warnings = []
    try:
        assign_saved_names(state)
    except Exception as exc:
        warnings.append('Session naming: ' + str(exc))
    pending = list(state.get('sessions', []))
    if not pending:
        used = set(sessions()) | ({p.name for p in ZCACHE.iterdir()} if ZCACHE.exists() else set())
        base = restart_session_name()
        pending = [next(base + suffix for suffix in [''] + list('abcdefghijklmnopqrstuvwxyz') if base + suffix not in used)]
        state['sessions'] = pending.copy()
        write_state(state)
    for session in pending:
        try:
            warnings.extend(launch_workspace(session, state.get('shell_cwds', {}).get(session, {})))
            resume_commands(session)
            expected = state.get('expected_tabs', {}).get(session)
            if expected is not None:
                verify_tabs(session, expected)
                event('ZELLIJ TABS VERIFIED: ' + session)
            elif not set(WORK_COMMANDS) <= set(action(session, 'query-tab-names').splitlines()):
                raise RuntimeError('New workspace missing mandatory tabs')
            state['sessions'].remove(session)
            state['restored_sessions'] = list(dict.fromkeys(state.get('restored_sessions', []) + [session]))
            write_state(state)
        except Exception as exc:
            warnings.append('Zellij ' + session + ': ' + str(exc))
    state['ghostty_verified'] = bool(state.get('restored_sessions')) and not state.get('sessions') and running(GHOST)
    if not state['ghostty_verified']:
        warnings.append('Zellij workspace not fully verified')
    return warnings


def execute_independent(jobs):
    # All jobs are submitted before waiting for any one result. Each uses bounded
    # subprocess calls and polling. No worker awaits or starts another worker.
    from concurrent.futures import ThreadPoolExecutor, as_completed
    def execute(label, fn):
        print('START:', label, flush=True)
        try:
            result = fn()
            print('END:', label, flush=True)
            return result, None
        except Exception as exc:
            print('FAILED:', label, exc, flush=True)
            return None, label + ': ' + str(exc)
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        pending = {pool.submit(execute, name, fn): name for name, fn in jobs.items()}
        results = {}
        for f in as_completed(pending):
            name = pending[f]
            results[name] = f.result()
            print('WORKER RESULT:', name, repr(results[name]), flush=True)
        return results


def coordinate(state):
    errors, warnings = [], []
    jobs = {'Ghostty/Zellij': lambda: restore_workspace(state), 'Chrome': lambda: restore_chrome(state)}
    for bundle in app_plan(state):
        jobs[bundle] = lambda b=bundle: launch_allowed_app(b)
    results = execute_independent(jobs)
    for name, (_, error) in results.items():
        if error:
            errors.append(error)
    chrome, _ = results['Chrome']
    state['chrome_ready'] = bool(chrome and chrome['ready'])
    state['chrome_verified'] = bool(chrome and chrome['exact'] is True)
    state['chrome_exact_verified'] = chrome['exact'] if chrome else False
    event('CHROME VERIFICATION: ready=' + str(state['chrome_ready']) + '; exact=' + str(state['chrome_verified']))
    if chrome and chrome.get('warning'):
        (warnings if chrome['ready'] else errors).append(chrome['warning'])
    if not state['chrome_ready'] and not any(e.startswith('Chrome') for e in errors):
        errors.append('Chrome not ready')
    errors.extend(results['Ghostty/Zellij'][0] or [])
    if not state.get('ghostty_verified') and not any('Zellij' in e for e in errors):
        errors.append('Ghostty/Zellij not ready')
    # Never skip focus or the signal because another application failed.
    print('CHECK: Final workspace connection; remaining:', round(remaining(), 1), flush=True)
    try:
        def final_workspace_ready():
            return sum(a['bundle'].casefold() == GHOST for a in inventory()) == 1 and all(connected(session) for session in state.get('restored_sessions', []))
        if not wait_for(final_workspace_ready, 10):
            errors.append('Expected one Ghostty process and connected Zellij clients')
    except Exception as exc:
        errors.append('Final workspace verification: ' + str(exc))
    print('CHECK DONE: Final workspace connection', flush=True)
    print('CHECK: Desktop settling; remaining:', round(remaining(), 1), flush=True)
    try:
        stable_desktop(state)
        state['desktop_verified'] = True
    except Exception as exc:
        state['desktop_verified'] = False
        errors.append('Desktop settling: ' + str(exc))
    print('CHECK DONE: Desktop settling', flush=True)
    print('CHECK: Final Ghostty focus; remaining:', round(remaining(), 1), flush=True)
    try:
        focus_workspace(state)
        state['focus_verified'] = True
    except Exception as exc:
        state['focus_verified'] = False
        errors.append('Ghostty focus: ' + str(exc))
    print('CHECK DONE: Final Ghostty focus', flush=True)
    state['restore_errors'] = errors
    state['restore_warnings'] = warnings
    state['apps_restored'] = not errors
    state['startup_finished'] = True
    write_state(state)
    event('RESTORE RESULT: ' + ('success' if not errors else 'partial; errors=' + str(len(errors))))
    for item in errors:
        print('RESTORE FAILED:', item, flush=True)
    for item in warnings:
        print('RESTORE WARNING:', item, flush=True)
    if state.get('focus_verified'):
        event('DESKTOP FOCUS VERIFIED')
    return not errors, warnings


def restore_apps():
    with (DATA / 'restore-run.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not STATE.exists():
            return None
        state = json.loads(STATE.read_text())
        if state.get('schema') != SCHEMA:
            print('Old snapshot retained; use safe_restart for a fresh snapshot.', flush=True)
            return None
        current_boot = boot()
        if not state.get('prepared') or state['boot'] == current_boot or state.get('attempted_boot'):
            print('No pending managed restart; restore skipped', flush=True)
            return None
        state['attempted_boot'] = current_boot
        state['apps_restored'] = False
        write_state(state)
        begin_run(state.get('run_id'))
        event('BOOT COMPARISON: saved=' + state['boot'] + '; current=' + current_boot + '; different=true')
        event('LOGIN ENTRY; snapshot eligible; claim persisted')
        print('=== STARTUP', current_boot, '===', flush=True)
        print('Desktop whitelist:', state['desktop_apps'], flush=True)
        return coordinate(state)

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

def compatibility_check():
    # Probe the live interfaces rather than pinning software versions.
    print('macOS:', run('/usr/bin/sw_vers', '-productVersion'), flush=True)
    print('Zellij:', run(ZELLIJ, '--version'), flush=True)
    print('Yabai:', run(YABAI, '--version'), flush=True)
    inventory()
    all_windows()
    spaces = json.loads(run(YABAI, '-m', 'query', '--spaces'))
    if not any(space.get('index') == 2 for space in spaces):
        raise RuntimeError('Desktop 2 unavailable')
    for session in sessions():
        items = panes(session)
        tabs = json.loads(action(session, 'list-tabs', '--json'))
        if not isinstance(items, list) or not isinstance(tabs, list):
            raise RuntimeError('Zellij response schema changed')
    import plistlib
    for app in ('Ghostty', 'Google Chrome'):
        plist = Path('/Applications') / (app + '.app') / 'Contents/Info.plist'
        if plist.exists():
            print(app + ':', plistlib.loads(plist.read_bytes()).get('CFBundleShortVersionString'), flush=True)
    print('Live compatibility probes completed', flush=True)


def integration_test(marker):
    import shlex
    compatibility_check()
    if running(CHROME):
        profiles, windows = capture_chrome()
        print('Live Chrome query passed; profiles:', profiles, 'window count:', len(windows), flush=True)
    else:
        print('Chrome not running; live Chrome query skipped', flush=True)
    if not running(GHOST):
        raise RuntimeError('Open Ghostty before testing the existing-instance API')
    # Use a unique test name, never interact with a real workspace.
    name = str(time.time_ns())[-10:] + 't'
    if name in sessions() or (ZCACHE / name).exists():
        raise RuntimeError('Test session already exists; refusing to touch it')
    layout = Path(marker).with_suffix('.kdl')
    layout.write_text('layout {\n    pane\n}\n')
    before = sum(a['bundle'].casefold() == GHOST for a in inventory())
    if before != 1:
        raise RuntimeError('Expected one running Ghostty process before integration test; found ' + str(before))
    try:
        cmd = 'exec ' + shlex.join(['/usr/bin/env', '-u', 'ZELLIJ', '-u', 'ZELLIJ_SESSION_NAME', '-u', 'ZELLIJ_PANE_ID', ZELLIJ, 'attach', '--create', name, 'options', '--default-layout', str(layout)])
        from threading import Event
        chrome_waiting, workspace_connected = Event(), Event()
        def blocked_browser():
            chrome_waiting.set()
            if not workspace_connected.wait(40):
                raise RuntimeError('Zellij failed to connect while browser was blocked')
            return True
        def live_workspace():
            if not chrome_waiting.wait(5):
                raise RuntimeError('Browser worker did not start independently')
            ghostty_new_window(shlex.join([FISH, '-lc', cmd]))
            if not wait_for(lambda: connected(name), 25):
                raise RuntimeError('Temporary Zellij client did not connect through Ghostty AppleScript')
            after = sum(a['bundle'].casefold() == GHOST for a in inventory())
            if before != after or before != 1:
                raise RuntimeError('Single Ghostty process test failed: ' + str((before, after)))
            if not panes(name):
                raise RuntimeError('Temporary Zellij pane query failed')
            workspace_connected.set()
            return True
        results = execute_independent({'Blocked Chrome test': blocked_browser, 'Live Zellij test': live_workspace})
        if any(error or result is not True for result,error in results.values()):
            raise RuntimeError('Live execution independence failed: ' + repr(results))
        print('Real Zellij connected while simulated Chrome worker was blocked; one Ghostty process', flush=True)
    finally:
        if name in sessions():
            run(ZELLIJ, 'kill-session', name)
            if not wait_for(lambda: name not in sessions(), 10):
                raise RuntimeError('Could not stop temporary test session: ' + name)
        if (ZCACHE / name).exists():
            run(ZELLIJ, 'delete-session', name)
    run('/usr/bin/afplay', '/System/Library/Sounds/Glass.aiff')
    run('/usr/bin/afplay', '/System/Library/Sounds/Basso.aiff')
    run('/usr/bin/osascript', '-e', 'display notification "Both test sound commands completed" with title "Safe restart test"')
    print('Sound and notification commands returned successfully; actual audibility and banner visibility require user confirmation', flush=True)
    Path(marker).write_text('PASS\n')
    print('LaunchAgent integration probes passed', flush=True)


def main():
    mode = sys.argv[1]
    if mode == 'integration-test':
        integration_test(sys.argv[2])
        return
    if mode == 'compatibility-check':
        compatibility_check()
        return
    if mode == 'check':
        print('Desktop whitelist:', whitelist(), flush=True)
        compatibility_check()
        preflight(focus=False)
        return
    dispatch(mode)


def startup_failure_diagnostics():
    # Read-only, bounded, parallel, after error signal. No new app launches.
    from concurrent.futures import ThreadPoolExecutor
    commands = {
        'APPLICATIONS': ['/usr/bin/lsappinfo', 'list'],
        'WINDOWS': [YABAI, '-m', 'query', '--windows'],
        'SPACES': [YABAI, '-m', 'query', '--spaces'],
        'ZELLIJ': [ZELLIJ, 'list-sessions'],
        'POWER': ['/usr/bin/pmset', '-g', 'batt'],
        'LID': ['/usr/sbin/ioreg', '-r', '-k', 'AppleClamshellState', '-d', '0'],
    }
    def collect(item):
        label, args = item
        try:
            p = subprocess.run(args, capture_output=True, text=True, timeout=4)
            event('DIAGNOSTIC ' + label + ' exit=' + str(p.returncode) + ' output=' + (p.stdout + p.stderr)[:3000])
        except Exception as exc:
            event('DIAGNOSTIC ' + label + ' failed: ' + str(exc))
    with ThreadPoolExecutor(max_workers=len(commands)) as pool:
        list(pool.map(collect, commands.items()))


def supervised_restore(seconds=STARTUP_SECONDS, *, command=None, notify=signal_startup, diagnostics=startup_failure_diagnostics):
    import signal
    deadline = time.monotonic() + seconds
    env = dict(os.environ, SAFE_RESTART_DEADLINE=str(deadline))
    cmd = command or [sys.executable, str(Path(__file__).resolve()), 'restore-worker']
    # Separate process group: only this restoration worker and its CLI children
    # can be terminated at the deadline, never GUI apps opened by LaunchServices.
    try:
        initial = json.loads(STATE.read_text())
    except (OSError, ValueError):
        initial = {}
    started = time.monotonic()
    p = subprocess.Popen(cmd, env=env, start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    captured = []
    claimed_run = [False]
    def drain_worker():
        for line in p.stdout:
            line = line.rstrip('\n')
            if ' RUN ' in line:
                run_id = line.split(' RUN ', 1)[1].strip()
                if re.fullmatch(r'\d{8}T\d{6}Z-[0-9a-f]{8}', run_id):
                    global ACTIVE_LOG_ID
                    ACTIVE_LOG_ID = run_id
                    claimed_run[0] = True
            captured.append(line)
            if len(captured) > 4000:
                del captured[:1000]
            if ACTIVE_LOG_ID and ' RUN ' not in line:
                event('WORKER: ' + line[:2000])
            else:
                print(line, flush=True)
    reader = threading.Thread(target=drain_worker, daemon=True)
    reader.start()
    timed_out = False
    try:
        code = p.wait(timeout=max(0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        timed_out = True
        elapsed = round(time.monotonic() - started, 3)
        checks = [line for line in captured if line.startswith('CHECK DONE:')]
        expected_workers = {'Ghostty/Zellij', 'Chrome'}
        if initial.get('desktop_apps'):
            expected_workers.update(app_plan(initial))
        completed_workers = set()
        for line in captured:
            if line.startswith(('END:', 'FAILED:')):
                completed_workers.add(line.split(':', 1)[1].strip())
        outstanding = sorted(expected_workers - completed_workers)
        expected_checks = ['Final workspace connection', 'Desktop settling', 'Final Ghostty focus']
        done_checks = {line.split(':', 1)[1].strip() for line in checks}
        outstanding.extend(name for name in expected_checks if name not in done_checks)
        last = next((line for line in reversed(captured) if line.strip()), 'No worker output observed')
        completed = ' | '.join(checks) if checks else 'none'
        event(f'TIMEOUT: elapsed={elapsed}s; completed_checks={len(checks)}; completed={completed}; outstanding={", ".join(outstanding) or "none"}; last_observation={last[:1000]}')
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        code = 1
    event('STARTUP DISCOVERY ELAPSED: ' + str(round(time.monotonic() - (deadline - seconds), 3)) + ' seconds; exit status=' + str(code))
    if code == 3 and not timed_out:
        return 0  # no pending restart
    if timed_out:
        # A timeout is reported neutrally; it is not a completed failure notification.
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            event('TIMEOUT: worker termination not yet confirmed; state left untouched')
            return 1
        try:
            state = json.loads(STATE.read_text())
            if not state.get('attempted_boot') or state.get('attempted_boot') == initial.get('attempted_boot'):
                raise RuntimeError('No newly claimed snapshot; existing state left untouched')
            state['restore_errors'] = state.get('restore_errors', []) + ['Startup verification timed out after 60 seconds; see managed restart log']
            state['startup_finished'] = True
            state['apps_restored'] = False
            write_state(state)
        except Exception as exc:
            print('Deadline state logging failed:', exc, flush=True)
        event('TIMEOUT REPORT: startup verification did not finish within 60 seconds; no completion notification sent')
        reader.join(timeout=2)
        if claimed_run[0]:
            finish_run()
        return 1
    warnings = []
    try:
        warnings = json.loads(STATE.read_text()).get('restore_warnings', [])
    except Exception as exc:
        print('Could not read terminal restoration state:', exc, flush=True)
    notify(code == 0, warnings)
    if code != 0:
        diagnostics()
    if code != 3 and claimed_run[0]:
        finish_run()
    return 0 if code == 0 else 1


def dispatch(mode):
    global STARTUP_DEADLINE
    if mode == "prepare":
        prepare()
    elif mode == "restore":
        sys.exit(supervised_restore())
    elif mode == "restore-worker":
        STARTUP_DEADLINE = float(os.environ['SAFE_RESTART_DEADLINE'])
        result = restore_apps()
        sys.exit(3 if result is None else (0 if result[0] else 1))
    elif mode == "notification-test":
        run('/usr/bin/afplay', '/System/Library/Sounds/Glass.aiff')
        run('/usr/bin/osascript', '-e', 'display notification "Sound and notification test" with title "Safe restart test"')
        print('Notification test commands passed; confirm audible sound and visible notification.')
    elif mode == "inventory-check":
        items = inventory()
        print(json.dumps(items, indent=2))
    elif mode == "claim":
        claim_session()
    elif mode == "resume":
        resume_commands(sys.argv[2])
    elif mode == "startup-check":
        startup_check()



if __name__ == "__main__":
    main()
