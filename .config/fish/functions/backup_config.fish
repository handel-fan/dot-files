
function __backup_config_snapshot
    set -l stage $argv[1]
    set -l dest $argv[2]
    set -l root $argv[3]

    echo "=== COPYING CONFIGURATION ==="
    echo "Destination: $dest"

    /usr/bin/rsync -rlpt --exclude="/iterm2/sockets" "$HOME/.config/" "$stage/.config/"; or return 1

    echo "=== VERIFYING CONFIGURATION ==="

    set -l differences (/usr/bin/rsync -rlcni --delete --exclude="/iterm2/sockets" "$HOME/.config/" "$stage/.config/")
    set -l rc $status

    if test $rc -ne 0; or test (count $differences) -gt 0
        printf "%s\n" $differences
        echo "ERROR: Configuration verification failed."
        return 1
    end

    echo "Configuration contents verified."

    echo "=== CREATING YADM SENTINELS ==="

    set -l head (yadm rev-parse HEAD); or return 1

    yadm log -3 --format="%H %s" "$head" > "$stage/yadm-sentinels.txt"; or return 1
    yadm bundle create "$stage/yadm.bundle" HEAD; or return 1
    yadm bundle verify "$stage/yadm.bundle"; or return 1

    set -l bundled_head (git bundle list-heads "$stage/yadm.bundle" HEAD | cut -d " " -f 1)

    test "$bundled_head" = "$head"; or return 1

    cat "$stage/yadm-sentinels.txt"

    echo "=== FINALIZING SNAPSHOT ==="

    date > "$stage/.verified"; or return 1
    test ! -e "$dest"; or return 1
    mv "$stage" "$dest"; or return 1

    echo "=== ENFORCING RETENTION ==="

    set -l snapshots

    for candidate in "$root"/*
        if test -d "$candidate"; and test -f "$candidate/.verified"; and test -d "$candidate/.config"
            if string match -rq "^[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{6}\$" -- (basename "$candidate")
                set -a snapshots "$candidate"
            end
        end
    end

    set snapshots (printf "%s\n" $snapshots | sort)

    while test (count $snapshots) -gt 3
        echo "Retiring oldest snapshot: $snapshots[1]"
        command rip "$snapshots[1]" </dev/null; or return 1
        test ! -e "$snapshots[1]"; or return 1
        set -e snapshots[1]
    end

    echo "=== RETAINED BACKUPS ==="
    printf "%s\n" $snapshots

    echo "=== BACKUP COMPLETE ==="
    du -sh "$dest"
end

function __backup_config_worker
    set -l root "$HOME/Dropbox/backups/config"
    set -l dest "$root/"(date +%Y-%m-%d_%H%M%S)
    set -l lock "$root/.backup-lock"

    test -d "$HOME/Dropbox"; or return 1
    mkdir -p "$root"; or return 1

    if not mkdir "$lock"
        echo "ERROR: Another backup may be running."
        return 1
    end

    set -l stage (mktemp -d "$root/.incomplete.XXXXXXXX")

    if test -z "$stage"
        rmdir "$lock"
        return 1
    end

    __backup_config_snapshot "$stage" "$dest" "$root"
    set -l rc $status

    rmdir "$lock"

    if test $rc -ne 0
        echo "ERROR: Backup failed."
        echo "Incomplete snapshot, if present: $stage"
    end

    return $rc
end

function backup_config --description "Back up config and retain three verified snapshots"
    __backup_config_worker 2>&1 | tee /dev/tty | pbcopy
    set -l results $pipestatus
    return $results[1]
end

