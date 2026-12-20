#!/usr/bin/env python3
"""Destructive, repeatable terminal reset for the audited macOS desktop."""
import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import fcntl
import signal
import secrets
import traceback
from pathlib import Path

H = Path.home()
Z = '/opt/homebrew/bin/zellij'
Y = '/opt/homebrew/bin/yabai'
C = H / '.config'
R = H / '.local/state/zellij'
MAP = R / 'session-roles.json'
APP_TABS = ('flowmo', 'zennotes', 'kanban')
ENV = {k:v for k,v in os.environ.items() if k not in ('ZELLIJ', 'ZELLIJ_SESSION_NAME', 'ZELLIJ_PANE_ID')}
ENV['PATH'] = '/opt/homebrew/bin:' + ENV.get('PATH','')

def say(*a): print(*a, flush=True)
def run(*a, check=True, timeout=15):
    p = subprocess.run(a, text=True, capture_output=True, env=ENV, timeout=timeout, cwd=H)
    if check and p.returncode: raise RuntimeError(f'{a[0]} {a[1:]}: {p.stderr.strip() or p.stdout.strip()}')
    return p.stdout.strip() if check else p

def action(s,*a): return run(Z,'--session',s,'action',*a)
def tabs(s): return sorted(json.loads(action(s,'list-tabs','--json')),key=lambda t:t['position'])
def names(s): return [t['name'] for t in tabs(s)]
def clients(s):
    return re.findall(r'^\s*(\d+)\s+',action(s,'list-clients'),re.M)
def parse_active_inventory(raw):
    result = []
    for line in raw.splitlines():
        line = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", line).strip()
        if not line or line.lower().rstrip(".") == "no active zellij sessions found":
            continue
        # Zellij may emit a bare name or a name followed by age/status.
        # Only the explicit exited marker excludes an entry. Reject other
        # output rather than silently treating it as an empty inventory.
        match = re.fullmatch(r"([^\s]+)(?:\s+\[created[^\]]*\](?:\s+.*)?)?", line, re.I)
        if not match:
            raise RuntimeError("Unrecognized session inventory line: " + repr(line))
        if re.search(r"\(\s*EXITED\b", line, re.I):
            continue
        result.append(match.group(1))
    if len(result) != len(set(result)):
        raise RuntimeError("Duplicate session names in inventory: " + repr(result))
    return result

def active(verbose=False):
    p = run(Z, 'list-sessions', '--no-formatting', check=False)
    if verbose or p.returncode or not p.stdout.strip():
        say('Inventory command exit:', p.returncode)
        say('Raw inventory stdout:', repr(p.stdout))
        say('Raw inventory stderr:', repr(p.stderr))
        say('Calling shell session:', repr(os.environ.get('ZELLIJ_SESSION_NAME')))
        say('TMPDIR:', repr(ENV.get('TMPDIR')))
        say('ZELLIJ_SOCKET_DIR:', repr(ENV.get('ZELLIJ_SOCKET_DIR')))
    if p.returncode:
        msg = (p.stdout + '\n' + p.stderr).strip().lower().rstrip('.')
        if msg != 'no active zellij sessions found':
            raise RuntimeError('Session inventory query failed; no changes permitted')
        return []
    return parse_active_inventory(p.stdout)

def require_work(work, verbose=False):
    inventory = active(verbose=verbose)
    extras = sorted(set(inventory) - {work})
    if extras:
        raise SystemExit('ABORT: unexpected active sessions: ' + repr(extras) + '; no sessions terminated')
    if work not in inventory:
        raise SystemExit('ABORT: required work session ' + repr(work) + ' is not active; detected ' + repr(inventory) + '; no sessions terminated')
    return inventory
def wait(label,fn,seconds=12):
    end=time.monotonic()+seconds
    last=None
    while time.monotonic()<end:
        try:
            if fn(): say('PASS:',label); return
        except Exception as e: last=e
        time.sleep(.15)
    raise RuntimeError(f'{label}: timed out ({last})')
def once(s,old,new):
    if s.count(old)!=1: raise RuntimeError('Audited anchor missing or ambiguous: '+old[:110])
    return s.replace(old,new,1)
def atomic(path,text):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.'+path.name+'-',dir=path.parent)
    try:
        with os.fdopen(fd,'w') as f: f.write(text); f.flush(); os.fsync(f.fileno())
        if path.exists(): shutil.copymode(path,tmp)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

ROLE_SOURCE = '''import json
import os
import re
import tempfile
from pathlib import Path

ROLE_FILE = Path.home() / ".local/state/zellij/session-roles.json"

def validate_roles(data):
    if not isinstance(data, dict) or set(data) != {"work", "productivity"}:
        raise RuntimeError("Expected explicit work and productivity roles")
    if not all(isinstance(s,str) and re.fullmatch(r"[A-Za-z0-9_-]+",s) for s in data.values()):
        raise RuntimeError("Invalid persisted Zellij session name")
    return data

def read_roles(path=None):
    return validate_roles(json.loads((path or ROLE_FILE).read_text()))

def write_roles(data, path=None):
    validate_roles(data)
    path = path or ROLE_FILE
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,temp = tempfile.mkstemp(prefix=".session-roles-",dir=path.parent)
    try:
        with os.fdopen(fd,"w") as f:
            json.dump(data,f,indent=2); f.write("\\n"); f.flush(); os.fsync(f.fileno())
        os.replace(temp,path)
    finally:
        if os.path.exists(temp): os.unlink(temp)

def rename_roles(data,old,new):
    return validate_roles({k:new if v==old else v for k,v in data.items()})

def work_index(number,count):
    if not 1 <= number <= 9 or count < 1: raise ValueError("Invalid tab selection")
    return count-1 if number == 9 else number-1 if number <= count else None
'''

