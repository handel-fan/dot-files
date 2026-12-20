# Safe restart logs and host workflow

Managed cycle records live in `~/.config/safe-restart/logs/` with private permissions. A filename has a UTC timestamp and random run ID, for example `20261220T180000Z-a1b2c3d4.log`. Preparation writes and flushes the record before shutdown; login appends to the same record using the persisted run ID.

A record without `CYCLE COMPLETE` is pending or interrupted. It may contain preparation evidence but no completed login phase, or a claimed login that did not reach a terminal result. Such records are retained and do not count toward rotation. A claimed login that reaches success, partial failure, or the 60-second timeout gets `CYCLE COMPLETE`; only those owned records are rotated, newest three first. Ordinary logins, checks, blocked preparations, and canceled restarts do not rotate completed history.

The host scripts are read-only `host-preflight.fish`, then `host-finalize.fish` for validation and the explicit YADM commit. After the user completes the managed restart, run `host-postboot.fish` to compare state, logs, and LaunchAgent status. The scripts never initiate a restart.
