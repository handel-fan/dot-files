#!/opt/homebrew/bin/fish
# Deploy validated safe restart files and commit only the explicit intended paths.
set -l cfg $HOME/.config
cd $HOME; or exit 2
set -l files .config/.gitignore .config/fish/functions/safe_restart.fish .config/safe-restart/restart.py .config/safe-restart/README.md .config/safe-restart/host-preflight.fish .config/safe-restart/host-finalize.fish .config/safe-restart/host-postboot.fish .config/safe-restart/host-launch.fish Library/LaunchAgents/local.safe-restart.plist
if not command -q yadm
    echo 'Run this script on the Mac where YADM is configured.' >&2
    exit 2
end
set -l initial_status (yadm status --short)
printf '%s\n' 'Existing YADM status:' $initial_status
for f in $files
    if not yadm diff --cached --quiet -- $f
        echo "Target has pre-existing staged changes: $f" >&2
        exit 3
    end
end
mkdir -p $cfg/safe-restart/logs
chmod 700 $cfg/safe-restart/logs
chmod 755 $cfg/safe-restart/host-preflight.fish $cfg/safe-restart/host-finalize.fish $cfg/safe-restart/host-postboot.fish $cfg/safe-restart/host-launch.fish
set -l ignored (yadm check-ignore -v .config/safe-restart/logs/probe.log)
if test $status -ne 0; or not string match -q '*:/safe-restart/logs/*' "$ignored"
    echo 'Scoped log ignore rule did not validate; refusing commit.' >&2
    exit 4
end
if test (count (yadm ls-files -- .config/safe-restart/logs/)) -gt 0
    echo 'Tracked safe restart log files exist; refusing to proceed.' >&2
    yadm ls-files -- .config/safe-restart/logs/
    exit 4
end
plutil -lint $HOME/Library/LaunchAgents/local.safe-restart.plist; or exit 5
python3 -c 'import ast,pathlib,sys; ast.parse(pathlib.Path(sys.argv[1]).read_text())' $cfg/safe-restart/restart.py; or exit 5
fish -n $cfg/safe-restart/host-preflight.fish $cfg/safe-restart/host-finalize.fish $cfg/safe-restart/host-postboot.fish $cfg/safe-restart/host-launch.fish $cfg/fish/functions/safe_restart.fish; or exit 5
# Show worktree changes before staging; unrelated staged paths are left intact.
set -l staged_before (yadm diff --cached --name-only)
yadm diff -- $files
yadm add -- $files; or exit 6
set -l changed (yadm diff --cached --name-only)
for path in $changed
    if not contains -- $path $staged_before; and not contains -- $path $files
        echo "Unexpected newly staged path: $path" >&2
        exit 6
    end
end
yadm diff --cached --check -- $files; or exit 6
yadm diff --cached -- $files
yadm commit --only -m 'Log the last three managed restarts and report timeouts quietly' -- $files; or exit 8
yadm show --stat -1
yadm status --short
