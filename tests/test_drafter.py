"""Tests for LinkedIn post drafter."""

import json
from datetime import UTC, datetime
from unittest.mock import Mock

import frontmatter
import pytest

from src.drafts.drafter import DraftPost, _make_draft_id, save_draft_to_file
from src.feeds.fetcher import NewsItem


@pytest.mark.parametrize("tag", ["article", "main", "div"])
def test_article_grounding_excludes_navigation_before_truncating(tag):
    from src.feeds.article_fetcher import _extract_text

    html = (
        "<html><nav>" + "Unrelated Chromebook navigation. " * 100 + "</nav>"
        f"<{tag}><header>Site menu</header><p>Gemini in Gmail &amp; Chrome.</p>"
        f"<p>Verified AI notes.</p><footer>Unrelated products</footer></{tag}></html>"
    )
    assert _extract_text(html) == "Gemini in Gmail & Chrome. Verified AI notes."
    assert _extract_text(html, max_length=32) == "Gemini in Gmail & Chrome."


def test_article_grounding_skips_card_articles_in_favor_of_main():
    from src.feeds.article_fetcher import _extract_text

    html = (
        "<main><article>Hero card</article><p>The article body.</p>"
        "<article>Related card</article></main>"
    )
    assert "The article body." in _extract_text(html)


@pytest.mark.parametrize(
    "claim,require_evidence,use_critique",
    [
        ("Saw the model demo at a launch event.", True, False),
        ("I've learned the hard way after a late-night incident.", True, False),
        ("When I deployed the model, the migration failed.", True, True),
        ("I've felt that friction firsthand when scaling AI workloads.", True, False),
        ("The announcement lists product updates. Saw the demos at an event.", True, False),
        ("I tested the model in a previous project.", False, False),
    ],
)
def test_autonomous_draft_retries_personal_claims_but_allows_opinions(
    tmp_path, monkeypatch, claim, require_evidence, use_critique,
):
    from src.drafts import drafter

    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text("{}")
    monkeypatch.setattr(drafter, "_load_voice_profile", lambda: "Use short paragraphs and practical checks.")
    article = "A new AI model and application were announced. " * 12 + "Final verified source detail."
    monkeypatch.setattr(drafter, "fetch_article_text", lambda url: article)
    monkeypatch.setattr(
        "src.feeds.research_agent.gather_evidence_sync",
        lambda *args: {"article_summary": "An AI model release", "verified_claims": [], "key_facts": []},
    )
    body = (
        "A new AI model is a useful reason to revisit the evaluation plan. "
        "A launch announcement does not answer which model fits a particular task. "
        "Start with the work that the application actually needs to do. "
        "Evaluate the same inputs whenever the model changes.\n\n"
        "- Keep a small set of representative tasks with expected answers. "
        "Compare model responses against those answers before changing an application.\n\n"
        "- Measure the complete request path, including retrieval and tool calls. "
        "A fast model response is only one part of the time a user waits.\n\n"
        "- Check the permissions of any connected tools and keep a rollback plan. "
        "Treat these as release checks rather than assuming an integration is safe.\n\n"
        "I prefer a repeatable evaluation to choosing a model from a headline. "
        "I expect the same checks to be useful when a different model becomes available. "
        "Which task would you put in the first evaluation set?\n\n"
        "#AI #DevOps #CloudArchitecture"
    )
    first_body = claim + "\n\n" + body
    pipeline = Mock(side_effect=[
        (
            {"body": body if use_critique else first_body, "hashtags": ["#AI", "#DevOps", "#CloudArchitecture"]},
            json.dumps({"rewrite": first_body}) if use_critique else None,
            {},
        ),
        (
            {"body": body, "hashtags": ["#AI", "#DevOps", "#CloudArchitecture"]},
            json.dumps({"rewrite": body}) if use_critique else None,
            {},
        ),
    ])
    monkeypatch.setattr(drafter, "run_pipeline_sync", pipeline)
    item = NewsItem("AI model release", "An AI model release", "https://example.com/ai", datetime.now(UTC))
    post = drafter.generate_draft(item, 3, {}, require_evidence=require_evidence)
    assert post is not None
    expected = body if require_evidence else claim + "\n\n" + body
    assert post.body == expected
    assert pipeline.call_count == (2 if require_evidence else 1)
    if require_evidence:
        assert "unverified personal experience" in pipeline.call_args.args[1]
        assert article in pipeline.call_args.kwargs["critic_prompt"]


class TestMakeDraftId:
    def test_includes_date_and_slug(self):
        item = NewsItem(
            title="AKS Karpenter support in preview",
            summary="test",
            link="https://example.com/aks-karpenter",
            published=datetime(2026, 4, 13, tzinfo=UTC),
        )
        draft_id = _make_draft_id(item)
        assert draft_id.startswith("2026-04-13-")
        assert "aks" in draft_id

    def test_includes_url_hash_for_uniqueness(self):
        item1 = NewsItem(
            title="AKS update", summary="t", link="https://example.com/a",
            published=datetime(2026, 4, 13, tzinfo=UTC),
        )
        item2 = NewsItem(
            title="AKS update", summary="t", link="https://example.com/b",
            published=datetime(2026, 4, 13, tzinfo=UTC),
        )
        assert _make_draft_id(item1) != _make_draft_id(item2)


class TestSaveDraftToFile:
    def test_creates_markdown_with_frontmatter(self, tmp_path):
        draft = DraftPost(
            draft_id="2026-04-13-test-draft-abc123",
            body="This is a test post.\n\n#Azure #AKS #Kubernetes",
            hashtags=["#Azure", "#AKS", "#Kubernetes"],
            pattern_used="observation",
            source_url="https://example.com/article",
            source_title="Test Article",
            score=7,
        )
        path = save_draft_to_file(draft, tmp_path)
        assert path.exists()
        assert path.suffix == ".md"

        post = frontmatter.load(str(path))
        assert post.metadata["draft_id"] == "2026-04-13-test-draft-abc123"
        assert post.metadata["publish"] is False
        assert post.metadata["score"] == 7
        assert post.metadata["pattern"] == "observation"
        assert "test post" in post.content

    def test_publish_defaults_to_false(self, tmp_path):
        draft = DraftPost(
            draft_id="test", body="body", hashtags=[], pattern_used="share",
            source_url="https://x.com", source_title="t", score=1,
        )
        path = save_draft_to_file(draft, tmp_path)
        post = frontmatter.load(str(path))
        assert post.metadata["publish"] is False
