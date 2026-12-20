function safe_restart
    set -l python "$HOME/.local/share/safe-restart/venv/bin/python"
    set -l script "$HOME/.config/safe-restart/restart.py"
    set -l mode prepare

    if contains -- --check $argv
        set mode check
    else if contains -- --notification-test $argv
        set mode notification-test
    else if contains -- --startup-check $argv
        set mode startup-check
    end

    set -l stamp (date -u +%Y%m%dT%H%M%SZ)
    set -l log "$HOME/.config/safe-restart/logs/manual-$mode-$stamp.log"

    umask 077
    mkdir -p (dirname $log)
    chmod 700 (dirname $log)
    "$python" "$script" "$mode" 2>&1 | tee "$log"
    set -l rc $pipestatus[1]
    pbcopy < "$log"

    test "$rc" -eq 0; or return "$rc"

    if test "$mode" = prepare; and not contains -- --prepare-only $argv
        echo "In the macOS dialog, UNCHECK Reopen windows when logging back in, then Restart."
        /usr/bin/osascript -e 'tell application "loginwindow" to «event aevtrrst»' 
    end
end
