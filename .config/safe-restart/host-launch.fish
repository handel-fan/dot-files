#!/opt/homebrew/bin/fish
# LaunchAgent bootstrap: create capture destination before starting Python.
set -l cfg $HOME/.config/safe-restart
set -l logs $cfg/logs
set -l data $HOME/.local/share/safe-restart
umask 077
mkdir -p $logs
chmod 700 $logs
for f in launchd-bootstrap.stdout.log launchd-bootstrap.stderr.log
    printf "" > $logs/$f
    chmod 600 $logs/$f
end
function stamp
    date -u '+%Y-%m-%dT%H:%M:%SZ'
end
set -l runid (sed -n 's/.*"run_id": "\([^"]*\)".*/\1/p' $data/state.json 2>/dev/null)
set -l prepared (sed -En 's/ *"prepared": *\(true\|false\).*/\1/p' $data/state.json 2>/dev/null)
set -l savedboot (sed -n 's/ *"boot": "\([^"]*\)".*/\1/p' $data/state.json 2>/dev/null)
set -l attempted (sed -n 's/ *"attempted_boot": "\([^"]*\)".*/\1/p' $data/state.json 2>/dev/null)
set -l currentboot (/usr/sbin/sysctl -n kern.bootsessionuuid 2>/dev/null)
# Ordinary logins and already-claimed runs must leave completed records untouched.
set -l skip_reason ''
if test "$prepared" != true
    set skip_reason 'snapshot is not prepared'
else if test -z "$runid"
    set skip_reason 'snapshot has no run ID'
else if test -z "$currentboot"
    set skip_reason 'current boot ID unavailable'
else if test "$savedboot" = "$currentboot"
    set skip_reason 'saved and current boot IDs match'
else if test -n "$attempted"
    set skip_reason 'this boot was already claimed'
end
if test -n "$skip_reason"
    echo "[$(stamp)] RESTORE SKIPPED: $skip_reason" >> $logs/launchd-bootstrap.stdout.log
    exit 0
end
set -l target $logs/$runid.log
touch $target
chmod 600 $target
echo "[$(stamp)] LAUNCHD ENTRY" >> $target
chmod 600 $target
set -l py $data/venv/bin/python
set -l script $cfg/restart.py
if not test -x $py
    echo "[$(stamp)] EARLY FAILURE: Python executable unavailable" >> $target
    exit 127
end
# Cap output per invocation and avoid duplicate launchd stdout/stderr destinations.
$py $script restore 2>&1 | /usr/bin/perl -pe 's{https?://[^\s" ]+}{[URL]}g; s~(?i)(title\s*=\s*|"title"\s*:\s*)[^,}\n]*~${1}[redacted]~g' | head -c 262144 >> $target
set -l rc $pipestatus[1]
echo "[$(stamp)] LAUNCHD EXIT status=$rc" >> $target
exit $rc
