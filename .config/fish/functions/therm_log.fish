function therm_log --description "Capture ThermoPro photograph"
    if contains -- --help $argv; or contains -- -h $argv
        man therm_log
        return
    end
    /opt/homebrew/bin/python3 -u "$HOME/.local/share/thermopro/therm_capture.py" 2>&1 | tee /tmp/thermopro_capture.txt
    set -l result $pipestatus[1]
    if test $result -ne 0
        pbcopy < /tmp/thermopro_capture.txt
    end
    return $result
end
