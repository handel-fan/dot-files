function terminal_reset --description 'Destroy all running Zellij sessions and rebuild terminal workspace'
    /opt/homebrew/bin/python3 "$HOME/.config/skhd/terminal-reset.py" reset
end
