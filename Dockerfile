ARG BASE_IMAGE=python:3.13-slim
ARG NODE_IMAGE=node:alpine3.23
ARG RUNTIME_NODE_IMAGE=node:latest
FROM scratch AS plugin-repos
ADD --keep-git-dir=true https://github.com/sakulin2025/sbp-qq.git#main /sbp-qq/
ADD --keep-git-dir=true https://github.com/sakulin2025/sbp-mattermost.git#main /sbp-mattermost/
ADD --keep-git-dir=true https://github.com/sakulin2025/sbp-ssh_devices.git#main /sbp-ssh_devices/
ADD --keep-git-dir=true https://github.com/sakulin2025/sbp-qweather.git#main /sbp-qweather/
ADD --keep-git-dir=true https://github.com/sakulin2025/sbp-deepseek_balance.git#main /sbp-deepseek_balance/
ADD --keep-git-dir=true https://github.com/sakulin2025/sbp-alist_manage.git#main /sbp-alist_manage/
ADD --keep-git-dir=true https://github.com/sakulin2025/sbp-ha_control.git#main /sbp-ha_control/
ADD --keep-git-dir=true https://github.com/sakulin2025/sbp-minecraft_status.git#main /sbp-minecraft_status/
ADD --keep-git-dir=true https://github.com/sakulin2025/sbp-mimo_audio.git#main /sbp-mimo_audio/

FROM ${BASE_IMAGE} AS dependencies
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SAKUBOT_DATA=/data
WORKDIR /app
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources && apt-get -o Acquire::Retries=3 update && apt-get -o Acquire::Retries=3 install -y --no-install-recommends ca-certificates curl git jq ripgrep nodejs npm ffmpeg sqlite3 && rm -rf /var/lib/apt/lists/*
RUN apt-get -o Acquire::Retries=3 update && apt-get -o Acquire::Retries=3 install -y --no-install-recommends poppler-utils libreoffice-writer libreoffice-calc fonts-liberation fonts-noto-cjk fonts-wqy-zenhei && rm -rf /var/lib/apt/lists/*

FROM dependencies AS plugin-export
COPY scripts/bundle-plugins.py /bundle-plugins.py
RUN --mount=from=plugin-repos,target=/repos,ro python /bundle-plugins.py /repos /bundles https://github.com/sakulin2025 qq mattermost ssh_devices qweather deepseek_balance alist_manage ha_control minecraft_status mimo_audio

FROM ${NODE_IMAGE} AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
COPY sakubot/plugins/ /sakubot/plugins/
COPY sakubot/system/ /sakubot/system/
RUN npx vite build && node build-plugins.mjs
COPY --from=plugin-export /bundles /preinstalled
RUN node build-plugins.mjs /preinstalled

FROM ${RUNTIME_NODE_IMAGE} AS runtime_node

FROM dependencies AS runtime
COPY requirements.txt requirements.lock ./
RUN pip install --no-cache-dir -r requirements.txt -c requirements.lock
COPY extensions/requirements.txt extensions/requirements.lock ./extension-dependencies/
RUN pip install --no-cache-dir -r extension-dependencies/requirements.txt -c extension-dependencies/requirements.lock -c requirements.lock
COPY --from=runtime_node /usr/local/bin/node /usr/local/bin/node
COPY --from=runtime_node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -sf ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm && ln -sf ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
COPY frontend/package.json frontend/package-lock.json /app/plugin-sdk/
RUN --mount=type=bind,from=frontend,source=/root/.npm,target=/tmp/npm-source,ro \
    cp -a /tmp/npm-source /tmp/sakubot-npm && cd /app/plugin-sdk && \
    npm ci --cache /tmp/sakubot-npm --prefer-offline --fetch-retries=3 --fetch-timeout=120000 --no-audit --no-fund && \
    rm -rf /tmp/sakubot-npm
COPY frontend/build-page.mjs /app/plugin-sdk/
COPY frontend/src/ /app/plugin-sdk/src/
COPY docs/ /app/plugin-sdk/docs/
COPY requirements-qq.txt ./
RUN pip install --no-cache-dir -r requirements-qq.txt
COPY sakubot ./sakubot
COPY --from=frontend /frontend/dist/ ./sakubot/static/
COPY --from=frontend /sakubot/plugins/ ./sakubot/plugins/
COPY --from=frontend /sakubot/system/ ./sakubot/system/
COPY --from=frontend /preinstalled/ ./preinstalled/
RUN useradd --uid 1000 --create-home sakubot && mkdir /data && chown sakubot:sakubot /data
ENV USER=sakubot LOGNAME=sakubot
USER sakubot
EXPOSE 6190
CMD ["python", "-m", "sakubot"]
