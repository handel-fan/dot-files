#!/opt/homebrew/bin/fish
# Read-only native macOS inventory for the safe restart handoff.
set -l cfg $HOME/.config
set -l data $HOME/.local/share/safe-restart
set -l agent $HOME/Library/LaunchAgents/local.safe-restart.plist
set -l stamp (date -u +%Y%m%dT%H%M%SZ)
set -l out $cfg/safe-restart/logs/host-preflight-$stamp.txt
umask 077
mkdir -p $cfg/safe-restart/logs
chmod 700 $cfg/safe-restart/logs
function say --inherit-variable out
    echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $argv" | tee -a $out
end
say 'Safe restart native preflight; read-only'
say "Host: (scutil --get ComputerName 2>/dev/null; or hostname)"
say "YADM executable: (command -v yadm; or echo unavailable)"
say "Python: (command -v python3; or echo unavailable)"
say "Safe restart venv executable: (test -x $HOME/.local/share/safe-restart/venv/bin/python; and echo present; or echo missing)"
say 'Current native YADM status:'
yadm status --short | tee -a $out
say 'Current runtime state:'
if test -f $data/state.json
    cat $data/state.json | tee -a $out
else
    say 'state.json missing'
end
for f in startup.log startup-error.log restart.log
    say "Existing $f (tail 80):"
    if test -f $data/$f
        tail -n 80 $data/$f | /usr/bin/perl -pe 's{https?://[^\s" ]+}{[URL]}g; s~(?i)(title\s*=\s*|"title"\s*:\s*)[^,}\n]*~${1}[redacted]~g' | tee -a $out
    else
        say 'missing'
    end
end
say 'LaunchAgent status:'
launchctl print gui/(id -u)/local.safe-restart 2>&1 | tee -a $out
say 'LaunchAgent disabled state:'
launchctl print-disabled gui/(id -u) 2>&1 | grep -F local.safe-restart | tee -a $out
say 'LaunchAgent plist validation:'
plutil -lint $agent 2>&1 | tee -a $out
say 'Current config source hashes:'
shasum -a 256 $cfg/fish/functions/safe_restart.fish $cfg/safe-restart/restart.py $agent | tee -a $out
say "Preflight saved: $out"