ROLE_SOURCE += '\n# A real terminal-input event is required to register the current client in\n# Zellij 0.45.1. Use Ghostty\'s targeted terminal API, never a global key event.\ndef switch_client(source,destination,*options,timeout=10):\n    import subprocess, time\n    z="/opt/homebrew/bin/zellij"\n    y="/opt/homebrew/bin/yabai"\n    if source==destination: return ""\n    env={k:v for k,v in os.environ.items() if k not in ("ZELLIJ","ZELLIJ_SESSION_NAME","ZELLIJ_PANE_ID")}\n    deadline=time.monotonic()+timeout\n    def cmd(*args):\n        left=deadline-time.monotonic()\n        if left<=0: raise RuntimeError("Switch deadline expired")\n        p=subprocess.run(args,capture_output=True,text=True,env=env,timeout=min(5,left))\n        if p.returncode: raise RuntimeError(p.stderr.strip() or p.stdout.strip() or repr(args))\n        return p.stdout.strip()\n    def clients(s):\n        return re.findall(r"^\\s*(\\d+)\\s+",cmd(z,"--session",s,"action","list-clients"),re.M)\n    def destination_ready():\n        try: return len(clients(destination))==1 and not clients(source)\n        except RuntimeError: return False\n    if len(clients(source))!=1: raise RuntimeError("Source must have one attached client: "+source)\n    ws=[w for w in json.loads(cmd(y,"-m","query","--windows")) if w.get("app")=="Ghostty" and (w.get("title")==source or w.get("title","").startswith(source+" |") or w.get("title","").startswith("Workspace: "+source))]\n    if len(ws)!=1: raise RuntimeError("Cannot uniquely locate managed Ghostty window: "+source)\n    title=ws[0]["title"]\n    script="""on run argv\n        tell application "Ghostty"\n            set matches to every window whose name is item 1 of argv\n            if (count of matches) is not 1 then error "Managed Ghostty window is ambiguous"\n            set w to item 1 of matches\n            if (count of terminals of w) is not 1 then error "Managed window must have exactly one terminal"\n            set t to focused terminal of selected tab of w\n            send key "f12" modifiers "control,shift" to t\n        end tell\n    end run"""\n    cmd("/usr/bin/osascript","-e",script,title)\n    # Input delivery and CLI handling are asynchronous. Retry only while the\n    # same source still owns the client; never blindly repeat a completed switch.\n    for attempt in range(3):\n        if destination_ready(): return ""\n        if len(clients(source))!=1: raise RuntimeError("Source client disappeared during switch")\n        time.sleep(.15)\n        cmd(z,"--session",source,"action","switch-session",destination,*options)\n        until=min(deadline,time.monotonic()+1.5)\n        while time.monotonic()<until:\n            if destination_ready(): return ""\n            time.sleep(.1)\n    raise RuntimeError("Native CLI session switch not verified: "+source+" -> "+destination)\n'

