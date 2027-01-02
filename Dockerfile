ARG BASE_IMAGE=python:3.13-slim
ARG NODE_IMAGE=node:alpine3.23
ARG RUNTIME_NODE_IMAGE=node:latest
FROM scratch AS wheel-cache

FROM scratch AS market-dist
ARG MARKET_REF=main
ADD https://raw.githubusercontent.com/sakulin2025/sakubot-marketplace/${MARKET_REF}/index.json /remote-index.json

FROM ${BASE_IMAGE} AS dependencies
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SAKUBOT_DATA=/data
WORKDIR /app
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources && apt-get -o Acquire::Retries=3 update && apt-get -o Acquire::Retries=3 install -y --no-install-recommends ca-certificates curl git jq ripgrep nodejs npm ffmpeg sqlite3 && rm -rf /var/lib/apt/lists/*
RUN apt-get -o Acquire::Retries=3 update && apt-get -o Acquire::Retries=3 install -y --no-install-recommends poppler-utils libreoffice-writer libreoffice-calc fonts-liberation fonts-noto-cjk fonts-wqy-zenhei && rm -rf /var/lib/apt/lists/*

FROM ${NODE_IMAGE} AS frontend-deps
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund

FROM frontend-deps AS frontend
COPY frontend/ ./
RUN npx vite build
COPY sakubot/plugins/ /sakubot/plugins/
COPY sakubot/system/ /sakubot/system/
RUN node build-plugins.mjs

FROM ${RUNTIME_NODE_IMAGE} AS runtime_node

FROM dependencies AS python-base
COPY requirements.txt requirements.lock ./
RUN pip install --no-cache-dir -r requirements.txt -c requirements.lock

FROM python-base AS plugin-export
COPY sakubot/ ./sakubot/
COPY scripts/bundle-plugins.py ./
RUN --mount=from=market-dist,target=/market,ro python bundle-plugins.py /market /bundles qq mattermost ssh_devices qweather deepseek_balance alist_manage ha_control mimo_audio
RUN set -eu; mkdir /wheel-inputs; cd /bundles; \
    for req in */requirements.txt; do \
      [ -f "$req" ] || continue; \
      mkdir -p "/wheel-inputs/${req%/*}"; cp "$req" "/wheel-inputs/$req"; \
      touch "/wheel-inputs/${req%/*}/__init__.py"; \
    done

FROM python-base AS plugin-wheels
COPY extensions/requirements.lock /app/plugin-constraints.txt
COPY sakubot/plugin_dependencies.py /app/plugin_dependencies.py
RUN --mount=from=plugin-export,source=/wheel-inputs,target=/bundles,ro \
    --mount=from=wheel-cache,target=/wheel-cache,ro \
    --mount=type=cache,target=/root/.cache/pip \
    python /app/plugin_dependencies.py /bundles /wheels /app/plugin-constraints.txt /wheel-cache

FROM python-base AS runtime-base
COPY --from=runtime_node /usr/local/bin/node /usr/local/bin/node
COPY --from=runtime_node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -sf ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm && ln -sf ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
COPY frontend/package.json frontend/package-lock.json /app/plugin-sdk/
RUN --mount=type=bind,from=frontend-deps,source=/root/.npm,target=/tmp/npm-source,ro \
    cp -a /tmp/npm-source /tmp/sakubot-npm && cd /app/plugin-sdk && \
    npm ci --cache /tmp/sakubot-npm --prefer-offline --fetch-retries=3 --fetch-timeout=120000 --no-audit --no-fund && \
    rm -rf /tmp/sakubot-npm
RUN useradd --uid 1000 --create-home sakubot && mkdir /data && chown sakubot:sakubot /data
COPY runtime-fingerprint.json /tmp/runtime-fingerprint.json
RUN python -c "import json, pathlib; d = json.loads(pathlib.Path('/tmp/runtime-fingerprint.json').read_text('utf-8')); pathlib.Path('/app/runtime-info.json').write_text(json.dumps({'schema_version': 1, 'runtime_version': d['runtime_version'], 'runtime_fingerprint': d['fingerprint']}, indent=2) + '\n', 'utf-8')" && rm -f /tmp/runtime-fingerprint.json && chmod 0444 /app/runtime-info.json
COPY frontend/build-page.mjs /app/plugin-sdk/
COPY frontend/src/ /app/plugin-sdk/src/
COPY docs/ /app/plugin-sdk/docs/
COPY sakubot ./sakubot
COPY --from=frontend /frontend/dist/ ./sakubot/static/
COPY --from=frontend /sakubot/plugins/ ./sakubot/plugins/
COPY --from=frontend /sakubot/system/ ./sakubot/system/
ENV SAKUBOT_IMAGE_BOOT=1 USER=sakubot LOGNAME=sakubot
USER sakubot
EXPOSE 6190
CMD ["python", "-m", "sakubot"]


FROM runtime-base AS development

FROM runtime-base AS release
COPY --from=plugin-wheels /wheels /app/plugin-wheels
COPY --from=plugin-export /bundles/ ./preinstalled/
