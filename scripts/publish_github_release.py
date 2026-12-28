"""Publish reviewed assets through an explicitly verified numeric-ID draft."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

try:
    from .verify_release_assets import validate_release_assets
except ImportError:  # pragma: no cover - direct workflow execution
    from verify_release_assets import validate_release_assets


class PublicationError(Exception):
    def __init__(self, message: str, exit_code: int = 1) -> None:
        super().__init__(message)
        self.exit_code = exit_code


def gh(arguments: list[str]) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["gh", "api", *arguments], capture_output=True, check=False)


def api_json(arguments: list[str], *, retry_missing: bool = False) -> Any:
    for attempt in range(5 if retry_missing else 1):
        result = gh(arguments)
        if result.returncode == 0:
            try:
                return json.loads(result.stdout)
            except (ValueError, UnicodeDecodeError) as exc:
                raise PublicationError("GitHub readback is not valid JSON.") from exc
        detail = result.stderr.decode("utf-8", errors="replace")
        if retry_missing and "HTTP 404" in detail and attempt < 4:
            time.sleep((attempt + 1) * 2)
            continue
        raise PublicationError(detail or "GitHub request failed.", result.returncode)
    raise PublicationError("GitHub readback remained unavailable.")  # pragma: no cover


def positive_id(value: Any, label: str) -> int:
    if type(value) is not int or value <= 0:
        raise PublicationError(f"{label} is not a positive numeric identity.")
    return int(value)


def pages(arguments: list[str]) -> list[dict[str, Any]]:
    payload = api_json([*arguments, "--method", "GET", "--paginate", "--slurp", "--field", "per_page=100"])
    if not isinstance(payload, list) or any(not isinstance(page, list) for page in payload):
        raise PublicationError("GitHub paginated readback is malformed.")
    entries = [entry for page in payload for entry in page]
    if any(not isinstance(entry, dict) for entry in entries):
        raise PublicationError("GitHub readback contains a malformed record.")
    return entries


def tag_identity(repository: str, tag: str, commit: str) -> None:
    result = gh([f"repos/{repository}/commits/refs/tags/{tag}", "--jq", ".sha"])
    if result.returncode or result.stdout.decode().strip() != commit:
        raise PublicationError("Release tag no longer resolves to the reviewed source.", result.returncode or 1)


def release_record(repository: str, release_id: int, *, retry_missing: bool = False) -> dict[str, Any]:
    payload = api_json([f"repos/{repository}/releases/{release_id}"], retry_missing=retry_missing)
    if not isinstance(payload, dict) or payload.get("id") != release_id:
        raise PublicationError("Numeric release readback changed identity.")
    return payload


def verify_record(
    repository: str,
    release_id: int,
    expected: Path,
    version_file: Path,
    tag: str,
    commit: str,
    phase: Literal["draft", "published"],
    *,
    retry_missing: bool = False,
) -> dict[str, Any]:
    record = release_record(repository, release_id, retry_missing=retry_missing)
    if phase == "draft" and record.get("target_commitish") != commit:
        raise PublicationError("Draft target does not identify the reviewed full source commit.")
    assets = pages([f"repos/{repository}/releases/{release_id}/assets"])
    names = [asset.get("name") for asset in assets]
    expected_names = {path.name for path in expected.iterdir()}
    if (
        any(not isinstance(name, str) for name in names)
        or len(names) != len(set(names))
        or set(names) != expected_names
    ):
        raise PublicationError("Release asset inventory differs from the reviewed files; leaving it untouched.")
    record["assets"] = assets
    with tempfile.TemporaryDirectory(prefix="base-cli-release-readback-") as temporary:
        root = Path(temporary)
        downloaded = root / "assets"
        downloaded.mkdir()
        metadata = root / "release.json"
        metadata.write_text(json.dumps(record), encoding="utf-8")
        for asset in assets:
            asset_id = positive_id(asset.get("id"), "Release asset ID")
            response = gh(
                [f"repos/{repository}/releases/assets/{asset_id}", "--header", "Accept: application/octet-stream"]
            )
            if response.returncode:
                raise PublicationError(response.stderr.decode(errors="replace"), response.returncode)
            (downloaded / asset["name"]).write_bytes(response.stdout)
        tag_identity(repository, tag, commit)
        errors = validate_release_assets(
            expected,
            downloaded,
            metadata,
            version_file,
            tag=tag,
            source_commit=commit,
            resolved_tag_commit=commit,
            phase=phase,
            release_id=release_id,
        )
        if errors:
            raise PublicationError("; ".join(errors))
    return record


def asset_identity(assets: list[dict[str, Any]]) -> list[str]:
    return sorted(
        json.dumps({key: asset.get(key) for key in ("id", "name", "size", "state", "digest")}, sort_keys=True)
        for asset in assets
    )


def publish(repository: str, expected: Path, version_file: Path, tag: str, commit: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise PublicationError("Invalid repository identity.")
    if not re.fullmatch(r"[0-9a-f]{40}", commit) or tag != "v" + version_file.read_text().strip():
        raise PublicationError("Release source or tag identity is invalid.")
    entries = list(expected.iterdir())
    names = {path.name for path in entries}
    wheels = {name for name in names if name.endswith(".whl")}
    sdists = {name for name in names if name.endswith(".tar.gz")}
    if (
        any(not path.is_file() or path.is_symlink() for path in entries)
        or len(wheels) != 1
        or len(sdists) != 1
        or names != wheels | sdists | {"SHA256SUMS", "SBOM.spdx.json", "RELEASE-BOM-ROW.json"}
    ):
        raise PublicationError("Reviewed input must contain exactly the five regular release artifacts.")
    # Reuse the existing local input/source gate before any GitHub write.
    checked = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("validate_release_metadata.py")), str(expected)],
        env={**os.environ, "SOURCE_REVISION": commit},
        check=False,
    )
    if checked.returncode:
        raise PublicationError("Reviewed release metadata is invalid.", checked.returncode)
    tag_identity(repository, tag, commit)
    # The by-tag endpoint is not a reliable way to discover unpublished drafts.
    matches = [record for record in pages([f"repos/{repository}/releases"]) if record.get("tag_name") == tag]
    if len(matches) > 1:
        raise PublicationError("Multiple release records use this tag; refusing to choose one.")
    if matches:
        release_id = positive_id(matches[0].get("id"), "Release ID")
    else:
        tag_identity(repository, tag, commit)
        created = api_json(
            [
                f"repos/{repository}/releases",
                "--method",
                "POST",
                "--raw-field",
                f"tag_name={tag}",
                "--raw-field",
                f"target_commitish={commit}",
                "--raw-field",
                f"name={tag}",
                "--raw-field",
                f"body=Published distributions and release metadata for {tag}. See CHANGELOG.md for the reviewed release notes.",
                "--field",
                "draft=true",
                "--field",
                "prerelease=false",
            ]
        )
        if not isinstance(created, dict):
            raise PublicationError("Draft creation did not return a release record.")
        release_id = positive_id(created.get("id"), "Created draft ID")
        if (
            created.get("draft") is not True
            or created.get("tag_name") != tag
            or created.get("prerelease") is not False
            or created.get("immutable") is not False
            or created.get("target_commitish") != commit
            or created.get("assets") != []
        ):
            raise PublicationError("Creation did not return the intended unpublished draft.")
        # Upload only to this newly created numeric ID. Existing drafts are
        # never repaired, clobbered, or supplemented by this workflow.
        for asset in sorted(expected.iterdir()):
            if not asset.is_file() or asset.is_symlink():
                raise PublicationError("Reviewed artifacts must be regular files.")
            api_json(
                [
                    f"https://uploads.github.com/repos/{repository}/releases/{release_id}/assets?name={quote(asset.name, safe='')}",
                    "--method",
                    "POST",
                    "--header",
                    "Content-Type: application/octet-stream",
                    "--input",
                    str(asset),
                ]
            )
    record = release_record(repository, release_id, retry_missing=True)
    if type(record.get("draft")) is not bool:
        raise PublicationError("Release metadata has no valid draft state.")
    phase: Literal["draft", "published"] = "draft" if record["draft"] else "published"
    verified = verify_record(repository, release_id, expected, version_file, tag, commit, phase)
    if phase == "published":
        print(f"Existing immutable release {tag} is identical; leaving it unchanged.")
        return
    # Re-read source and draft identity immediately before publishing that ID.
    current = release_record(repository, release_id)
    if (
        current.get("draft") is not True
        or current.get("immutable") is not False
        or current.get("prerelease") is not False
        or current.get("tag_name") != tag
        or current.get("target_commitish") != commit
    ):
        raise PublicationError("Verified draft identity changed before publication.")
    current_assets = pages([f"repos/{repository}/releases/{release_id}/assets"])
    if asset_identity(current_assets) != asset_identity(verified["assets"]):
        raise PublicationError("Draft assets changed after byte verification; refusing to publish.")
    tag_identity(repository, tag, commit)
    result = gh([f"repos/{repository}/releases/{release_id}", "--method", "PATCH", "--field", "draft=false"])
    try:
        verify_record(repository, release_id, expected, version_file, tag, commit, "published", retry_missing=True)
    except PublicationError:
        if result.returncode:
            raise PublicationError("Publication failed; public readback also failed.", result.returncode) from None
        raise
    if result.returncode:
        raise PublicationError("Publication returned an error; refusing to hide it after readback.", result.returncode)
    print(f"Verified immutable release {tag} after draft verification and publication.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--artifacts-dir", type=Path, required=True)
    parser.add_argument("--version-file", type=Path, default=Path("VERSION"))
    parser.add_argument("--tag", required=True)
    parser.add_argument("--source-commit", required=True)
    args = parser.parse_args()
    try:
        publish(args.repo, args.artifacts_dir, args.version_file, args.tag, args.source_commit)
    except PublicationError as exc:
        print(f"GitHub release publication failed: {exc}", file=sys.stderr)
        raise SystemExit(exc.exit_code) from None


if __name__ == "__main__":
    main()