HELPER_HEAD = '''import subprocess
import json
import sys
import os
import time
import fcntl
import re
from pathlib import Path
from session_roles import read_roles, work_index, switch_client

HOME = Path.home()
Z = "/opt/homebrew/bin/zellij"
Y = "/opt/homebrew/bin/yabai"
APPS = ("flowmo", "zennotes", "kanban")

def run(*args):
    return subprocess.check_output(args,text=True,timeout=10).strip()

def action(session,*args):
    if args and args[0]=="switch-session":
        return switch_client(session,args[1],*args[2:])
    return run(Z,"--session",session,"action",*args)

def tabs(session):
    return action(session,"query-tab-names").splitlines()

def tab_objects(session):
    return sorted(json.loads(action(session,"list-tabs","--json")),key=lambda t:t["position"])

def client_ids(session):
    return re.findall(r"^\\s*(\\d+)\\s+",action(session,"list-clients"),re.M)

def windows():
    return [w for w in json.loads(run(Y,"-m","query","--windows")) if w["app"]=="Ghostty"]

def belongs(w,session):
    title=w.get("title","")
    return title==session or title.startswith(session+" |") or title=="Workspace: "+session or title.startswith("Workspace: "+session+" |")

def owner(roles):
    attached=[(s,client_ids(s)) for s in dict.fromkeys(roles.values())]
    live=[s for s,ids in attached if ids]
    if len(live)!=1 or sum(len(ids) for s,ids in attached)!=1:
        raise RuntimeError("Expected exactly one attached managed Zellij client: "+repr(attached))
    return live[0]

def await_switch(roles,destination):
    end=time.monotonic()+8
    while time.monotonic()<end:
        try:
            if owner(roles)==destination: return
        except (RuntimeError,subprocess.SubprocessError): pass
        time.sleep(.1)
    raise RuntimeError("Same-client session switch not verified: "+destination)

def focus_window(wid):
    items=[w for w in windows() if w["id"]==wid]
    if len(items)!=1: raise RuntimeError("Original Ghostty window disappeared")
    w=items[0]
    space=json.loads(run(Y,"-m","query","--spaces","--space"))
    if space["index"]!=w["space"]: run(Y,"-m","space","--focus",str(w["space"]))
    if not any(v["id"]==wid and v.get("has-focus") for v in windows()):
        run(Y,"-m","window","--focus",str(wid))

'''
HELPER_TAIL = '''
def route(target):
    roles=read_roles()
    current=owner(roles)
    matches=[w for w in windows() if belongs(w,current)]
    if len(matches)!=1: raise RuntimeError("Cannot uniquely identify managed Ghostty window for "+current)
    wid=matches[0]["id"]
    destination=roles["productivity" if target in APPS else "work"]
    if target in APPS and target not in tabs(destination): raise RuntimeError("Productivity tab missing: "+target)
    if target=="close-work":
        if current!=destination or not matches[0].get("has-focus"):
            raise RuntimeError("Alt+W only closes a tab in the focused managed work window")
        if len(tab_objects(destination))<=1:
            raise RuntimeError("Cannot close the last work tab")
    if current!=destination:
        action(current,"switch-session",destination)
        await_switch(roles,destination)
    if target=="scratch": target=allocate_scratch(destination)
    if target in APPS or target.startswith("scratch"):
        action(destination,"go-to-tab-name",target)
    elif target.startswith("tab-"):
        ts=[t for t in tab_objects(destination) if t["name"] not in APPS]
        index=work_index(int(target[4:]),len(ts)) if ts else None
        if index is not None: action(destination,"go-to-tab",str(ts[index]["position"]+1))
    elif target=="work": pass
    elif target=="new-work": action(destination,"new-tab")
    elif target=="close-work":
        if current!=destination: raise RuntimeError("Productivity tabs cannot be closed with Alt+W")
        if any(t.get("active") and t["name"] in APPS for t in tab_objects(destination)):
            raise RuntimeError("Productivity tabs cannot be closed with Alt+W")
        action(destination,"close-tab")
    else: raise RuntimeError("Unknown shortcut: "+target)
    focus_window(wid)
    print("Focused:",destination,target,flush=True)

def main():
    for k in ("ZELLIJ","ZELLIJ_SESSION_NAME","ZELLIJ_PANE_ID"): os.environ.pop(k,None)
    os.environ["PATH"]="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
    os.chdir(HOME)
    with (HOME/".config/skhd/workspace.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        route(sys.argv[1])

if __name__=="__main__": main()
'''

APP_LAYOUT = '''layout {
    default_tab_template {
        pane size=1 borderless=true { plugin location="zellij:tab-bar"; }
        children
    }
    tab name="flowmo" focus=true {
        pane command="/opt/homebrew/bin/fish" { args "-lc" "flowmo; exec fish"; }
    }
    tab name="zennotes" {
        pane command="/opt/homebrew/bin/fish" { args "-lc" "zn tui --vault ~/Dropbox/notes/keep; exec fish"; }
    }
    tab name="kanban" {
        pane command="/opt/homebrew/bin/fish" { args "-lc" "canban; exec fish"; }
    }
}
'''

RESTORE_NEW = '''def restore_role_workspace(state):
    # Restore the role-selected work session first; visit productivity with the
    # same client, then return to work. Do not attach a second Ghostty client.
    assign_saved_names(state)
    roles = validate_roles(state['session_roles'])
    work, apps_session = roles['work'], roles['productivity']
    warnings = launch_workspace(work, state.get('shell_cwds', {}).get(work, {}))
    if warnings:
        raise RuntimeError('Work restoration not verified: ' + repr(warnings))
    def verify_one(session):
        resume_commands(session)
        verify_tabs(session, state['expected_tabs'][session])
    verify_one(work)
    if apps_session != work:
        if apps_session in sessions():
            if connected(apps_session): raise RuntimeError('Productivity already has a client')
        else:
            repair_saved_layout(apps_session, state.get('shell_cwds', {}).get(apps_session, {}))
            if not (ZCACHE / apps_session / 'session-layout.kdl').is_file():
                raise RuntimeError('Missing productivity cache')
        action(work, 'switch-session', apps_session)
        if not wait_for(lambda: connected(apps_session) and not connected(work), 10):
            raise RuntimeError('Same-window switch to productivity failed')
        verify_one(apps_session)
        action(apps_session, 'switch-session', work)
        if not wait_for(lambda: connected(work) and not connected(apps_session), 10):
            raise RuntimeError('Same-window return to work failed')
        if apps_session not in sessions(): raise RuntimeError('Detached productivity session disappeared')
    state['restored_sessions'] = list(dict.fromkeys([work, apps_session]))
    state['sessions'] = []
    state['ghostty_verified'] = running(GHOST) and connected(work)
    if not state['ghostty_verified']: raise RuntimeError('Work client unavailable')
    write_roles(roles)
    write_state(state)
    # Focus work as soon as it is ready, rather than waiting for Chrome.
    focus_workspace(state)
    return []


def restored_roles_ready(state):
    roles = state.get('session_roles')
    if not roles: return all(connected(s) for s in state.get('restored_sessions', []))
    work, apps_session = roles['work'], roles['productivity']
    return connected(work) and (apps_session == work or (apps_session in sessions() and not connected(apps_session)))


'''

