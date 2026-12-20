#!/opt/homebrew/bin/fish
# Read-only post-reboot investigation. Does not prepare or launch any applications.
set -l cfg $HOME/.config
set -l data $HOME/.local/share/safe-restart
set -l logdir $cfg/safe-restart/logs
set -l stamp (date -u +%Y%m%dT%H%M%SZ)
set -l out $cfg/safe-restart/logs/host-postboot-$stamp.txt
umask 077
mkdir -p $cfg/safe-restart/logs
chmod 700 $cfg/safe-restart/logs
function say --inherit-variable out
    echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] $argv" | tee -a $out
end
say 'Safe restart postboot investigation; read-only'
say 'LaunchAgent status:'
launchctl print gui/(id -u)/local.safe-restart 2>&1 | tee -a $out
say 'LaunchAgent disabled state:'
launchctl print-disabled gui/(id -u) 2>&1 | grep -F local.safe-restart | tee -a $out
say 'Current boot session UUID:'
sysctl -n kern.bootsessionuuid | tee -a $out
say 'Runtime state comparison fields:'
if test -f $data/state.json
    python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(json.dumps({k:d.get(k) for k in ("run_id","prepared","boot","attempted_boot","startup_finished","apps_restored","restore_errors","restore_warnings","chrome_ready","chrome_verified","ghostty_verified","desktop_verified","focus_verified")},indent=2))' $data/state.json | tee -a $out
else
    say 'state.json missing'
end
say 'Newest managed restart records (all phases):'
if test -d $logdir
    for f in (ls -t $logdir/????????T??????Z-????????.log 2>/dev/null | head -n 3)
        say "--- $f ---"
        cat $f | tee -a $out
    end
else
    say 'Managed restart log directory missing'
end
say 'Legacy startup log tails:'
for f in startup.log startup-error.log restart.log
    if test -f $data/$f
        say "--- $f ---"
        tail -n 80 $data/$f | /usr/bin/perl -pe 's{https?://[^\s" ]+}{[URL]}g; s~(?i)(title\s*=\s*|"title"\s*:\s*)[^,}\n]*~${1}[redacted]~g' | tee -a $out
    end
end
say 'Current managed restart source history:'
yadm log -8 --oneline -- .config/fish/functions/safe_restart.fish .config/safe-restart/restart.py Library/LaunchAgents/local.safe-restart.plist | tee -a $out
say 'Postboot investigation complete. Compare final logged stage with the first absent state/result field.'
say "Report saved: $out"
