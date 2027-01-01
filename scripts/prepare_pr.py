"""Select only draft files from a merged PR and freeze its approved content."""

import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path, PurePosixPath


def draft_pr_action(files: list[dict], labels: list[str]) -> tuple[str, str] | None:
    for entry in files:
        for name in (entry["filename"], entry.get("previous_filename", entry["filename"])):
            if (
                not re.fullmatch(r"drafts/.+\.md", name) or "\\" in name
                or ".." in PurePosixPath(name).parts
            ):
                return None
    if not files or all(entry["status"] == "removed" for entry in files):
        return None
    posting = set(labels) & {"approve-post", "post-tomorrow", "post-monday"}
    if len(posting) > 1:
        raise ValueError("Multiple posting labels found. Use at most one.")
    label = next(iter(posting), "")
    return ("queue", label) if label in {"post-tomorrow", "post-monday"} else ("publish-now", "")


def api(path: str, paginate: bool = False) -> dict | list:
    command = ["gh", "api", path]
    if paginate:
        command += ["--paginate", "--slurp"]
    return json.loads(subprocess.check_output(command))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", required=True, type=int)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    pr = api(f"repos/{args.repo}/pulls/{args.pr}")
    if not isinstance(pr, dict) or not pr.get("merged") or not pr.get("merge_commit_sha"):
        raise ValueError("Only merged PRs can be prepared for publishing")
    if pr["changed_files"] > 3000:
        raise ValueError("PR is too large to verify every changed file")
    pages = api(f"repos/{args.repo}/pulls/{args.pr}/files", paginate=True)
    if not isinstance(pages, list) or any(not isinstance(page, list) for page in pages):
        raise ValueError("Invalid paginated PR file response")
    files = [entry for page in pages for entry in page]
    if len(files) != pr["changed_files"]:
        raise ValueError("Unable to verify the complete PR file list")
    labels = [label["name"] for label in pr["labels"]]
    action = draft_pr_action(files, labels)
    outputs = {"safe": "true" if action else "false", "action": action[0] if action else "",
               "label": action[1] if action else "",
               "blocked": "true" if not action and set(labels) & {
                   "approve-post", "post-tomorrow", "post-monday",
               } else "false"}
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
            for key, value in outputs.items():
                stream.write(f"{key}={value}\n")
    print(json.dumps(outputs))
    if not action:
        print("No draft-only publishing action: code/mixed/deletion-only PRs never publish.")
        return
    if args.output_dir is None:
        return
    manifest = []
    for entry in files:
        if entry["status"] == "removed":
            continue
        name = entry["filename"]
        content = subprocess.check_output(["git", "show", f"{pr['merge_commit_sha']}:{name}"])
        target = args.output_dir.joinpath(*PurePosixPath(name).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        manifest.append({"draft_path": name, "snapshot_path": str(target),
                         "content_sha256": hashlib.sha256(content).hexdigest()})
    path = Path("data/approved-pr.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest), encoding="utf-8")
    print(f"Prepared {len(manifest)} immutable draft(s) from PR #{args.pr}.")


if __name__ == "__main__":
    main()