def patch_restart(s):
    s=once(s,'from pathlib import Path\n','from pathlib import Path\nsys.path.insert(0, str(Path.home() / ".config/skhd"))\nfrom session_roles import read_roles, write_roles, validate_roles, rename_roles, switch_client\n')
    s=once(s,'def action(session, *args):\n    return run("zellij", "--session", session, "action", *args)', 'def action(session, *args):\n    if args and args[0] == "switch-session":\n        return switch_client(session, args[1], *args[2:], timeout=bounded(10))\n    return run("zellij", "--session", session, "action", *args)')
    s=once(s,'    "zennotes": "zn tui --vault ~/Dropbox/notes/keep; exec fish",\n','    "zennotes": "zn tui --vault ~/Dropbox/notes/keep; exec fish",\n    "kanban": "canban; exec fish",\n')
    s=once(s,"    if len(active) > 1:\n        raise RuntimeError('Multiple Zellij sessions; single Ghostty restoration is ambiguous')",'''    roles = read_roles()
    if set(active) != set(roles.values()):
        raise RuntimeError('Active Zellij sessions differ from persisted roles; close or preserve extras before restart: ' + repr(active))
    if roles['work'] != roles['productivity']:
        if action(roles['productivity'], 'query-tab-names').splitlines() != list(WORK_COMMANDS):
            raise RuntimeError('Productivity tabs changed; restart blocked')
        if set(WORK_COMMANDS) & set(action(roles['work'], 'query-tab-names').splitlines()):
            raise RuntimeError('Productivity tabs found in work session; restart blocked')
    active = list(dict.fromkeys([roles['work'], roles['productivity']]))''')
    s=once(s,'"sessions": active, "apps_restored": False,','"sessions": active, "session_roles": roles, "apps_restored": False,')
    s=once(s,'        state["sessions"][state["sessions"].index(old)] = new\n','        state["sessions"][state["sessions"].index(old)] = new\n        if state.get("session_roles"):\n            state["session_roles"] = rename_roles(state["session_roles"], old, new)\n')
    s=once(s,'    session = restored[0]\n','    session = state.get("session_roles", {}).get("work", restored[0])\n')
    s=once(s,'(name == "zennotes" and basename == "zn" and not arg_text)):', '(name == "zennotes" and basename == "zn" and not arg_text) or\n                    (name == "kanban" and basename == "canban" and not arg_text)):')
    s=once(s,'names[:2] != list(WORK_COMMANDS)','names[:len(WORK_COMMANDS)] != list(WORK_COMMANDS)')
    # The old fallback opens a second Ghostty process; no longer permitted.
    s=once(s,"        warnings.append('Single-instance Ghostty launch unverified; using dedicated instance')\n        print(warnings[-1], flush=True)\n        run('/usr/bin/open', '-na', 'Ghostty', '--args', '-e', FISH, '-lc', cmd)\n        if not wait_for(lambda: connected(session), 60):\n            raise RuntimeError('Zellij did not acquire a client: ' + session)","        raise RuntimeError('Single-instance Ghostty launch unverified: ' + session)")
    s=once(s,'def restore_workspace(state):\n    warnings = []\n',RESTORE_NEW+'def restore_workspace(state):\n    if state.get("session_roles"):\n        return restore_role_workspace(state)\n    warnings = []\n')
    s=once(s,"and all(connected(session) for session in state.get('restored_sessions', []))","and restored_roles_ready(state)")
    compile(s,'restart.py','exec')
    return s

