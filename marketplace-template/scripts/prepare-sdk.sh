#!/bin/sh
set -eu
cd "$(dirname "$0")"
ref=$(python3 -c 'import json; print(json.load(open("sdk.json"))["commit"])')
version=$(python3 -c 'import json; print(json.load(open("sdk.json"))["version"])')
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
if [ -n "${SAKUBOT_SOURCE:-}" ]; then
  git -C "$SAKUBOT_SOURCE" archive "$ref" frontend | tar -xf - -C "$tmp"
else
  git init -q "$tmp"
  git -C "$tmp" fetch -q --depth=1 https://github.com/sakulin2025/sakubot.git "$ref"
  git -C "$tmp" checkout -q "$ref" -- frontend
fi
test "$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["version"])' "$tmp/frontend/package.json")" = "$version"
docker build -t "sakubot-page-sdk:$ref" -f sdk.Dockerfile "$tmp"
