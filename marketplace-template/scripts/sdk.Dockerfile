FROM node:alpine3.23@sha256:cf38e1f3c28ac9d81cdc0c51d8220320b3b618780e44ef96a39f76f7dbfef023
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/src/ src/
COPY frontend/build-page.mjs ./
ENTRYPOINT ["node", "/frontend/build-page.mjs", "/web"]
