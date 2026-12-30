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
    CATEGORY_SET,
    ValidationError,
    _clean_text,
    _safe_http_url,
    default_homepage_from_repo,
    github_owner_from_repo,
    inspect_remote_plugin,
    load_all_submissions,
    sanitize_tags,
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


def _fetch_github_repo_meta(slug: str) -> dict | None:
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
    except (urllib.error.URLError, ValueError, OSError):
        return None
    if not isinstance(payload, dict):
        return None
    stars = payload.get("stargazers_count")
    owner = payload.get("owner") if isinstance(payload.get("owner"), dict) else {}
    license_obj = payload.get("license") if isinstance(payload.get("license"), dict) else {}
    spdx = str(license_obj.get("spdx_id") or "").strip()
    if spdx.upper() in ("NOASSERTION", "NONE"):
        spdx = ""
    return {
        "stars": int(stars) if isinstance(stars, int) and stars >= 0 else 0,
        "description": _clean_text(payload.get("description"), 200),
        "homepage": _safe_http_url(payload.get("homepage")) or _safe_http_url(payload.get("html_url")),
        "owner_login": str(owner.get("login") or "").strip(),
        "owner_url": _safe_http_url(owner.get("html_url")),
        "license": _clean_text(spdx, 40),
        "topics": sanitize_tags(payload.get("topics")),
    }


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


def _default_author(repo_url: str) -> dict:
    owner = github_owner_from_repo(repo_url)
    if owner:
        return {"name": owner, "github": owner, "url": f"https://github.com/{owner}"}
    return {"name": "", "github": "", "url": ""}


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
        same_prior = (
            isinstance(prior, dict)
            and prior.get("repo") == entry["repo"]
            and (prior.get("commit") or prior.get("latest_commit")) == entry["commit"]
            and str(prior.get("subdir") or "") == entry["subdir"]
        )
        prior_author = prior.get("author") if same_prior and isinstance(prior.get("author"), dict) else None
        meta = {
            "name": str(prior.get("name") or entry["id"]) if same_prior else entry["id"],
            "summary": str(prior.get("summary") or "") if same_prior else "",
            "author": prior_author or _default_author(entry["repo"]),
            "homepage": str(prior.get("homepage") or default_homepage_from_repo(entry["repo"]))
            if same_prior else default_homepage_from_repo(entry["repo"]),
            "category": str(prior.get("category") or "other") if same_prior else "other",
            "tags": list(prior.get("tags") or []) if same_prior else [],
            "icon": str(prior.get("icon") or "plugins") if same_prior else "plugins",
            "license": str(prior.get("license") or "") if same_prior else "",
            "version": str(prior.get("version") or "") if same_prior else "",
            "requires_sakubot": str(prior.get("requires_sakubot") or "") if same_prior else "",
            "page_mode": str(prior.get("page_mode") or "none") if same_prior else "none",
            "dependencies": list(prior.get("dependencies") or []) if same_prior else [],
            "updated_at": str(prior.get("updated_at") or "") if same_prior else "",
            "stars": int(prior.get("stars") or 0) if same_prior else 0,
        }
        subdir = entry["subdir"]

        if not offline:
            try:
                info = inspect_remote_plugin(entry, allow_file_repo=allow_file_repo)
                meta["name"] = info["name"]
                meta["summary"] = info["summary"]
                meta["author"] = info["author"]
                meta["homepage"] = info["homepage"]
                meta["category"] = info["category"] or "other"
                meta["tags"] = info["tags"]
                meta["icon"] = info["icon"]
                meta["license"] = info["license"]
                meta["version"] = info["version"]
                meta["requires_sakubot"] = info["requires_sakubot"]
                meta["page_mode"] = info["page_mode"]
                meta["dependencies"] = info["dependencies"]
                meta["updated_at"] = info["updated_at"]
                subdir = info["resolved_subdir"]
            except ValidationError as exc:
                if strict or not same_prior:
                    raise ValidationError(f"{entry['id']}: {exc}") from None
                print(f"WARN: {entry['id']} 同步失败，保留上次快照：{exc}", file=sys.stderr)

            if fetch_stars:
                gh = _fetch_github_repo_meta(_github_repo_slug(entry["repo"]))
                if gh:
                    meta["stars"] = gh["stars"]
                    if not meta["summary"] and gh["description"]:
                        meta["summary"] = gh["description"]
                    if not meta["license"] and gh["license"]:
                        meta["license"] = gh["license"]
                    if not meta["tags"] and gh["topics"]:
                        meta["tags"] = gh["topics"]
                    if meta["category"] == "other" and gh["topics"]:
                        for topic in gh["topics"]:
                            if topic in CATEGORY_SET and topic != "other":
                                meta["category"] = topic
                                break
                    if not meta["author"].get("name") and gh["owner_login"]:
                        meta["author"] = {
                            "name": gh["owner_login"],
                            "github": gh["owner_login"],
                            "url": gh["owner_url"] or f"https://github.com/{gh['owner_login']}",
                        }
                    if not meta["homepage"] and gh["homepage"]:
                        meta["homepage"] = gh["homepage"]

        plugins.append({
            "id": entry["id"],
            "name": meta["name"],
            "summary": meta["summary"],
            "author": meta["author"],
            "repo": entry["repo"],
            "commit": entry["commit"],
            "ref": "",
            "subdir": subdir,
            "homepage": meta["homepage"],
            "category": meta["category"] if meta["category"] in CATEGORY_SET else "other",
            "tags": meta["tags"],
            "icon": meta["icon"] or "plugins",
            "license": meta["license"],
            "verified": entry["id"] in verified_set,
            "version": meta["version"],
            "requires_sakubot": meta["requires_sakubot"],
            "page_mode": meta["page_mode"],
            "dependencies": meta["dependencies"],
            "latest_commit": entry["commit"],
            "updated_at": meta["updated_at"],
            "stars": meta["stars"],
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


def _offline_signature(payload: dict) -> dict:
    return {
        "schema_version": payload.get("schema_version"),
        "registry": payload.get("registry"),
        "plugins": [
            {
                "id": item.get("id"),
                "repo": item.get("repo"),
                "commit": item.get("commit"),
                "latest_commit": item.get("latest_commit"),
                "subdir": item.get("subdir", ""),
                "verified": bool(item.get("verified")),
            }
            for item in (payload.get("plugins") or [])
            if isinstance(item, dict)
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build SakuBot marketplace index.json.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--offline", action="store_true", help="Build index without remote Git/GitHub queries.")
    parser.add_argument("--allow-file-repo", action="store_true", help="Allow file:// repos for local testing.")
    parser.add_argument("--no-stars", action="store_true", help="Skip GitHub repository metadata/stars API queries.")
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
            existing_path=output,
        )
    except ValidationError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.check:
        if not output.is_file():
            print(f"ERROR: {output} 不存在", file=sys.stderr)
            return 1
        current = json.loads(output.read_text(encoding="utf-8-sig"))
        mismatch = (
            _offline_signature(current) != _offline_signature(index_data)
            if args.offline
            else _strip_timestamp(current) != _strip_timestamp(index_data)
        )
        if mismatch:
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
