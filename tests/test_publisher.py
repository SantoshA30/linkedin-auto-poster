"""Presentation and duplicate-safe publishing regression tests."""

import hashlib
import json
import os
import shutil
import struct
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import frontmatter
import pytest
import requests
import yaml
from click.testing import CliRunner

from main import main
from scripts.prepare_pr import draft_pr_action
from src import StateStore
from src.drafts.drafter import DraftPost
from src.drafts.duplicates import similar_content
from src.drafts.presentation import create_post_image
from src.feeds.fetcher import NewsItem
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


def test_duplicate_ignores_image_source_attribution_even_for_short_posts(tmp_path):
    store = StateStore(tmp_path)
    body = "Check AI tool permissions before connecting."
    store.mark_published(
        "one", "urn:li:share:one", "https://example.com", body=body + "\n\nSource: https://example.com",
    )
    assert store.find_duplicate(body, "new") == "one"


@pytest.mark.parametrize("status", [400, 422, 500, None])
def test_publish_releases_only_definitively_rejected_reservations(tmp_path, status):
    store = StateStore(tmp_path)
    store.mark_published("old", "urn:li:share:old", "", body="Previously published different content")
    before = store.load_published()
    client = Mock()
    if status is None:
        error = requests.Timeout("outcome unknown")
    else:
        response = requests.Response()
        response.status_code = status
        error = requests.HTTPError(f"HTTP {status}", response=response)
    client.create_post.side_effect = error
    with pytest.raises(type(error)):
        publish_post(client, store, "new", BODY, {}, image_mode="none")
    history = store.load_published()
    if status in {400, 422}:
        assert history == before
        assert store.find_duplicate(BODY, "new") is None
    else:
        assert history["new"]["status"] == "pending"
        assert history["old"] == before["old"]


@pytest.mark.parametrize("dry_run", [False, True])
def test_image_source_overflow_never_uploads_or_reserves(tmp_path, dry_run):
    store = StateStore(tmp_path)
    client = Mock()
    with pytest.raises(ValueError, match="including its source"):
        publish_post(
            client, store, "new", "x" * 3000, {"source_url": "https://example.com"},
            image_mode="card", dry_run=dry_run,
        )
    assert store.load_published() == {}
    client.upload_image.assert_not_called()
    client.create_post.assert_not_called()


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
    assert create_post_image("Bedrock", "Agent checks:\n- Test answers\n- Measure latency") is not None


@pytest.mark.parametrize("entry", [
    {"source_url": "https://example.com/ai?utm_source=x"},
    {"body": "Sources:\nhttps://example.com/ai"},
    {"body": "Read more <https://example.com/ai>."},
])
def test_auto_post_never_reuses_a_published_source(auto_news, monkeypatch, entry):
    _, client = auto_news
    Path("data").mkdir()
    Path("data/published.json").write_text(json.dumps({"old": {"status": "published", **entry}}))
    generate = Mock()
    monkeypatch.setattr("src.drafts.drafter.generate_draft", generate)
    result = CliRunner().invoke(main, ["auto-post"])
    assert result.exit_code == 0, result.output
    generate.assert_not_called()
    client.create_post.assert_not_called()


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


