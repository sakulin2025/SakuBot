#!/usr/bin/env python3
"""Aggregate plugins/*.json and verified.json into the static marketplace index.json."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from validate_submission import (  # noqa: E402
    ValidationError,
    inspect_remote_plugin,
    load_all_submissions,
    validate_registry_files,
)


def _github_repo_slug(repo_url: str) -> str:
    parsed = urlsplit(repo_url)
    if parsed.scheme.lower() != "https" or (parsed.hostname or "").lower() != "github.com":
        return ""
    parts = [part for part in parsed.path.strip("/").split("/") if part]
    if len(parts) < 2:
        return ""
    owner, repo = parts[0], parts[1]
    if repo.lower().endswith(".git"):
        repo = repo[:-4]
    return f"{owner}/{repo}" if owner and repo else ""


def _fetch_github_stars(slug: str) -> int | None:
    if not slug:
        return None
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "SakuBot-Marketplace-Builder/1.0",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"https://api.github.com/repos/{slug}", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            if resp.status != 200:
                return None
            payload = json.loads(resp.read().decode("utf-8"))
            stars = payload.get("stargazers_count")
            return int(stars) if isinstance(stars, int) and stars >= 0 else None
    except (urllib.error.URLError, ValueError, OSError):
        return None


def _load_existing_plugins(output_path: Path) -> dict[str, dict]:
    if not output_path.is_file():
        return {}
    try:
        data = json.loads(output_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    items = data.get("plugins") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return {}
    return {
        item["id"]: item
        for item in items
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }


def build_index(
    root: Path,
    *,
    offline: bool = False,
    allow_file_repo: bool = False,
    fetch_stars: bool = True,
    strict: bool = False,
    existing_path: Path | None = None,
) -> dict:
    registry, verified_ids = validate_registry_files(root)
    verified_set = set(verified_ids)
    submissions = load_all_submissions(root, allow_file_repo=allow_file_repo)
    existing = _load_existing_plugins(existing_path) if existing_path else {}

    plugins = []
    for entry in submissions:
        prior = existing.get(entry["id"], {})
        dynamic = {
            "version": str(prior.get("version") or ""),
            "requires_sakubot": str(prior.get("requires_sakubot") or ""),
            "page_mode": str(prior.get("page_mode") or "none"),
            "dependencies": list(prior.get("dependencies") or []),
            "latest_commit": str(prior.get("latest_commit") or ""),
            "updated_at": str(prior.get("updated_at") or ""),
            "stars": int(prior.get("stars") or 0),
        }
        ref = entry["ref"]
        subdir = entry["subdir"]

        if not offline:
            try:
                info = inspect_remote_plugin(entry, allow_file_repo=allow_file_repo)
                dynamic["version"] = info["version"]
                dynamic["requires_sakubot"] = info["requires_sakubot"]
                dynamic["page_mode"] = info["page_mode"]
                dynamic["dependencies"] = info["dependencies"]
                dynamic["latest_commit"] = info["latest_commit"]
                dynamic["updated_at"] = info["updated_at"]
                ref = info["resolved_ref"] or ref
                subdir = info["resolved_subdir"]
            except ValidationError as exc:
                if strict or not prior:
                    raise ValidationError(f"{entry['id']}: {exc}") from None
                print(f"WARN: {entry['id']} 同步失败，保留上次快照：{exc}", file=sys.stderr)
            if fetch_stars:
                stars = _fetch_github_stars(_github_repo_slug(entry["repo"]))
                if stars is not None:
                    dynamic["stars"] = stars

        plugins.append({
            "id": entry["id"],
            "name": entry["name"],
            "summary": entry["summary"],
            "author": entry["author"],
            "repo": entry["repo"],
            "ref": ref,
            "subdir": subdir,
            "homepage": entry["homepage"],
            "category": entry["category"],
            "tags": entry["tags"],
            "icon": entry["icon"],
            "license": entry["license"],
            "verified": entry["id"] in verified_set,
            **dynamic,
        })

    plugins.sort(key=lambda item: (not item["verified"], item["id"]))
    repo_slug = registry["repository"]
    branch = registry["branch"]
    return {
        "schema_version": 1,
        "registry": {
            "name": registry["name"],
            "repository": repo_slug,
            "branch": branch,
            "homepage": registry["homepage"],
            "submit_pr_url": f"https://github.com/{repo_slug}/new/{branch}/plugins",
        },
        "generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "plugins": plugins,
    }


def _strip_timestamp(payload: dict) -> dict:
    return {key: value for key, value in payload.items() if key != "generated_at"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build SakuBot marketplace index.json.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--offline", action="store_true", help="Build index without remote Git/GitHub queries.")
    parser.add_argument("--allow-file-repo", action="store_true", help="Allow file:// repos for local testing.")
    parser.add_argument("--no-stars", action="store_true", help="Skip GitHub stars API queries.")
    parser.add_argument("--strict", action="store_true", help="Fail if any plugin repository cannot be synced.")
    parser.add_argument("--check", action="store_true", help="Verify output matches existing index.json.")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    output = (args.output or (root / "index.json")).resolve()

    try:
        index_data = build_index(
            root,
            offline=args.offline,
            allow_file_repo=args.allow_file_repo,
            fetch_stars=not args.no_stars,
            strict=args.strict,
            existing_path=output if not args.offline else None,
        )
    except ValidationError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.check:
        if not output.is_file():
            print(f"ERROR: {output} 不存在", file=sys.stderr)
            return 1
        current = json.loads(output.read_text(encoding="utf-8-sig"))
        if _strip_timestamp(current) != _strip_timestamp(index_data):
            print("ERROR: index.json 与当前 plugins/*.json 不同步，请重新生成", file=sys.stderr)
            return 1
        print(f"OK: {output.name} 包含 {len(index_data['plugins'])} 个插件，与源清单一致")
        return 0

    if output.is_file():
        try:
            current = json.loads(output.read_text(encoding="utf-8-sig"))
            if _strip_timestamp(current) == _strip_timestamp(index_data):
                index_data["generated_at"] = current.get("generated_at", index_data["generated_at"])
        except (OSError, ValueError):
            pass

    output.write_text(json.dumps(index_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Generated {output} with {len(index_data['plugins'])} plugins.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
