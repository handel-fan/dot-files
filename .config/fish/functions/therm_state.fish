function therm_state --description "Log room equipment settings"
    if contains -- --help $argv; or contains -- -h $argv
        man therm_state
        return
    end
    /opt/homebrew/bin/python3 -u "$HOME/.local/share/thermopro/thermopro.py" state $argv 2>&1 | tee /tmp/thermopro_state.txt
    set -l result $pipestatus[1]
    pbcopy < /tmp/thermopro_state.txt
    return $result
end
