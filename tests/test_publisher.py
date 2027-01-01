"""Presentation and duplicate-safe publishing regression tests."""

import json
import os
import shutil
import struct
import subprocess
from pathlib import Path
from unittest.mock import Mock

import frontmatter
import pytest
import yaml
from click.testing import CliRunner

from main import main
from src import StateStore
from src.drafts.duplicates import similar_content
from src.drafts.presentation import create_post_image
from src.linkedin.publisher import publish_post

BODY = (
    "Terraform changes should be reviewed before applying infrastructure updates. "
    "Keep the plan artifact available to the reviewer and compare actual resource changes. "
    "A separate approval protects production from accidental deletion. "
    "This makes the deployment decision explicit rather than hidden in a build log."
)


@pytest.fixture(autouse=True)
def isolate_actions_checkpoint(monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


@pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="Actions uses Linux Bash")
@pytest.mark.parametrize(
    "status,output,expected_status",
    [(7, "Image upload failed with HTTP 403", 7),
     (0, "Published 0 posts, skipped 1", 0),
     (0, "Unexpected missing summary", 1)],
)
def test_publish_step_logs_failures_and_preserves_exit_status(tmp_path, status, output, expected_status):
    workflow = yaml.safe_load(
        (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "publish-approved.yml").read_text()
    )
    script = next(step["run"] for step in workflow["jobs"]["publish"]["steps"] if step.get("id") == "publish")
    binary = tmp_path / "python"
    binary.write_text('#!/bin/sh\nprintf "%s\\n" "$FAKE_OUTPUT" >&2\nexit "$FAKE_STATUS"\n')
    binary.chmod(0o755)
    result_file = tmp_path / "outputs"
    result = subprocess.run(
        ["bash", "-e", "-o", "pipefail", "-c", script],
        env={
            **os.environ,
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "FAKE_OUTPUT": output,
            "FAKE_STATUS": str(status),
            "GITHUB_OUTPUT": str(result_file),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert output in result.stdout
    assert result.returncode == expected_status
    if expected_status == 0:
        assert result_file.read_text().strip() == "published_count=0"
    else:
        assert not result_file.exists()


def test_duplicate_ignores_formatting_hashtags_and_emoji(tmp_path):
    store = StateStore(tmp_path)
    store.mark_published("one", "urn:li:share:1", "", body=BODY + "\n\n#Terraform")
    assert store.find_duplicate(BODY.upper() + " \U0001f680 #DevOps", "different") == "one"
    assert similar_content(BODY, BODY.replace("accidental deletion", "unintended deletion"))
    assert not similar_content(BODY, "Kubernetes pods need CPU requests to schedule correctly. " * 5)


def test_duplicate_is_skipped_and_requested_as_unapproved_replacement(tmp_path):
    store = StateStore(tmp_path)
    store.mark_published("old", "urn:li:share:1", "", body=BODY)
    client = Mock()
    assert publish_post(client, store, "new", BODY, {}) is None
    client.create_post.assert_not_called()
    request = json.loads((tmp_path / "refresh-requests.json").read_text())["new"]
    assert request["status"] == "pending"


def test_corrupted_history_fails_closed(tmp_path):
    (tmp_path / "published.json").write_text("[]")
    client = Mock()
    with pytest.raises(ValueError, match="Invalid published history"):
        publish_post(client, StateStore(tmp_path), "one", BODY, {})
    client.create_post.assert_not_called()


def test_success_records_full_body_and_disables_ambiguous_retries(tmp_path):
    client = Mock()
    client.create_post.return_value = "urn:li:share:1"
    store = StateStore(tmp_path)
    assert publish_post(client, store, "one", BODY, {"source_url": "https://example.com"}) == "urn:li:share:1"
    assert client.create_post.call_args.kwargs["retry_ambiguous"] is False
    assert client.create_post.call_args.kwargs["article_url"] == "https://example.com"
    assert store.load_published()["one"]["body"] == BODY
    assert publish_post(client, store, "one", BODY, {}) is None
    assert client.create_post.call_count == 1


def test_ambiguous_failure_keeps_reservation_and_blocks_other_id(tmp_path):
    store = StateStore(tmp_path)
    client = Mock()
    client.create_post.side_effect = TimeoutError("unknown outcome")
    with pytest.raises(TimeoutError):
        publish_post(client, store, "one", BODY, {})
    assert store.load_published()["one"]["status"] == "pending"
    assert store.find_duplicate(BODY, "two") == "one"
    with pytest.raises(RuntimeError, match="outcome is unknown"):
        publish_post(client, store, "two", BODY, {})
    assert client.create_post.call_count == 1


def test_dry_run_never_uploads_posts_or_writes_state(tmp_path):
    client = Mock()
    text = "Terraform review:\n\n1. Save the plan artifact.\n\n2. Require approval before applying."
    publish_post(client, StateStore(tmp_path), "one", text, {}, dry_run=True)
    client.upload_image.assert_not_called()
    client.create_post.assert_not_called()
    assert not (tmp_path / "published.json").exists()


def test_original_image_is_selected_for_technical_lists_not_narratives():
    assert create_post_image("A reflection", BODY) is None
    content = create_post_image("Terraform review", "Terraform workflow:\n- Review plan\n- Approve changes")
    assert content is not None
    assert content.startswith(b"\x89PNG\r\n\x1a\n")
    assert struct.unpack(">II", content[16:24]) == (1200, 630)
    assert create_post_image("Terraform", "- Review\n- Approve", "none") is None


def test_card_text_cannot_inject_svg_resources(monkeypatch):
    render = Mock(return_value=b"png")
    monkeypatch.setattr("src.drafts.presentation.resvg_py.svg_to_bytes", render)
    create_post_image('<image href="https://example.com/track"/>', "Terraform:\n- Review\n- Apply")
    svg = render.call_args.kwargs["svg_string"]
    assert "<image " not in svg
    assert "&lt;image " in svg


def test_image_failure_does_not_reserve_or_publish(tmp_path):
    client = Mock()
    client.upload_image.side_effect = RuntimeError("upload failed")
    with pytest.raises(RuntimeError, match="upload failed"):
        publish_post(client, StateStore(tmp_path), "one", "Terraform:\n- Plan\n- Apply", {})
    client.create_post.assert_not_called()
    assert not (tmp_path / "published.json").exists()


def test_imported_history_is_used_for_content_duplicates(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text("{}")
    history = tmp_path / "old-posts.json"
    history.write_text(json.dumps([{"body": BODY}]))
    result = CliRunner().invoke(main, ["import-history", str(history)])
    assert result.exit_code == 0, result.output
    assert StateStore().find_duplicate(BODY, "new") is not None
    history.write_text('{"body": "not a list"}')
    result = CliRunner().invoke(main, ["import-history", str(history)])
    assert result.exit_code != 0


def test_manual_profile_confirmation_preserves_duplicate_protection_without_urn(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text("{}")
    store = StateStore()
    store.reserve_post("one", BODY, "https://example.com/article")
    pending = store.load_published()["one"]
    runner = CliRunner()
    result = runner.invoke(main, ["reconcile-post", "one", "--confirmed-published"])
    assert result.exit_code == 0, result.output
    confirmed = store.load_published()["one"]
    assert confirmed["status"] == "published"
    assert confirmed["confirmation"] == "manual-profile-check"
    assert "linkedin_urn" not in confirmed
    for key in ("body", "content_fingerprint", "source_url"):
        assert confirmed[key] == pending[key]
    assert store.get_recent_posts()[0]["summary"]
    client = Mock()
    assert publish_post(client, store, "one", BODY, {}) is None
    assert publish_post(client, store, "other", BODY, {}, dry_run=True) is None
    client.create_post.assert_not_called()
    client.upload_image.assert_not_called()
    assert runner.invoke(main, ["reconcile-post", "one", "--confirmed-published"]).exit_code == 0


def test_reconciliation_rejects_conflicting_or_missing_confirmation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text("{}")
    store = StateStore()
    store.reserve_post("one", BODY)
    result = CliRunner().invoke(main, [
        "reconcile-post", "one", "--confirmed-published", "--confirmed-not-published",
    ])
    assert result.exit_code != 0
    assert store.load_published()["one"]["status"] == "pending"
    result = CliRunner().invoke(main, ["reconcile-post", "missing", "--confirmed-published"])
    assert result.exit_code != 0
    assert store.load_published()["one"]["status"] == "pending"


def test_legacy_history_is_backfilled_from_reviewed_draft(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    store = StateStore()
    store.mark_published("old", "urn:li:share:1", "")
    drafts = tmp_path / "drafts"
    drafts.mkdir()
    (drafts / "old.md").write_text("---\ndraft_id: old\n---\n" + BODY)
    client = Mock()
    publish_post(client, store, "different", BODY, {})
    client.create_post.assert_not_called()
    assert store.load_published()["old"]["body"] == BODY


def test_checkpoint_failure_prevents_network_post(tmp_path, monkeypatch):
    client = Mock()
    store = StateStore(tmp_path)

    def fail_checkpoint():
        assert store.load_published()["one"]["status"] == "pending"
        raise RuntimeError("Could not persist reservation")

    monkeypatch.setattr("src.linkedin.publisher.checkpoint_history", fail_checkpoint)
    with pytest.raises(RuntimeError, match="persist reservation"):
        publish_post(client, store, "one", BODY, {})
    client.create_post.assert_not_called()


@pytest.mark.parametrize(
    "key,source_url,expected_url",
    [("source_items", "", "https://example.com/article"),
     ("sources", "", "https://example.com/article"),
     ("sources", "https://example.com/explicit", "https://example.com/explicit")],
)
def test_roundup_preserves_primary_source_article(tmp_path, key, source_url, expected_url):
    client = Mock()
    client.create_post.return_value = "urn:li:share:1"
    publish_post(
        client, StateStore(tmp_path), "one", BODY,
        {key: [{"title": "Source", "url": "https://example.com/article"}],
         "source_url": source_url, "title": "Reviewed roundup"},
    )
    assert client.create_post.call_args.kwargs["article_url"] == expected_url
    assert client.create_post.call_args.kwargs["article_title"] == "Reviewed roundup"


def test_scheduled_duplicate_is_not_posted_and_gets_terminal_queue_status(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text("{}")
    store = StateStore()
    store.mark_published("old", "urn:li:share:1", "", body=BODY)
    drafts = tmp_path / "drafts"
    drafts.mkdir()
    (drafts / "new.md").write_text("---\ndraft_id: new\n---\n" + BODY)
    queue = tmp_path / "data" / "pending-posts.json"
    queue.write_text(json.dumps([{
        "draft_id": "new", "draft_path": "drafts/new.md", "status": "pending",
        "publish_at_utc": "2000-01-01T00:00:00+00:00",
    }]))
    client = Mock()
    monkeypatch.setattr("src.linkedin.client.LinkedInClient", lambda: client)
    result = CliRunner().invoke(main, ["publish-scheduled"])
    assert result.exit_code == 0, result.output
    assert json.loads(queue.read_text())[0]["status"] == "duplicate"
    assert json.loads((tmp_path / "data" / "refresh-requests.json").read_text())["new"]["status"] == "pending"
    client.create_post.assert_not_called()


def test_duplicate_replacement_is_a_draft_not_an_automatic_post(tmp_path, monkeypatch):
    from src.drafts.drafter import TopicDraft

    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text("{}")
    data = tmp_path / "data"
    data.mkdir()
    (data / "refresh-requests.json").write_text(json.dumps({
        "old": {"title": "Terraform", "source_url": "", "body": BODY, "status": "pending"},
    }))
    generated = TopicDraft(
        "replacement-old", "A different technical observation", ["#Terraform"], "lessons",
        "replacement-old", "Terraform", "", "",
    )
    monkeypatch.setattr("src.drafts.drafter.generate_topic_draft", lambda *args: generated)
    client = Mock()
    monkeypatch.setattr("src.linkedin.client.LinkedInClient", lambda: client)
    result = CliRunner().invoke(main, ["refresh-drafts"])
    assert result.exit_code == 0, result.output
    paths = list((tmp_path / "drafts").rglob("*.md"))
    assert len(paths) == 1
    assert frontmatter.load(str(paths[0])).metadata["publish"] is False
    assert json.loads((data / "refresh-requests.json").read_text())["old"]["status"] == "drafted"
    client.create_post.assert_not_called()
