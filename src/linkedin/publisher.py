"""One duplicate-safe publishing path for immediate and scheduled posts."""

import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

import frontmatter
import requests

from src import StateStore, _file_lock
from src.drafts.presentation import create_post_image
from src.linkedin.client import LinkedInClient, image_commentary

logger = logging.getLogger(__name__)


def checkpoint_history() -> None:
    """Persist the reservation before a non-idempotent API call on Actions."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    subprocess.run(["git", "config", "user.name", "github-actions[bot]"], check=True)
    subprocess.run(["git", "config", "user.email", "github-actions[bot]@users.noreply.github.com"], check=True)
    subprocess.run([sys.executable, "scripts/stage_state.py"], check=True)
    result = subprocess.run(["git", "diff", "--cached", "--quiet"], check=False)
    if result.returncode == 1:
        subprocess.run(["git", "commit", "-m", "state: checkpoint publishing history"], check=True)
    elif result.returncode != 0:
        raise RuntimeError("Unable to inspect publishing state changes")
    subprocess.run(["git", "push", "origin", "HEAD:refs/heads/state", "--force"], check=True)


def request_fresh_draft(store: StateStore, draft_id: str, body: str, metadata: dict) -> None:
    path = store.data_dir / "refresh-requests.json"
    with _file_lock(path):
        requests = json.loads(path.read_text()) if path.exists() else {}
        if not isinstance(requests, dict):
            raise ValueError("Invalid fresh-draft request history")
        if draft_id not in requests:
            requests[draft_id] = {
                "title": metadata.get("source_title") or metadata.get("topic_title") or draft_id,
                "source_url": metadata.get("source_url", ""),
                "body": body,
                "status": "pending",
            }
            store._save_unlocked(path, requests)


def publish_post(
    client: LinkedInClient, store: StateStore, draft_id: str, body: str, metadata: dict,
    *, dry_run: bool = False, image_mode: str = "auto", require_clear_history: bool = False,
) -> str | None:
    metadata = dict(metadata)
    sources = metadata.get("source_items") or metadata.get("sources")
    if not metadata.get("source_url") and sources:
        metadata["source_url"] = sources[0]["url"]
    text = re.sub(r"([.!?])([A-Z])", r"\1\n\n\2", body.strip())
    text = re.sub(r"(?<!\n)\n(- )", r"\n\n\1", text)
    if not text or len(text) > 3000:
        raise ValueError("LinkedIn post must contain 1-3000 characters")
    with _file_lock(store.data_dir / "publishing", timeout=600):
        history = store.load_published()
        if require_clear_history and any(entry.get("status") == "pending" for entry in history.values()):
            raise RuntimeError("Unresolved publish outcome; verify LinkedIn and reconcile before automatic publishing")
        legacy = {key for key, value in history.items() if not value.get("body")}
        if legacy and not dry_run:
            for path in Path("drafts").rglob("*.md"):
                post = frontmatter.load(str(path))
                old_id = post.metadata.get("draft_id", path.stem)
                if old_id in legacy and post.content.strip():
                    store.backfill_published_body(old_id, post.content)
        duplicate = store.find_duplicate(text, draft_id)
        if duplicate:
            if store.load_published()[duplicate].get("status") == "pending":
                raise RuntimeError(
                    f"Post outcome is unknown for {duplicate}; inspect LinkedIn and reconcile before any retry"
                )
            logger.warning("Skipping duplicate %s (matches %s); fresh draft requires approval", draft_id, duplicate)
            if not dry_run and duplicate != draft_id:
                request_fresh_draft(store, draft_id, text, metadata)
                checkpoint_history()
            return None
        title = (
            metadata.get("source_title") or metadata.get("topic_title")
            or metadata.get("title") or "Technical notes"
        )
        image = create_post_image(title, text, metadata.get("image_mode", image_mode))
        if image:
            text = image_commentary(text, metadata.get("source_url"))
        if dry_run:
            logger.info("DRY RUN: %s, %d chars, image=%s", draft_id, len(text), bool(image))
            return None
        asset = client.upload_image(image) if image else None
        client.ensure_access_token()
        store.reserve_post(draft_id, text, metadata.get("source_url", ""))
        checkpoint_history()
        # A timeout/5xx may mean the post exists. Leave the durable reservation for manual reconciliation.
        try:
            urn = client.create_post(
                text, article_url=metadata.get("source_url") or None, article_title=title,
                image_asset=asset, retry_ambiguous=False,
            )
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code in {400, 422}:
                try:
                    store.release_pending_post(draft_id)
                    checkpoint_history()
                except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError):
                    logger.exception("Failed to persist the rejected reservation release; reconciliation required")
            raise
        if not urn:
            raise RuntimeError("LinkedIn returned no post URN; reconcile the pending reservation before retrying")
        store.mark_published(
            draft_id, urn, metadata.get("source_url", ""),
            summary=f"{title}: {text[:150]}", body=text,
            topic_tags=re.findall(r"#(\w+)", text),
            tools_mentioned=[
                tool for tool in ("AKS", "Terraform", "Bicep", "Kubernetes", "Foundry", "Sentinel", "Defender")
                if tool.casefold() in text.casefold()
            ],
            feature_slug=metadata.get("feature_slug", ""),
        )
        checkpoint_history()
        return urn