def patches():
    p=C/'skhd/focus-workspace.py'; old=p.read_text()
    start=old.index('def scratch_processes():'); end=old.index('\nif target == "scratch":',start)
    helper=HELPER_HEAD+old[start:end]+HELPER_TAIL
    compile(helper,str(p),'exec')
    sk=(C/'skhd/skhdrc').read_text()
    def binding(target): return '/opt/homebrew/bin/python3 "$HOME/.config/skhd/focus-workspace.py" '+target+' >> "$HOME/Library/Logs/skhd-workspace.log" 2>&1'
    sk,n=re.subn(r'(?m)^alt - g : .*focus-oldest-ghostty\.py.*$', 'alt - g : '+binding('work'),sk)
    if n!=1: raise RuntimeError('Alt+G anchor missing')
    if re.search(r'(?m)^(?:alt - k|ctrl - [1-9])\s*[:\[]',sk): raise RuntimeError('Existing proposed shortcut conflict')
    sk+='\n# Managed Zellij roles\nalt - k : '+binding('kanban')+'\n'
    for i in range(1,10): sk+=f'ctrl - {i} [\n    "Ghostty" : '+binding('tab-'+str(i))+'\n    * ~\n]\n'
    # Protect normal creation/closure in productivity. Alt+R remains native.
    for k,target in [('t','new-work'),('w','close-work')]:
        sk+=f'alt - {k} [\n    "Ghostty" : '+binding(target)+'\n    * ~\n]\n'
    z=(C/'zellij/config.kdl').read_text()
    z=once(z,'default_layout "startup-workspace"','default_layout "top-tabs"')
    z=once(z,'keybinds clear-defaults=true {','keybinds clear-defaults=true {\n    shared { bind "Ctrl Shift F12" { NoOp; } }')
    # Remove local conflicting number and application keys; global skhd owns them.
    z=re.sub(r'(?m)^\s*bind "Alt [1-9]" \{ GoToTab [1-9]; \}\n','\n',z)
    z=once(z,'        bind "Alt k" { MoveFocus "up"; }\n','')
    z=re.sub(r'(?m)^\s*bind "Alt [fz]" \{ (?:GoToTab [12]; SwitchToMode "normal";|ToggleFloatingPanes;) \}\n','\n',z)
    # Native Alt+t/w remain for remote use; skhd overrides in local Ghostty.
    viewer=(C/'skhd/show-shortcuts.py').read_text()
    viewer=once(viewer,'("scratch", "Scratch terminal")','("scratch", "Scratch terminal"),\n            ("kanban", "Canban"),\n            ("new-work", "New work tab"),\n            ("close-work", "Close work tab"),\n            ("work", "Work session")')
    viewer=once(viewer,'bold = "\\033[1m"','''for i in range(1,10):
    groups["APPLICATIONS & WORKSPACE"].append((f"Ctrl + {i}", "Last work tab" if i==9 else f"Work tab {i}"))
groups["APPLICATIONS & WORKSPACE"].extend([("Alt + T", "New work tab"),("Alt + W", "Close focused work tab")])

bold = "\\033[1m"''')
    # Ignore proc-map body lines (shown via explicit descriptions above).
    viewer=once(viewer,'if not line or line.startswith(("#", ".")) or ":" not in line:', 'if not line or line.startswith(("#", ".", \'"Ghostty"\')) or ":" not in line:')
    compile(viewer,'show-shortcuts.py','exec')
    launcher=(C/'skhd/launch-show-shortcuts.py').read_text()
    launcher=once(launcher,'from pathlib import Path\n','from pathlib import Path\nfrom session_roles import read_roles\n')
    launcher=once(launcher,'        sessions = run(ZELLIJ, "list-sessions", "--no-formatting")\n\n        matches = [\n            line.split()[0]\n            for line in sessions.splitlines()\n            if line.strip()\n            and "EXITED" not in line.upper()\n            and line.split()[0] in title\n        ]','        matches = [s for s in dict.fromkeys(read_roles().values())\n                   if title == s or title.startswith(s + " |") or title == "Workspace: " + s or title.startswith("Workspace: " + s + " |")]')
    compile(launcher,'launch-show-shortcuts.py','exec')
    return {C/'skhd/launch-show-shortcuts.py':launcher,p:helper,C/'skhd/session_roles.py':ROLE_SOURCE,C/'skhd/skhdrc':sk,C/'zellij/config.kdl':z,C/'zellij/layouts/productivity.kdl':APP_LAYOUT,C/'safe-restart/restart.py':patch_restart((C/'safe-restart/restart.py').read_text()),C/'skhd/show-shortcuts.py':viewer}


