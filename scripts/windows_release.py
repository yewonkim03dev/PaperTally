from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path


INNO_SCRIPT = Path("installer/QuestionnaireTabulator.iss")


def release_tag() -> str:
    source = INNO_SCRIPT.read_text(encoding="utf-8-sig")
    version = re.search(r'(?m)^#define MyAppVersion "([0-9]+\.[0-9]+\.[0-9]+)"$', source)
    if version is None:
        raise ValueError("Set MyAppVersion in the Inno Setup script to a version such as 0.1.0.")
    return f"v{version.group(1)}"


def installer_path(tag: str | None = None) -> Path:
    version = (tag or release_tag()).removeprefix("v")
    return Path("release") / f"PaperTallySetup-{version}-x64.exe"


def installer_digest(installer: Path) -> str:
    with installer.open("rb") as binary:
        header = binary.read(64)
        if len(header) != 64 or not header.startswith(b"MZ"):
            raise ValueError(f"{installer} is not a Windows executable.")
        binary.seek(int.from_bytes(header[60:64], "little"))
        if binary.read(4) != b"PE\0\0":
            raise ValueError(f"{installer} has an invalid PE header.")
        binary.seek(0)
        return hashlib.file_digest(binary, "sha256").hexdigest()


def github_api(repository: str, path: str, *options: str):
    result = subprocess.check_output(
        ["gh", "api", f"repos/{repository}/{path}", *options], text=True,
    )
    return json.loads(result)


def tag_commit(repository: str, tag: str) -> str | None:
    refs = github_api(repository, f"git/matching-refs/tags/{tag}", "--paginate", "--slurp")
    ref = next((entry for page in refs for entry in page if entry["ref"] == f"refs/tags/{tag}"), None)
    if ref is None:
        return None
    target = ref["object"]
    while target["type"] == "tag":
        target = github_api(repository, f"git/tags/{target['sha']}")["object"]
    if target["type"] != "commit":
        raise ValueError(f"Tag {tag} does not point to a commit.")
    return target["sha"]


def existing_release(repository: str, tag: str):
    pages = github_api(repository, "releases?per_page=100", "--paginate", "--slurp")
    return next((release for page in pages for release in page if release["tag_name"] == tag), None)


def check_release(tag: str, sha: str, tagged: str | None, release: dict | None) -> None:
    if tagged is not None and tagged != sha:
        raise ValueError(f"{tag} already points to a different commit. Change MyAppVersion for the next release.")
    if release is None:
        return
    if release["draft"]:
        if release["target_commitish"] != sha or draft_marker(sha) not in (release["body"] or "").splitlines():
            raise ValueError(f"{tag} is reserved by a different draft release.")
        return
    uploaded = any(
        asset["name"] == installer_path(tag).name and asset["state"] == "uploaded" for asset in release["assets"]
    )
    if tagged != sha or not uploaded:
        raise ValueError(f"{tag} is already published without a matching commit and installer.")


def draft_marker(sha: str) -> str:
    return f"<!-- questionnaire-windows-release: {sha} -->"


def publish(repository: str, tag: str, sha: str, release: dict | None) -> None:
    installer = installer_path(tag)
    command = ["gh", "release"]
    repo = ["--repo", repository]
    if release is None:
        subprocess.run([
            *command, "create", tag, str(installer), *repo,
            "--target", sha, "--title", f"PaperTally {tag}", "--generate-notes",
            "--notes", draft_marker(sha), "--latest",
        ], check=True)
    elif release["draft"]:
        asset = next((asset for asset in release["assets"] if asset["name"] == installer.name), None)
        if asset is None or asset["state"] != "uploaded":
            replace_incomplete_upload = ["--clobber"] if asset is not None else []
            subprocess.run([
                *command, "upload", tag, str(installer), *repo, *replace_incomplete_upload,
            ], check=True)
        subprocess.run([
            *command, "edit", tag, *repo, "--target", sha, "--draft=false", "--latest",
        ], check=True)
    else:
        print(f"{tag} has already been published for this commit.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--installer-path", action="store_true")
    args = parser.parse_args()
    if args.installer_path:
        print(installer_path().as_posix())
        return
    repository = os.environ["GITHUB_REPOSITORY"]
    sha = os.environ["GITHUB_SHA"]
    checked_out = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    if os.environ.get("GITHUB_REF") != "refs/heads/main" or checked_out != sha:
        raise SystemExit("The deployment must use the triggering commit on main.")

    try:
        tag = release_tag()
        installer = installer_path(tag)
        digest = installer_digest(installer)
        release = existing_release(repository, tag)
        check_release(tag, sha, tag_commit(repository, tag), release)
        print(f"Validated {installer.name} for {tag} at {sha}. SHA-256: {digest}", flush=True)
        if args.publish:
            publish(repository, tag, sha, release)
            url = f"https://github.com/{repository}/releases/tag/{tag}"
            print(url)
            with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
                summary.write(f"[{tag} Windows installer]({url})\n")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
