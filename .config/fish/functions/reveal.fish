function reveal
    test (count $argv) -gt 0; or return 1

    osascript -e '
        on run argv
            set filesToReveal to {}
            repeat with p in argv
                set end of filesToReveal to (POSIX file (contents of p)) as alias
            end repeat
            tell application "Finder"
                reveal filesToReveal
                activate
            end tell
        end run
    ' (realpath -- $argv)
end
