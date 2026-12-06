function __safe_restart_restore --on-event fish_prompt
    functions -e __safe_restart_restore
    status is-interactive; or return
    set -q ZELLIJ_SESSION_NAME; and return
    test "$TERM_PROGRAM" = ghostty; or return

    set -l python "$HOME/.local/share/safe-restart/venv/bin/python"
    set -l script "$HOME/.config/safe-restart/restart.py"
    set -l session ("$python" "$script" claim)

    if test -n "$session"
        "$python" "$script" resume "$session" >> "$HOME/.local/share/safe-restart/restore.log" 2>&1 &
        disown
        zellij attach "$session"
    end
end
