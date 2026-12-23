# Mindcraft 公式の Dockerfile でビルドしたイメージ (BASE) に、
# root 以外のユーザー (node, uid 1000) で動かすための設定だけを足す。
ARG BASE
FROM ${BASE}

RUN mkdir -p /app/bots /app/sessions \
    && chown -R node:node /app/bots /app/sessions

USER node
