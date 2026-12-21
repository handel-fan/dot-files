# Shared environment variables and directories.
# This file should be sourced before other Fish configuration files.

set -gx FISH_DIR "$HOME/.config/fish"
set -gx DROPBOX_DIR "$HOME/Dropbox"
set -gx LEET_DIR "$DROPBOX_DIR/notes/leetcode"
set -gx DL_DIR "$HOME/Downloads"

set -gx EDITOR nvim
set -gx RIPGREP_CONFIG_PATH "$HOME/.config/.ripgreprc"

set -gx ZATHURA_PLUGINS_DIR \
    "/opt/homebrew/Cellar/zathura-pdf-poppler/2026.02.03/lib/zathura"

set -gx HOUSE_DIR "$HOME/handelmac_house"
set -gx NOTES_DIR "$HOME/notes"

fish_add_path --global "$HOME/go/bin"
