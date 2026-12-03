function auditory_ecstasies
    cd "$DROPBOX_DIR/notes/music/auditory_ecstasies"; or return 1

    set -l year (date +%Y)
    set -l file (date +%Y/%Y_%m.md)

    mkdir -p "$year"; or return 1
    nvim "$file"
end