def self_test(changes):
    ns={}; exec(ROLE_SOURCE,ns)
    with tempfile.TemporaryDirectory() as d:
        p=Path(d)/'roles.json'; roles={'work':'abc','productivity':'def'}
        ns['write_roles'](roles,p); assert ns['read_roles'](p)==roles
        assert ns['rename_roles'](roles,'abc','xyz')=={'work':'xyz','productivity':'def'}
        assert ns['rename_roles']({'work':'abc','productivity':'abc'},'abc','xyz')=={'work':'xyz','productivity':'xyz'}
        assert ns['work_index'](9,12)==11 and ns['work_index'](3,2) is None and ns['work_index'](1,2)==0
        try: ns['validate_roles']({'work':'../bad','productivity':'x'})
        except RuntimeError: pass
        else: raise AssertionError('invalid roles accepted')
    # Execute only functions, without macOS calls, for deterministic routing tests.
    tree=ast.parse(changes[C/'skhd/focus-workspace.py'])
    functions={n.name:n for n in tree.body if isinstance(n,ast.FunctionDef)}
    mock={'read_roles':lambda:roles,'APPS':APP_TABS,'owner':lambda r:'abc','windows':lambda:[{'id':7,'title':'abc | ~'}], 'belongs':lambda w,s:w['title'].startswith(s+' |'), 'tabs':lambda s:list(APP_TABS), 'work_index':ns['work_index']}
    calls=[]
    mock.update(action=lambda *a:calls.append(a),await_switch=lambda *a:calls.append(('await',a[1])),focus_window=lambda x:calls.append(('focus',x)),allocate_scratch=lambda s:'scratch-2',tab_objects=lambda s:[{'name':'a','position':0},{'name':'b','position':1}])
    exec(compile(ast.Module(body=[functions['route']],type_ignores=[]),'route','exec'),mock)
    mock['route']('kanban'); assert calls==[('abc','switch-session','def'),('await','def'),('def','go-to-tab-name','kanban'),('focus',7)],calls
    calls.clear(); mock['route']('scratch'); assert calls==[('abc','go-to-tab-name','scratch-2'),('focus',7)],calls
    calls.clear(); mock['route']('tab-9'); assert calls==[('abc','go-to-tab','2'),('focus',7)],calls
    calls.clear(); mock['route']('tab-7'); assert calls==[('focus',7)],calls
    # Check restoration orchestration with a simulated single attached client.
    tree=ast.parse(changes[C/'safe-restart/restart.py']); fn={n.name:n for n in tree.body if isinstance(n,ast.FunctionDef)}
    client=['abc']; order=[]; persisted=[]
    mock={'assign_saved_names':lambda s:None,'validate_roles':ns['validate_roles'],'launch_workspace':lambda *a:[], 'resume_commands':lambda s:order.append(('resume',s)), 'verify_tabs':lambda s,t:order.append(('verify',s)), 'sessions':lambda:['abc','def'], 'connected':lambda s:client[0]==s, 'wait_for':lambda f,*a:f(), 'running':lambda x:True,'GHOST':'ghost','write_roles':lambda r:persisted.append(r.copy()),'write_state':lambda s:None,'focus_workspace':lambda s:order.append(('focus',s['session_roles']['work']))}
    def switch(s,verb,d):
        assert s==client[0] and verb=='switch-session'; client[0]=d; order.append(('switch',d))
    mock['action']=switch
    exec(compile(ast.Module(body=[fn['restore_role_workspace'],fn['restored_roles_ready']],type_ignores=[]),'restore','exec'),mock)
    state={'session_roles':roles.copy(),'expected_tabs':{'abc':['work'],'def':list(APP_TABS)},'sessions':['abc','def']}
    assert mock['restore_role_workspace'](state)==[] and mock['restored_roles_ready'](state)
    assert client==['abc'] and persisted==[roles] and state['sessions']==[]
    assert order==[('resume','abc'),('verify','abc'),('switch','def'),('resume','def'),('verify','def'),('switch','abc'),('focus','abc')],order
    say('PASS: atomic role file, rename, Ctrl+9, missing tab, routing, simulated one-client restoration')



FISH = '/opt/homebrew/bin/fish'
GHOST = '/Applications/Ghostty.app'
RESET = C/'skhd/terminal-reset.py'
FISH_FUNC = C/'fish/functions/terminal_reset.fish'
WORK_LAYOUT = C/'zellij/layouts/work-reset.kdl'
LOG = R/'terminal-reset.log'
LOCK = R/'terminal-reset.lock'
IGNORE = R/'.gitignore'
WORK_TEXT = 'layout {\n    default_tab_template {\n        pane size=1 borderless=true { plugin location="zellij:tab-bar"; }\n        children\n    }\n    tab name="scratch" focus=true { pane; }\n}\n'
FUNC_TEXT = 'function terminal_reset --description \'Destroy all running Zellij sessions and rebuild terminal workspace\'\n    /opt/homebrew/bin/python3 "$HOME/.config/skhd/terminal-reset.py" reset\nend\n'


def all_names():
    p=run(Z,'list-sessions','--no-formatting',check=False)
    if p.returncode and 'no active' not in (p.stdout+p.stderr).lower():
        raise RuntimeError('Cannot list sessions: '+p.stderr)
    return {line.split()[0] for line in p.stdout.splitlines() if '[Created' in line}


def choose_names():
    used=all_names()
    cache=H/'Library/Caches/org.Zellij-Contributors.Zellij/contract_version_1/session_info'
    if cache.exists(): used |= {p.name for p in cache.iterdir()}
    while True:
        suffix=secrets.token_hex(3)
        roles={'work':'w'+suffix,'productivity':'p'+suffix}
        if not set(roles.values()) & used: return roles


def ghost_pids():
    p=run('/usr/bin/pgrep','-ix','Ghostty',check=False)
    if p.returncode not in (0,1): raise RuntimeError('pgrep Ghostty failed')
    return [int(x) for x in p.stdout.split()]


def ghost_windows():
    return [w for w in json.loads(run(Y,'-m','query','--windows')) if w.get('app')=='Ghostty']


def wait_exact(label,fn,seconds=15):
    return wait(label,fn,seconds)


def kill_terminals():
    say('=== DESTRUCTIVE TERMINAL RESET ===')
    say('May take up to 15 seconds per session; all live Zellij panes and Ghostty windows will be terminated.')
    inventory=active(verbose=True)
    for name in inventory:
        say('Stopping session:',name)
        run(Z,'kill-session',name)
    wait_exact('no active Zellij sessions',lambda:not active(),12)
    for pid in ghost_pids():
        say('Stopping Ghostty PID:',pid)
        try: os.kill(pid,signal.SIGTERM)
        except ProcessLookupError: pass
    end=time.monotonic()+5
    while ghost_pids() and time.monotonic()<end: time.sleep(.1)
    for pid in ghost_pids():
        try: os.kill(pid,signal.SIGKILL)
        except ProcessLookupError: pass
    wait_exact('no Ghostty process',lambda:not ghost_pids(),10)
    if active(): raise RuntimeError('A Zellij session relaunched during reset')


