function bp --description "Record blood pressure to Dropbox"
    set -l log (mktemp /tmp/ad-bp-run.XXXXXX)
    "$HOME/.local/share/ad-bp/venv/bin/python" -u \
        "$HOME/.local/share/ad-bp/bp.py" 2>&1 | tee "$log"
    set -l result $pipestatus[1]
    pbcopy < "$log"
    rm -f "$log"
    return $result
end
