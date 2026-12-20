FROM node:22-bookworm-slim

ARG HOST_UID=1000
ARG HOST_GID=1000

RUN apt-get update && apt-get install -y --no-install-recommends \
    bash fish git curl ca-certificates openssh-client \
    ripgrep fd-find jq tree neovim \
    python3 python3-venv build-essential \
    shellcheck less file unzip \
    && rm -rf /var/lib/apt/lists/*

RUN ln -s /usr/bin/fdfind /usr/local/bin/fd
RUN npm install -g @openai/codex

RUN (getent group "$HOST_GID" >/dev/null || \
     groupadd -g "$HOST_GID" codex-host) \
    && usermod -u "$HOST_UID" -g "$HOST_GID" node \
    && mkdir -p /home/node/.codex /workspace \
    && printf "cli_auth_credentials_store = \"file\"\n" \
       > /home/node/.codex/config.toml \
    && chown -R "$HOST_UID:$HOST_GID" /home/node

ENV HOME=/home/node
ENV CODEX_HOME=/home/node/.codex

USER node
WORKDIR /workspace

ENTRYPOINT ["codex"]