@pytest.fixture
def auto_news(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text("feeds: []\nfilter:\n  include_keywords: [AI, LLM]\n")
    item = NewsItem("AI LLM evaluation", "AI LLM evaluation", "https://example.com/ai", datetime.now(UTC))
    monkeypatch.setattr("src.feeds.fetcher.fetch_all_feeds", lambda feeds: [item])
    client = Mock()
    client.create_post.return_value = "urn:li:share:1"
    monkeypatch.setattr("src.linkedin.client.LinkedInClient", lambda: client)
    return item, client


def _auto_draft(item):
    return DraftPost("one", BODY, ["#AI", "#DevOps", "#CloudArchitecture"], "observation",
                     item.link, item.title, 3)


def test_auto_dry_run_uses_recent_seen_source_but_never_posts(auto_news, monkeypatch):
    item, client = auto_news
    store = StateStore()
    store.mark_seen(item.normalized_url, item.title_hash, item.source_feed)
    before = store.load_seen()
    generate = Mock(return_value=_auto_draft(item))
    monkeypatch.setattr("src.drafts.drafter.generate_draft", generate)
    result = CliRunner().invoke(main, ["auto-post", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "Trying a distinct angle" in result.output
    assert "validated 1" in result.output
    assert generate.call_args.kwargs["fresh_angle"] is True
    assert generate.call_args.kwargs["require_evidence"] is True
    assert store.load_published() == {}
    assert store.load_seen() == before
    client.create_post.assert_not_called()
    client.upload_image.assert_not_called()


def test_auto_publishing_stops_on_unknown_outcome_before_fetch(auto_news, monkeypatch):
    _, client = auto_news
    StateStore().reserve_post("unknown", BODY)
    fetch_feeds = Mock()
    monkeypatch.setattr("src.feeds.fetcher.fetch_all_feeds", fetch_feeds)
    result = CliRunner().invoke(main, ["auto-post"])
    assert result.exit_code != 0
    assert "Unresolved publish outcome" in result.output
    fetch_feeds.assert_not_called()
    client.create_post.assert_not_called()


def test_auto_publisher_rechecks_unknown_outcomes_under_publishing_lock(tmp_path):
    store = StateStore(tmp_path)
    store.reserve_post("unknown", "A different previously attempted post")
    client = Mock()
    with pytest.raises(RuntimeError, match="Unresolved publish outcome"):
        publish_post(client, store, "new", BODY, {}, require_clear_history=True)
    client.upload_image.assert_not_called()
    client.create_post.assert_not_called()


@pytest.mark.parametrize("case", ["invalid", "duplicate", "old"])
def test_auto_publishing_reports_no_safe_content_instead_of_forcing_post(auto_news, monkeypatch, case):
    item, client = auto_news
    if case == "duplicate":
        StateStore().mark_published("old", "urn:li:share:old", item.link, body=BODY)
    if case == "old":
        item.published = datetime.now(UTC) - timedelta(days=8)
    generate = Mock(return_value=None if case == "invalid" else _auto_draft(item))
    monkeypatch.setattr("src.drafts.drafter.generate_draft", generate)
    result = CliRunner().invoke(main, ["auto-post"])
    assert result.exit_code == 0, result.output
    assert "published 0" in result.output
    if case == "old":
        generate.assert_not_called()
    client.create_post.assert_not_called()
    client.upload_image.assert_not_called()


def test_auto_live_path_records_history_and_honors_one_post_limit(auto_news, monkeypatch):
    item, client = auto_news
    second = NewsItem("AI LLM inference", "AI LLM inference", "https://example.com/second", datetime.now(UTC))
    monkeypatch.setattr("src.feeds.fetcher.fetch_all_feeds", lambda feeds: [item, second])
    generate = Mock(side_effect=lambda item, *args, **kwargs: _auto_draft(item))
    monkeypatch.setattr("src.drafts.drafter.generate_draft", generate)
    result = CliRunner().invoke(main, ["auto-post", "--max-posts", "1"])
    assert result.exit_code == 0, result.output
    assert "published 1" in result.output
    client.create_post.assert_called_once()
    generate.assert_called_once()
    published = StateStore().load_published()
    assert len(published) == 1
    assert next(iter(published.values()))["body"] == BODY
    assert set(StateStore().load_seen()) == {next(iter(published.values()))["source_url"]}


@pytest.mark.parametrize("dry_run", [True, False])
def test_auto_card_override_requires_image_without_changing_config(auto_news, monkeypatch, dry_run):
    item, client = auto_news
    Path("config.yaml").write_text("feeds: []\npublish:\n  image_mode: none\n")
    monkeypatch.setattr("src.drafts.drafter.generate_draft", lambda *args, **kwargs: _auto_draft(item))
    client.upload_image.return_value = "urn:li:digitalmediaAsset:card"
    args = ["auto-post", "--focus", "ai-ml", "--image-mode", "card"]
    result = CliRunner().invoke(main, args + (["--dry-run"] if dry_run else []))
    assert result.exit_code == 0, result.output
    expected = "validated 1" if dry_run else "published 1"
    assert expected in result.output
    if dry_run:
        client.upload_image.assert_not_called()
        client.create_post.assert_not_called()
        assert StateStore().load_published() == {}
    else:
        client.upload_image.assert_called_once()
        assert client.upload_image.call_args.args[0].startswith(b"\x89PNG\r\n\x1a\n")
        client.create_post.assert_called_once()
        assert client.create_post.call_args.kwargs["image_asset"] == "urn:li:digitalmediaAsset:card"
    assert "image_mode: none" in Path("config.yaml").read_text()


@pytest.mark.parametrize("mode", [None, "none"])
def test_auto_no_image_honors_config_or_explicit_override(auto_news, monkeypatch, mode):
    item, client = auto_news
    config = Path("config.yaml")
    config.write_text(config.read_text() + f"publish:\n  image_mode: {'none' if mode is None else 'card'}\n")
    monkeypatch.setattr("src.drafts.drafter.generate_draft", lambda *args, **kwargs: _auto_draft(item))
    args = ["auto-post"] + (["--image-mode", mode] if mode else [])
    result = CliRunner().invoke(main, args)
    assert result.exit_code == 0, result.output
    assert "published 1" in result.output
    client.upload_image.assert_not_called()
    assert client.create_post.call_args.kwargs["image_asset"] is None


def test_auto_ai_focus_excludes_cloud_only_news_on_both_fetch_attempts(auto_news, monkeypatch):
    item, client = auto_news
    cloud = NewsItem("Terraform Kubernetes architecture", "Terraform", "https://example.com/cloud", datetime.now(UTC))
    monkeypatch.setattr("src.feeds.fetcher.fetch_all_feeds", lambda feeds: [cloud, item])
    StateStore().mark_seen(item.normalized_url, item.title_hash, item.source_feed)
    generate = Mock(return_value=_auto_draft(item))
    monkeypatch.setattr("src.drafts.drafter.generate_draft", generate)
    result = CliRunner().invoke(main, ["auto-post", "--focus", "ai-ml", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "Trying a distinct angle" in result.output
    assert "validated 1" in result.output
    generate.assert_called_once()
    assert generate.call_args.args[0].link == item.link
    client.create_post.assert_not_called()


def test_auto_required_card_upload_failure_never_posts(auto_news, monkeypatch):
    item, client = auto_news
    monkeypatch.setattr("src.drafts.drafter.generate_draft", lambda *args, **kwargs: _auto_draft(item))
    client.upload_image.side_effect = RuntimeError("image upload failed")
    result = CliRunner().invoke(main, ["auto-post", "--image-mode", "card"])
    assert result.exit_code != 0
    assert isinstance(result.exception, RuntimeError)
    client.create_post.assert_not_called()
    assert StateStore().load_published() == {}



@pytest.mark.parametrize(
    "files,labels,expected",
    [
        ([{"filename": "drafts/news.md", "status": "added"}], [], ("publish-now", "")),
        ([{"filename": "drafts/news.md", "status": "modified"}], ["post-tomorrow"], ("queue", "post-tomorrow")),
        ([{"filename": "main.py", "status": "modified"}], ["approve-post"], None),
        ([{"filename": "drafts/news.md", "status": "added"},
          {"filename": "main.py", "status": "modified"}], [], None),
        ([{"filename": "drafts/news.md", "status": "removed"}], [], None),
        ([{"filename": "drafts/news.md", "previous_filename": "script.py", "status": "renamed"}], [], None),
    ],
)
def test_merged_draft_classification_does_not_require_label_or_publish_code(files, labels, expected):
    assert draft_pr_action(files, labels) == expected


def test_merged_draft_rejects_conflicting_posting_labels():
    with pytest.raises(ValueError, match="Multiple posting labels"):
        draft_pr_action([{"filename": "drafts/news.md", "status": "added"}], ["approve-post", "post-monday"])


def test_prepared_pr_uses_immutable_merge_content_not_current_main(tmp_path, monkeypatch):
    import scripts.prepare_pr as prepare

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    sha = "1" * 40
    monkeypatch.setattr(prepare, "api", lambda path, paginate=False: (
        [[{"filename": "drafts/news.md", "status": "added"}]] if paginate else
        {"merged": True, "merge_commit_sha": sha, "changed_files": 1, "labels": []}
    ))
    (tmp_path / "drafts").mkdir()
    (tmp_path / "drafts" / "news.md").write_text("Different unapproved edit")

    def git_show(command):
        assert command == ["git", "show", f"{sha}:drafts/news.md"]
        return b"Approved content"

    monkeypatch.setattr(prepare.subprocess, "check_output", git_show)
    monkeypatch.setattr("sys.argv", ["prepare_pr.py", "--repo", "owner/repo", "--pr", "1",
                                    "--output-dir", str(tmp_path / "selected")])
    prepare.main()
    manifest = json.loads((tmp_path / "data" / "approved-pr.json").read_text())
    assert Path(manifest[0]["snapshot_path"]).read_bytes() == b"Approved content"
    assert manifest[0]["content_sha256"] == hashlib.sha256(b"Approved content").hexdigest()


def test_queued_post_edit_after_approval_is_blocked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text("{}")
    StateStore()
    (tmp_path / "drafts").mkdir()
    (tmp_path / "drafts" / "news.md").write_text("Unapproved changed text")
    queue = tmp_path / "data" / "pending-posts.json"
    queue.parent.mkdir(parents=True, exist_ok=True)
    queue.write_text(json.dumps([{
        "draft_id": "news", "draft_path": "drafts/news.md", "status": "pending",
        "publish_at_utc": "2000-01-01T00:00:00+00:00",
        "content_sha256": hashlib.sha256(b"Approved content").hexdigest(),
    }]))
    client = Mock()
    monkeypatch.setattr("src.linkedin.client.LinkedInClient", lambda: client)
    result = CliRunner().invoke(main, ["publish-scheduled"])
    assert result.exit_code != 0
    assert "changed after approval" in result.output
    assert json.loads(queue.read_text())[0]["status"] == "failed"
    client.create_post.assert_not_called()