def check_bindings(changes):
    # Validate on the Mac before killing any terminal. No config installed here.
    with tempfile.TemporaryDirectory(prefix='zcfg-',dir='/tmp') as d:
        cfg=Path(d)/'config.kdl'; cfg.write_text(changes[C/'zellij/config.kdl'])
        p=run(Z,'--config',str(cfg),'setup','--check',check=False,timeout=20)
        say(p.stdout); say(p.stderr)
        if p.returncode: raise RuntimeError('Zellij config validation failed')
    # Explicitly preserve excluded Apple Music binding byte-for-byte.
    p=C/'skhd/skhdrc'
    music=lambda x:re.findall(r'(?m)^alt - m : .*$',x)
    if music(p.read_text())!=music(changes[p]): raise RuntimeError('Unrelated shortcut was changed')


def prepare_changes():
    # Already installed: reuse the verified permanent files. Refuse a partial installation.
    role_file=C/'skhd/session_roles.py'
    if role_file.exists():
        required=[C/'zellij/layouts/productivity.kdl',WORK_LAYOUT,C/'skhd/focus-workspace.py',C/'safe-restart/restart.py',FISH_FUNC]
        if not all(p.is_file() for p in required): raise RuntimeError('Partial role installation; restore checkpoint first')
        if 'switch_client' not in role_file.read_text(): raise RuntimeError('Unexpected older role implementation')
        if 'Ctrl Shift F12' not in (C/'zellij/config.kdl').read_text(): raise RuntimeError('Reserved no-op binding missing')
        return {}
    # The old installer never reached mutation. Check its exact audited anchors and yadm baseline.
    run('yadm','merge-base','--is-ancestor','08ee339','HEAD')
    changes=patches()
    changes[WORK_LAYOUT]=WORK_TEXT
    old=IGNORE.read_text() if IGNORE.exists() else ''
    rules=['/session-roles.json','/.session-roles-*','/terminal-reset.log','/terminal-reset.lock','/terminal-reset-backups/']
    changes[IGNORE]=old.rstrip()+'\n'+'\n'.join(x for x in rules if x not in old.splitlines())+'\n'
    rel=[str(p.relative_to(H)) for p in changes if p not in (IGNORE,)]
    dirty=run('yadm','status','--porcelain','--untracked-files=all','--',*rel)
    if dirty: raise RuntimeError('Target paths have changed since checkpoint:\n'+dirty)
    self_test(changes)
    check_bindings(changes)
    return changes


def import_roles():
    sys.path.insert(0,str(C/'skhd'))
    import session_roles
    return session_roles


