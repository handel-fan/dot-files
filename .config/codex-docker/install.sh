#!/usr/bin/env bash
set -euo pipefail

dir="$(cd "$(dirname "$0")" && pwd -P)"

docker build \
    --build-arg HOST_UID="$(id -u)" \
    --build-arg HOST_GID="$(id -g)" \
    -t codex-local:latest "$dir"

mkdir -p "$HOME/.local/bin"
install -m 0755 "$dir/codex-docker" "$HOME/.local/bin/codex-docker"

echo "Installation complete."
