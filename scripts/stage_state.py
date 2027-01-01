"""Stage only persistent pipeline state, even when data is gitignored."""

import subprocess
from pathlib import Path

STATE_FILES = (
    "seen.json",
    "published.json",
    "features.json",
    "known_repos.json",
    "pending-posts.json",
    "token_refreshed_at.txt",
    "refresh-requests.json",
)


def stage_state_files() -> None:
    subprocess.run(["git", "reset", "--", "data/"], check=True)
    for name in STATE_FILES:
        path = Path("data") / name
        if path.is_file():
            subprocess.run(["git", "add", "--force", "--", str(path)], check=True)


if __name__ == "__main__":
    stage_state_files()