def reset_worker():
    say('=== RESET PREFLIGHT ===')
    say('Configuration validation may take up to 20 seconds; no terminal is closed until it passes.')
    changes=prepare_changes()
    if changes:
        backup=R/'terminal-reset-backups'/str(time.time_ns())
        for path in changes:
            if path.exists():
                target=backup/path.relative_to(H); target.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(path,target)
        say('Configuration backup:',backup)
    roles=choose_names()
    say('Fresh session names:',json.dumps(roles))
    # Use a new name for each role; never resurrect a previous cache.
    kill_terminals()
    originals={p:p.read_bytes() if p.exists() else None for p in changes}
    try:
        for p,s in changes.items(): atomic(p,s)
        # Invalidate stale role state until both sessions and routes are verified.
        MAP.unlink(missing_ok=True)
        say('=== START FRESH WORK CLIENT ===')
        say('May take up to 20 seconds for the new Ghostty window and work session.')
        # No -n: a fresh single app instance. Disable restoration for this launch
        # so previously saved native Ghostty windows do not reopen.
        run('/usr/bin/open','-a',GHOST,'--args','--window-save-state=never','-e',Z,'attach','--create',roles['work'],'options','--default-layout',str(WORK_LAYOUT))
        work=roles['work']; app=roles['productivity']
        wait_exact('fresh work client',lambda:active()==[work] and len(clients(work))==1 and names(work)==['scratch'],20)
        wait_exact('one Ghostty window',lambda:len(ghost_pids())==1 and len(ghost_windows())==1,12)
        wid=ghost_windows()[0]['id']
        before=[(p['id'],p.get('tab_name')) for p in json.loads(action(work,'list-panes','--json')) if not p.get('is_plugin')]
        mod=import_roles()
        say('=== NATIVE CLI SWITCH / PRODUCTIVITY CREATION ===')
        say('May take up to 10 seconds per switch; Ghostty may request Automation permission.')
        mod.switch_client(work,app,'--layout',str(C/'zellij/layouts/productivity.kdl'))
        wait_exact('three productivity tabs',lambda:names(app)==list(APP_TABS),15)
        mod.switch_client(app,work)
        assert before==[(p['id'],p.get('tab_name')) for p in json.loads(action(work,'list-panes','--json')) if not p.get('is_plugin')]
        assert len(ghost_pids())==1 and len(ghost_windows())==1 and ghost_windows()[0]['id']==wid
        assert set(active())==set(roles.values()) and len(clients(work))==1 and not clients(app)
        say('PASS: native CLI round trip, same window, work pane preserved, exactly one attached client')
        mod.write_roles(roles)
        run('yadm','check-ignore',str(MAP.relative_to(H)))
        run('/opt/homebrew/bin/skhd','--reload')
        say('=== LIVE ROUTING TESTS ===')
        say('Each shortcut helper can take up to 30 seconds; avoid typing until complete.')
        helper=C/'skhd/focus-workspace.py'
        for target,dest,tab in [('flowmo',app,'flowmo'),('zennotes',app,'zennotes'),('kanban',app,'kanban'),('tab-1',work,'scratch'),('tab-9',work,'scratch'),('scratch',work,'scratch')]:
            output=run(sys.executable,str(helper),target,timeout=30); say(output)
            wait_exact(target,lambda:len(clients(dest))==1 and [t['name'] for t in tabs(dest) if t.get('active')]==[tab],8)
        assert len(ghost_pids())==1 and len(ghost_windows())==1 and ghost_windows()[0]['id']==wid
        assert set(active())==set(roles.values()) and len(clients(work))==1 and not clients(app)
        w=ghost_windows()[0]
        if w['space']!=2: run(Y,'-m','window',str(wid),'--space','2')
        if json.loads(run(Y,'-m','query','--spaces','--space'))['index']!=2: run(Y,'-m','space','--focus','2')
        if not ghost_windows()[0].get('has-focus'): run(Y,'-m','window','--focus',str(wid))
        wait_exact('Desktop 2, work focused',lambda:any(w['id']==wid and w['space']==2 and w.get('has-focus') for w in ghost_windows()),10)
        say('=== RESET VERIFIED ===')
        say('Role map:',MAP, json.dumps(roles)); say('Permanent command: terminal_reset')
        say('Safe Restart patched; actual reboot and physical keyboard tests still required. No automatic commit or push.')
        say(run('yadm','status','--short','--untracked-files=all','--','.config/skhd','.config/zellij','.config/safe-restart','.config/fish/functions/terminal_reset.fish','.local/state/zellij/.gitignore'))
    except BaseException:
        # No restoration of old live terminal data is possible or intended.
        # Retain fresh sessions for diagnosis; avoid installing unverified shortcut logic.
        if changes:
            for p,data in originals.items():
                if data is None: p.unlink(missing_ok=True)
                else: atomic(p,data.decode())
            run('/opt/homebrew/bin/skhd','--reload',check=False)
            say('Configuration rolled back; fresh sessions, if created, left available for diagnostics.')
        MAP.unlink(missing_ok=True)
        say('Reset not verified. No valid role mapping published.')
        raise


def launch_worker(download=None):
    R.mkdir(parents=True,exist_ok=True)
    with LOCK.open('a') as lock:
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise RuntimeError('Terminal reset already running')
        if Path(__file__).resolve()!=RESET.resolve():
            if RESET.exists(): raise RuntimeError('Reset command already installed; invoke terminal_reset')
            atomic(RESET,Path(__file__).read_text())
        if not FISH_FUNC.exists(): atomic(FISH_FUNC,FUNC_TEXT)
        with LOG.open('w') as out:
            cmd=[sys.executable,'-u',str(RESET),'worker','--lock-fd',str(lock.fileno())]
            if download: cmd.extend(['--download',str(download)])
            proc=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=ENV,cwd=H,close_fds=True,pass_fds=(lock.fileno(),))
        say('Detached reset worker PID:',proc.pid)
        say('All terminal windows will close after preflight. The worker continues independently.')
        say('Full report will be copied to clipboard when worker exits:',LOG)


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('mode',choices=['reset','worker'],nargs='?',default='reset'); ap.add_argument('--download'); ap.add_argument('--lock-fd',type=int); args=ap.parse_args()
    if args.mode=='reset':
        launch_worker(Path(__file__).resolve() if Path(__file__).resolve()!=RESET.resolve() else None)
        return
    if args.lock_fd is None: ap.error('Worker must be launched by terminal_reset')
    rc=1
    with os.fdopen(args.lock_fd,'a') as lock:
        try:
            reset_worker(); rc=0
            if args.download:
                p=Path(args.download)
                if p.resolve()!=RESET.resolve(): p.unlink(missing_ok=True)
        except BaseException:
            traceback.print_exc()
            # If terminal shutdown succeeded but no new window appeared, provide
            # a plain recovery shell without touching any surviving session.
            try:
                if not ghost_windows() and not ghost_pids():
                    say('Opening plain recovery shell; desired state was not established.')
                    run('/usr/bin/open','-a',GHOST,'--args','--window-save-state=never','-e',FISH,'-l')
            except Exception as e: say('Recovery shell launch failed:',e)
        finally:
            say('RESET EXIT STATUS:',rc)
            sys.stdout.flush(); sys.stderr.flush()
            try:
                with LOG.open('rb') as f: subprocess.run(['/usr/bin/pbcopy'],stdin=f,timeout=5,check=True)
            except Exception as e: say('Clipboard capture failed:',e)
    raise SystemExit(rc)

if __name__=='__main__': main()
