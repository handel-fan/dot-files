function safe_restart
    set -l python "$HOME/.local/share/safe-restart/venv/bin/python"
    set -l script "$HOME/.config/safe-restart/restart.py"
    set -l log "$HOME/.local/share/safe-restart/restart.log"

    set -l mode prepare

    if contains -- --check $argv
        set mode check
    else if contains -- --startup-check $argv
        set mode startup-check
    end

    "$python" "$script" "$mode" 2>&1 | tee "$log"
    set -l rc $pipestatus[1]
    pbcopy < "$log"

    test "$rc" -eq 0; or return "$rc"

    if test "$mode" = prepare
        osascript -e "tell application \"System Events\" to restart"
    end
end
