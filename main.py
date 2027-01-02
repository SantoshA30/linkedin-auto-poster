"""CLI entry point for linkedin-auto-poster.

Commands:
  fetch        - Fetch news from RSS feeds, score, deduplicate, save candidates
  draft        - Generate AI post drafts from fetched candidates (standalone + roundup)
  draft-topic  - Generate scheduled opinion/thought-leadership posts from content-topics.yaml
  draft-repo   - Generate showcase posts for newly created GitHub repos
  publish      - Publish approved drafts to LinkedIn (or --dry-run to preview)
  email-digest - Send email digest of scored news items to configured recipients
  preflight    - Validate LinkedIn API credentials and token health
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from pathlib import Path

import click
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


@click.group()
def main() -> None:
    """LinkedIn Auto-Poster: industry news to LinkedIn post drafts."""
    config_path = Path("config.yaml")
    if not config_path.exists():
        click.echo("Error: config.yaml not found. Run 'python scripts/init.py' first.")
        click.echo("See README.md Quick Start for setup instructions.")
        raise SystemExit(1)


@main.command()
@click.option("--config", default="config.yaml", help="Path to config file.")
@click.option("--focus", type=click.Choice(["all", "ai-ml"]), default="all",
              help="Select all configured topics or only AI/ML news.")
@click.option("--include-seen", is_flag=True, help="Reconsider recent sources for a new, duplicate-checked angle.")
def fetch(config: str, focus: str, include_seen: bool = False, exclude_urls: set[str] | None = None) -> None:
    """Fetch news from RSS feeds, filter, score, and track lifecycle."""
    from src import StateStore
    from src.feeds import load_config
    from src.feeds.fetcher import fetch_all_feeds
    from src.feeds.filter import AI_ML_KEYWORDS, filter_and_score
    from src.feeds.tracker import FeatureTracker

    cfg = load_config(config)
    store = StateStore()
    tracker = FeatureTracker()

    # Load seen state
    seen = store.load_seen()
    seen_urls = set() if include_seen else set(seen.keys())
    seen_hashes = set() if include_seen else {v["title_hash"] for v in seen.values()}
    seen_urls |= exclude_urls or set()

    # Fetch RSS
    feeds = [{"url": f.url, "name": f.name} for f in cfg.feeds]
    items = fetch_all_feeds(feeds)
    click.echo(f"Fetched {len(items)} items from {len(feeds)} RSS feeds")

    # Fetch GitHub releases
    import yaml
    config_raw = yaml.safe_load(Path(config).read_text(encoding="utf-8"))
    gh_repos = config_raw.get("github_releases", [])
    if gh_repos:
        from src.feeds.github_releases import fetch_github_releases
        gh_items = fetch_github_releases(gh_repos, seen_urls)
        click.echo(
            f"Fetched {len(gh_items)} significant releases "
            f"from {len(gh_repos)} repos"
        )
        items.extend(gh_items)

    # Filter and score
    results = filter_and_score(
        items,
        AI_ML_KEYWORDS if focus == "ai-ml" else cfg.filter.include_keywords,
        cfg.filter.exclude_keywords,
        min_score=cfg.filter.min_significance_score,
        max_items=cfg.filter.max_posts_per_run,
        seen_urls=seen_urls,
        seen_title_hashes=seen_hashes,
    )
    click.echo(f"Filtered to {len(results)} significant items")

    # Track lifecycle and apply boost
    boosted_results = []
    for item, score in results:
        event = tracker.track_item(item.title, item.link, item.published.isoformat())
        boost = event.priority_boost if event else 0
        boosted_results.append((item, score + boost, event))

    # Re-sort by boosted score
    boosted_results.sort(key=lambda x: x[1], reverse=True)

    # Save results for draft command (do NOT mark seen yet, that happens after drafts are saved)
    output = []
    for item, score, event in boosted_results:
        entry = {
            "title": item.title,
            "summary": item.summary,
            "link": item.link,
            "published": item.published.isoformat(),
            "categories": item.categories,
            "source_feed": item.source_feed,
            "score": score,
            "content_focus": focus,
        }
        if event:
            entry["lifecycle"] = {
                "slug": event.slug,
                "stage": event.stage,
                "is_new": event.is_new,
                "is_progression": event.is_progression,
                "previous_stage": event.previous_stage,
                "priority_boost": event.priority_boost,
            }
        output.append(entry)
        click.echo(f"  [{score}] {item.title}")

    # Write candidates to temp file for draft command
    candidates_path = Path("data/candidates.json")
    candidates_path.write_text(json.dumps(output, indent=2), encoding="utf-8")
    click.echo(f"Saved {len(output)} candidates to {candidates_path}")


@main.command(name="auto-post")
@click.option("--config", default="config.yaml", help="Path to config file.")
@click.option("--max-posts", type=click.IntRange(1, 5), default=1, show_default=True)
@click.option("--dry-run", is_flag=True, help="Generate and validate without uploading, posting, or checkpointing.")
@click.option("--focus", type=click.Choice(["all", "ai-ml"]), default="all", show_default=True,
              help="Select all configured topics or only AI/ML news.")
@click.option("--image-mode", type=click.Choice(["auto", "none", "card"]), default=None,
              help="Override configured image selection; card requires an original PNG takeaway card.")
@click.pass_context
def auto_post(
    ctx: click.Context, config: str, max_posts: int, dry_run: bool, focus: str, image_mode: str | None,
) -> None:
    """Generate unique source-grounded news and publish without PR approval."""
    from datetime import UTC, datetime

    from src import StateStore
    from src.drafts.drafter import generate_draft, save_draft_to_file
    from src.feeds import load_config
    from src.feeds.fetcher import NewsItem, normalize_url
    from src.linkedin.client import LinkedInClient
    from src.linkedin.publisher import checkpoint_history, publish_post

    cfg = load_config(config)
    dry_run = dry_run or cfg.publish.dry_run
    effective_image_mode = image_mode if image_mode is not None else cfg.publish.image_mode
    store = StateStore()
    pending = [key for key, entry in store.load_published().items() if entry.get("status") == "pending"]
    if pending:
        raise click.ClickException(
            f"Unresolved publish outcome: {', '.join(pending)}. Check LinkedIn and reconcile first."
        )
    # One post per source: a reworded draft of the same article passes the text-similarity check.
    used_urls = set()
    for entry in store.load_published().values():
        if entry.get("source_url"):
            used_urls.add(normalize_url(entry["source_url"]))
        for url in re.findall(r"https?://[^\s<>\"]+", entry.get("body", "")):
            # A trailing ")" may be sentence punctuation or part of the URL, so block both forms
            used_urls |= {normalize_url(url), normalize_url(url.rstrip(".,;)]"))}
    ctx.invoke(fetch, config=config, focus=focus, include_seen=False, exclude_urls=used_urls)
    path = Path("data/candidates.json")
    candidates = json.loads(path.read_text(encoding="utf-8"))
    fresh_angle = not candidates
    if fresh_angle:
        click.echo("No fresh news. Trying a distinct angle from recent verified sources.")
        ctx.invoke(fetch, config=config, focus=focus, include_seen=True, exclude_urls=used_urls)
        candidates = json.loads(path.read_text(encoding="utf-8"))
    client = LinkedInClient()
    completed = 0
    for entry in candidates[:5]:
        item = NewsItem.from_candidate(entry)
        post = generate_draft(
            item, entry["score"], cfg.llm.model_dump(), fresh_angle=fresh_angle, require_evidence=True,
        )
        if not post:
            logger.warning("Auto-post skipped: generation/validation failed for %s", item.title)
            continue
        post.draft_id = f"auto-{post.draft_id}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%f')}"
        if store.find_duplicate(post.body, post.draft_id):
            logger.warning("Auto-post skipped: content already published for %s", item.title)
            continue
        saved = save_draft_to_file(post, "data/auto-drafts")
        metadata = {
            "source_url": post.source_url, "source_title": post.source_title, "image_mode": effective_image_mode,
        }
        urn = publish_post(
            client, store, post.draft_id, post.body, metadata, dry_run=dry_run, require_clear_history=True,
        )
        if not dry_run and not urn:
            logger.warning("Auto-post skipped by publishing safety checks: %s", post.draft_id)
            continue
        if not dry_run:
            store.mark_seen(item.normalized_url, item.title_hash, item.source_feed)
            checkpoint_history()
        completed += 1
        click.echo(f"{'DRY RUN' if dry_run else 'Published'}: {post.draft_id} ({len(post.body)} chars), draft: {saved}")
        if dry_run:
            click.echo(post.body)
        if completed >= max_posts:
            break
    if not completed:
        logger.warning("No safe unique post was available; nothing published.")
    click.echo(f"Auto-post {'validated' if dry_run else 'published'} {completed} post(s).")


@main.command()
@click.option("--config", default="config.yaml", help="Path to config file.")
@click.option("--output-dir", default="drafts", help="Output directory for drafts.")
def draft(config: str, output_dir: str) -> None:
    """Generate LinkedIn post drafts from fetched candidates.

    High-significance items get standalone posts.
    Lower-significance items on the same topic get consolidated into roundups.
    Single low-significance items are skipped.
    """
    from src.drafts.drafter import (
        generate_draft,
        generate_roundup_draft,
        save_draft_to_file,
        save_roundup_to_file,
    )
    from src.feeds import load_config
    from src.feeds.fetcher import NewsItem
    from src.feeds.filter import is_high_relevance_preview
    from src.feeds.tracker import FeatureEvent, FeatureTracker

    cfg = load_config(config)
    tracker = FeatureTracker()
    candidates_path = Path("data/candidates.json")

    if not candidates_path.exists():
        click.echo("No candidates found. Run 'fetch' first.")
        sys.exit(1)

    candidates = json.loads(candidates_path.read_text(encoding="utf-8"))
    if not candidates:
        click.echo("No candidates to draft.")
        return

    threshold = cfg.filter.standalone_threshold

    # Split into standalone (high score or high-relevance preview) and roundup
    standalone_entries = []
    roundup_entries = []
    preview_standalone_count = 0

    for entry in candidates:
        if entry["score"] >= threshold:
            standalone_entries.append(entry)
        else:
            # Check for high-relevance preview override
            item = NewsItem.from_candidate(entry)
            if is_high_relevance_preview(item) and preview_standalone_count < 2:
                entry["is_preview_standalone"] = True
                standalone_entries.append(entry)
                preview_standalone_count += 1
                click.echo(
                    f"  Preview override [{entry['score']}]: {entry['title']}"
                )
            else:
                roundup_entries.append(entry)

    click.echo(
        f"Evaluating {len(candidates)} candidates: "
        f"{len(standalone_entries)} standalone (score >= {threshold}), "
        f"{len(roundup_entries)} for roundup"
    )

    drafted = 0
    store = None

    # Generate standalone posts for high-significance items
    for entry in standalone_entries:
        item = NewsItem.from_candidate(entry)

        feature_event = None
        progression_summary = None
        lifecycle = entry.get("lifecycle")
        if lifecycle:
            feature_event = FeatureEvent(
                slug=lifecycle["slug"],
                name=item.title,
                stage=lifecycle["stage"],
                is_new=lifecycle["is_new"],
                is_progression=lifecycle["is_progression"],
                previous_stage=lifecycle.get("previous_stage"),
                first_seen=entry["published"],
                priority_boost=lifecycle["priority_boost"],
            )
            if feature_event.is_progression:
                progression_summary = tracker.get_progression_summary(
                    lifecycle["slug"]
                )

        draft_post = generate_draft(
            item=item,
            score=entry["score"],
            llm_config=cfg.llm.model_dump(),
            feature_event=feature_event,
            progression_summary=progression_summary,
        )

        if draft_post:
            path = save_draft_to_file(draft_post, output_dir)
            click.echo(f"  Standalone [{entry['score']}]: {path.name}")
            drafted += 1
            from src import StateStore

            store = store or StateStore()
            store.mark_seen(
                item.normalized_url, item.title_hash, item.source_feed
            )
        else:
            click.echo(f"  Skipped (generation failed): {item.title}")

    # Consolidate all lower-significance items into a roundup
    if len(roundup_entries) >= 1:
        roundup_items = []
        for entry in roundup_entries:
            item = NewsItem.from_candidate(entry)
            roundup_items.append((item, entry["score"]))

        click.echo(
            f"  Consolidating {len(roundup_items)} items into roundup..."
        )
        roundup = generate_roundup_draft(roundup_items, cfg.llm.model_dump())

        if roundup:
            if all(entry.get("content_focus", "all") == "ai-ml" for entry in roundup_entries):
                roundup.draft_id += "-ai-ml"
                roundup.title = "AI/ML News Roundup"
            path = save_roundup_to_file(roundup, output_dir)
            click.echo(f"  Roundup: {path.name}")
            drafted += 1
            from src import StateStore

            store = store or StateStore()
            for item, _ in roundup_items:
                store.mark_seen(
                    item.normalized_url, item.title_hash, item.source_feed
                )
        else:
            click.echo("  Roundup generation failed")

    click.echo(f"Generated {drafted} drafts")


@main.command()
@click.option("--config", default="config.yaml", help="Path to config file.")
@click.option("--drafts-dir", default="drafts", help="Directory containing drafts.")
@click.option("--dry-run", is_flag=True, help="Validate but do not publish.")
def publish(config: str, drafts_dir: str, dry_run: bool) -> None:
    """Publish approved drafts to LinkedIn."""
    import frontmatter

    from src import StateStore
    from src.feeds import load_config
    from src.linkedin.client import LinkedInClient
    from src.linkedin.publisher import publish_post

    cfg = load_config(config)
    store = StateStore()
    client = LinkedInClient()
    effective_dry_run = dry_run or cfg.publish.dry_run

    # Find all draft files with publish: true
    drafts_path = Path(drafts_dir)
    if not drafts_path.exists():
        click.echo("No drafts directory found.")
        return

    published = 0
    skipped = 0

    for md_file in sorted(drafts_path.rglob("*.md")):
        if md_file.name == ".gitkeep":
            continue

        try:
            post = frontmatter.load(str(md_file))
        except Exception:
            logger.warning("Could not parse frontmatter: %s", md_file)
            continue

        draft_id = post.metadata.get("draft_id", md_file.stem)

        # Label-based approval: if the publish workflow was triggered,
        # the PR was merged with approve-post label. All drafts should publish.
        # Frontmatter publish:false is no longer checked.

        # Schedule gate: skip drafts scheduled for the future
        scheduled_for = post.metadata.get("scheduled_for", "")
        if scheduled_for:
            from datetime import date
            try:
                sched_date = date.fromisoformat(str(scheduled_for))
                if sched_date > date.today():
                    click.echo(f"  Not yet scheduled: {draft_id} (scheduled for {sched_date})")
                    skipped += 1
                    continue
            except ValueError:
                pass

        # Check freshness
        from datetime import UTC, datetime, timedelta
        generated_at = post.metadata.get("generated_at", "")
        if generated_at:
            try:
                gen_date = datetime.fromisoformat(generated_at)
                if datetime.now(UTC) - gen_date > timedelta(days=cfg.publish.max_age_days):
                    if not post.metadata.get("force_publish", False):
                        click.echo(f"  Skipped (stale): {draft_id}")
                        skipped += 1
                        continue
            except ValueError:
                pass

        text = post.content

        # Ensure proper line breaks for LinkedIn rendering
        text = re.sub(r'([.!?])([A-Z])', r'\1\n\n\2', text)
        text = re.sub(r'([^\n])\n(- )', r'\1\n\n\2', text)

        if effective_dry_run:
            if store.find_duplicate(text, draft_id):
                click.echo(f"  DRY RUN: duplicate would be skipped: {draft_id}")
                skipped += 1
                continue
            publish_post(
                client, store, draft_id, text, post.metadata, dry_run=True, image_mode=cfg.publish.image_mode,
            )
            click.echo(f"  DRY RUN: {draft_id} ({len(text)} chars)")
            click.echo("  --- Post body ---")
            click.echo(text)
            click.echo("  --- End post body ---")
            published += 1
            continue

        try:
            urn = publish_post(
                client, store, draft_id, text, post.metadata, image_mode=cfg.publish.image_mode,
            )
            if urn:
                # Close lifecycle loop
                from src.feeds.tracker import FeatureTracker
                tracker = FeatureTracker()
                feature_slug = post.metadata.get("feature_slug", "")
                lifecycle_stage = post.metadata.get("lifecycle_stage", "")
                if feature_slug and lifecycle_stage:
                    tracker.mark_posted(feature_slug, lifecycle_stage)

                click.echo(f"  Published: {draft_id} -> {urn}")
                published += 1
            else:
                click.echo(f"  Skipped duplicate: {draft_id}")
                skipped += 1
        except Exception:
            logger.exception("Failed to publish: %s", draft_id)
            raise

    click.echo(f"Published {published} posts, skipped {skipped}")

    if not effective_dry_run and published > 0:
        store.update_token_timestamp()


@main.command(name="draft-topic")
@click.option("--config", default="config.yaml", help="Path to config file.")
@click.option("--topics-file", default="content-topics.yaml", help="Path to content topics file.")
@click.option("--output-dir", default="drafts", help="Output directory for drafts.")
@click.option("--id", "topic_id", default=None, help="Generate draft for a specific topic ID.")
@click.option("--topic", "free_topic", default=None, help="Generate draft from free-text topic.")
@click.option("--days-ahead", default=7, help="Generate drafts for topics scheduled within N days.")
def draft_topic(
    config: str,
    topics_file: str,
    output_dir: str,
    topic_id: str | None,
    free_topic: str | None,
    days_ahead: int,
) -> None:
    """Generate LinkedIn post drafts from content topics."""
    from datetime import date, timedelta

    import yaml

    from src.drafts.drafter import generate_topic_draft, save_topic_draft_to_file
    from src.feeds import load_config

    cfg = load_config(config)

    if free_topic:
        # Ad-hoc topic generation - clean up title for PR/display
        # Use first sentence or first 80 chars as the title
        clean_title = free_topic.split(".")[0].split("\n")[0][:80].strip()
        if not clean_title:
            clean_title = free_topic[:80].strip()
        topic = {
            "id": "adhoc-" + clean_title[:30].lower().replace(" ", "-"),
            "title": clean_title,
            "pattern": "lessons",
            "pillar": "cloud-architecture",
            "scheduled_for": str(date.today()),
            "notes": free_topic,  # Full prompt goes in notes for the LLM
        }
        click.echo(f"Generating draft for: {free_topic}")
        draft = generate_topic_draft(topic, cfg.llm.model_dump())
        if draft:
            path = save_topic_draft_to_file(draft, output_dir)
            click.echo(f"  Drafted: {path.name}")
        else:
            click.echo("  Failed to generate draft")
        return

    # Load content topics
    topics_path = Path(topics_file)
    if not topics_path.exists():
        click.echo(f"Topics file not found: {topics_path}")
        sys.exit(1)

    with open(topics_path, encoding="utf-8") as f:
        topics_data = yaml.safe_load(f)

    topics = topics_data.get("topics", [])
    if not topics:
        click.echo("No topics found in topics file.")
        return

    # Filter to target topics
    if topic_id:
        targets = [t for t in topics if t["id"] == topic_id]
        if not targets:
            click.echo(f"Topic not found: {topic_id}")
            sys.exit(1)
    else:
        # Generate for planned topics within days_ahead
        cutoff = date.today() + timedelta(days=days_ahead)
        targets = []
        for t in topics:
            if t.get("status") != "planned":
                continue
            sched = t.get("scheduled_for", "")
            if sched:
                try:
                    sched_date = date.fromisoformat(str(sched))
                    if sched_date <= cutoff:
                        targets.append(t)
                except ValueError:
                    pass

    if not targets:
        click.echo("No topics to draft (none scheduled within window or all already drafted).")
        return

    click.echo(f"Generating drafts for {len(targets)} topics...")
    drafted = 0

    for topic in targets:
        click.echo(f"  Topic: {topic['title']}")
        draft = generate_topic_draft(topic, cfg.llm.model_dump())
        if draft:
            path = save_topic_draft_to_file(draft, output_dir)
            click.echo(f"    Drafted: {path.name}")
            drafted += 1

            # Update status in topics file
            topic["status"] = "drafted"
            topic["draft_id"] = draft.draft_id
        else:
            click.echo("    Failed to generate draft")

    # Save updated topics file
    if drafted > 0:
        with open(topics_path, "w", encoding="utf-8") as f:
            yaml.dump(topics_data, f, default_flow_style=False, allow_unicode=True, sort_keys=False)
        click.echo(f"Updated {topics_path} with draft statuses")

    click.echo(f"Generated {drafted}/{len(targets)} topic drafts")


def _group_repos_by_week(repos: list[dict]) -> dict[tuple[int, int], list[dict]]:
    """Group repos by (iso_year, iso_week) based on created_at."""
    from datetime import datetime

    groups: dict[tuple[int, int], list[dict]] = {}
    for repo in repos:
        created_str = repo.get("created_at") or ""
        if not created_str:
            continue  # Skip repos with no creation date
        try:
            created = datetime.fromisoformat(created_str.replace("Z", "+00:00"))
            key = created.isocalendar()[:2]  # (year, week)
        except (ValueError, AttributeError):
            continue  # Skip repos with invalid dates
        groups.setdefault(key, []).append(repo)
    return groups


def _is_current_week_ready(today=None) -> bool:
    """Current week is only ready to draft on Friday or later."""
    from datetime import date as _date

    today = today or _date.today()
    return today.weekday() >= 4  # Friday = 4


def _fetch_readme(full_name: str) -> str:
    """Fetch README excerpt for a repo."""
    import requests as req

    try:
        token = (os.environ.get("COPILOT_GITHUB_TOKEN")
                 or os.environ.get("GH_TOKEN")
                 or os.environ.get("GITHUB_TOKEN"))
        hdrs: dict[str, str] = {"Accept": "application/vnd.github.raw+json"}
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        r2 = req.get(
            f"https://api.github.com/repos/{full_name}/readme",
            headers=hdrs,
            timeout=15,
        )
        if r2.status_code == 200:
            return r2.text[:1500]
    except Exception:
        pass
    return ""


@main.command(name="draft-repo")
@click.option("--config", default="config.yaml", help="Path to config file.")
@click.option("--output-dir", default="drafts", help="Output directory.")
@click.option("--repo", default=None, help="Specific repo (owner/name) to draft about.")
def draft_repo(config: str, output_dir: str, repo: str | None) -> None:
    """Generate showcase drafts for newly created GitHub repos.

    When multiple repos are created in the same ISO week, they are consolidated
    into a single weekly showcase post. The current week only drafts on Friday
    or later (Mon-Thu repos are buffered). Use --repo to always draft individually.
    """
    from datetime import date

    import requests as req

    from src.drafts.drafter import generate_topic_draft, save_topic_draft_to_file
    from src.feeds import load_config
    from src.feeds.repo_monitor import check_new_repos, mark_repo_known

    cfg = load_config(config)

    # --repo flag: always draft individually
    if repo:
        token = os.environ.get("COPILOT_GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        headers: dict[str, str] = {"Accept": "application/vnd.github+json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        resp = req.get(
            f"https://api.github.com/repos/{repo}",
            headers=headers,
            timeout=30,
        )
        if resp.status_code != 200:
            click.echo(f"Repo not found: {repo}")
            return
        r = resp.json()
        repo_info = {
            "name": r.get("name", ""),
            "full_name": r.get("full_name", ""),
            "description": r.get("description", "") or "",
            "html_url": r.get("html_url", ""),
            "language": r.get("language", "") or "",
            "created_at": r.get("created_at", ""),
        }
        readme_text = _fetch_readme(repo_info["full_name"])
        topic = {
            "id": f"repo-{repo_info['name']}",
            "title": f"New repo: {repo_info['name']} - {repo_info['description'][:80]}",
            "pattern": "showcase",
            "pillar": "iac-devops",
            "scheduled_for": str(date.today()),
            "notes": (
                f"New GitHub repo: {repo_info['full_name']}\n"
                f"Description: {repo_info['description']}\n"
                f"Language: {repo_info['language']}\n"
                f"URL: {repo_info['html_url']}\n"
                f"README excerpt: {readme_text[:500]}"
            ),
        }
        click.echo(f"  Drafting: {repo_info['full_name']}")
        draft = generate_topic_draft(topic, cfg.llm.model_dump())
        if draft:
            path = save_topic_draft_to_file(draft, output_dir)
            click.echo(f"    Saved: {path.name}")
            mark_repo_known(repo_info["full_name"])
        else:
            click.echo(f"    Failed to generate draft for {repo_info['full_name']}")
        return

    # Auto-detect mode: group by week and consolidate
    new_repos = check_new_repos()
    if not new_repos:
        click.echo("No new repos found.")
        return

    click.echo(f"Found {len(new_repos)} new repo(s)")

    current_week = date.today().isocalendar()[:2]
    week_groups = _group_repos_by_week(new_repos)

    for (year, week), repos_in_week in sorted(week_groups.items()):
        # Buffer current week until Friday
        if (year, week) == current_week and not _is_current_week_ready():
            click.echo(
                f"  Week {year}-W{week:02d}: {len(repos_in_week)} repo(s) buffered"
                " (current week, not Friday yet)"
            )
            continue

        if len(repos_in_week) == 1:
            # Single repo: draft individually
            repo_info = repos_in_week[0]
            readme_text = _fetch_readme(repo_info["full_name"])
            topic = {
                "id": f"repo-{repo_info['name']}",
                "title": f"New repo: {repo_info['name']} - {repo_info['description'][:80]}",
                "pattern": "showcase",
                "pillar": "iac-devops",
                "scheduled_for": str(date.today()),
                "notes": (
                    f"New GitHub repo: {repo_info['full_name']}\n"
                    f"Description: {repo_info['description']}\n"
                    f"Language: {repo_info['language']}\n"
                    f"URL: {repo_info['html_url']}\n"
                    f"README excerpt: {readme_text[:500]}"
                ),
            }
            click.echo(f"  Drafting: {repo_info['full_name']}")
            draft = generate_topic_draft(topic, cfg.llm.model_dump())
            if draft:
                path = save_topic_draft_to_file(draft, output_dir)
                click.echo(f"    Saved: {path.name}")
                mark_repo_known(repo_info["full_name"])
            else:
                click.echo(f"    Failed to generate draft for {repo_info['full_name']}")
        else:
            # 2+ repos: consolidated weekly showcase
            readme_excerpts = []
            for ri in repos_in_week:
                readme = _fetch_readme(ri["full_name"])
                if readme:
                    readme_excerpts.append(f"### {ri['name']}\n{readme[:500]}")

            topic = {
                "id": f"repo-week-{year}-W{week:02d}",
                "title": "Repos I open-sourced this week",
                "pattern": "showcase",
                "pillar": "iac-devops",
                "scheduled_for": str(date.today()),
                "notes": "\n".join([
                    f"- {ri['name']}: {ri['description'][:100]} ({ri['html_url']})"
                    for ri in repos_in_week
                ]) + "\n\nREADME excerpts:\n" + "\n".join(readme_excerpts),
            }

            click.echo(f"  Consolidating {len(repos_in_week)} repos for week {year}-W{week:02d}")
            draft = generate_topic_draft(topic, cfg.llm.model_dump())
            if draft:
                path = save_topic_draft_to_file(draft, output_dir)
                click.echo(f"    Saved: {path.name}")
                for ri in repos_in_week:
                    mark_repo_known(ri["full_name"])
            else:
                click.echo(f"    Failed to generate consolidated draft for week {year}-W{week:02d}")


@main.command(name="import-history")
@click.argument("history_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def import_history(history_file: Path) -> None:
    """Import a JSON list of older post bodies for duplicate checks (no API calls)."""
    from src import StateStore
    from src.drafts.duplicates import content_fingerprint

    entries = json.loads(history_file.read_text(encoding="utf-8"))
    if not isinstance(entries, list) or any(
        not isinstance(entry, dict) or not isinstance(entry.get("body"), str) or not entry["body"].strip()
        for entry in entries
    ):
        raise click.ClickException('History must be a JSON list of objects with nonempty "body" strings')
    store = StateStore()
    for entry in entries:
        body = entry["body"]
        draft_id = "imported-" + content_fingerprint(body)
        store.mark_published(
            draft_id, entry.get("linkedin_urn", ""), entry.get("source_url", ""),
            summary=body[:200], body=body,
        )
    click.echo(f"Imported {len(entries)} historical posts. Persist data/published.json on the state branch.")


@main.command(name="reconcile-post")
@click.argument("draft_id")
@click.option("--published-urn", help="Verified LinkedIn URN of the already-published post.")
@click.option("--confirmed-not-published", is_flag=True, help="Only after verifying that the post does not exist.")
@click.option("--confirmed-published", is_flag=True, help="Post is visible on the profile but its URN is unavailable.")
def reconcile_post(
    draft_id: str, published_urn: str | None, confirmed_not_published: bool, confirmed_published: bool = False,
) -> None:
    """Resolve an ambiguous API outcome after checking the LinkedIn profile."""
    from src import StateStore
    from src.linkedin.publisher import checkpoint_history

    store = StateStore()
    entry = store.load_published().get(draft_id)
    if (
        not entry
        or sum((bool(published_urn), confirmed_not_published, confirmed_published)) != 1
        or (published_urn and not published_urn.startswith("urn:li:"))
    ):
        raise click.ClickException("Choose exactly one verified outcome for an existing pending draft")
    if confirmed_published:
        try:
            store.confirm_published_post(draft_id)
        except ValueError as error:
            raise click.ClickException(str(error)) from error
        checkpoint_history()
        click.echo(f"Confirmed published: {draft_id}. Verified manually; LinkedIn URN remains unavailable.")
        return
    if entry.get("status") != "pending":
        raise click.ClickException("Only a pending draft can be reconciled")
    if published_urn:
        store.mark_published(draft_id, published_urn, entry.get("source_url", ""), body=entry["body"])
    else:
        store.release_pending_post(draft_id)
    checkpoint_history()
    click.echo(f"Reconciled {draft_id}.")


@main.command(name="refresh-drafts")
def refresh_drafts() -> None:
    """Generate new, unapproved replacements for duplicate posts."""
    from datetime import UTC, datetime

    from src import StateStore
    from src.drafts.drafter import generate_draft, generate_topic_draft, save_draft_to_file, save_topic_draft_to_file
    from src.feeds import load_config
    from src.feeds.fetcher import NewsItem

    store = StateStore()
    path = store.data_dir / "refresh-requests.json"
    if not path.exists():
        click.echo("No duplicate replacements requested.")
        return
    entries = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(entries, dict):
        raise click.ClickException("Invalid duplicate replacement history")
    cfg = load_config()
    for draft_id, entry in entries.items():
        if entry["status"] != "pending":
            continue
        title = entry["title"]
        if entry["source_url"]:
            item = NewsItem(
                title=title + " (fresh perspective)", summary=entry["body"],
                link=entry["source_url"], published=datetime.now(UTC),
            )
            draft = generate_draft(item, 12, cfg.llm.model_dump())
            if draft is None:
                raise click.ClickException(f"Failed to generate a unique replacement for {draft_id}")
            draft.draft_id = "replacement-" + draft_id
            save_draft_to_file(draft)
        else:
            draft = generate_topic_draft({
                "id": "replacement-" + draft_id, "title": title, "pattern": "lessons",
                "notes": "Choose a different concrete angle. Do not repeat this old post:\n" + entry["body"],
                "scheduled_for": datetime.now(UTC).date().isoformat(),
            }, cfg.llm.model_dump())
            if draft is None:
                raise click.ClickException(f"Failed to generate a unique replacement for {draft_id}")
            save_topic_draft_to_file(draft)
        entry["status"] = "drafted"
        store._save(path, entries)
        click.echo(f"Fresh draft generated for {draft_id}; approval and merge are required.")


@main.command(name="email-digest")
@click.option("--config", default="config.yaml", help="Path to config file.")
def email_digest(config: str) -> None:
    """Send email digest of scored news items to configured recipients."""
    from src.email_digest import send_digest

    success = send_digest()
    if success:
        click.echo("Digest sent successfully")
    else:
        click.echo("Digest not sent (check EMAIL_RECIPIENTS and SMTP config)")


@main.command(name="publish-scheduled")
@click.option("--config", default="config.yaml")
@click.option("--drafts-dir", default="drafts")
@click.option("--dry-run", is_flag=True)
def publish_scheduled(config: str, drafts_dir: str, dry_run: bool) -> None:
    """Publish posts that are due from the schedule queue."""
    from src.feeds import load_config
    from src.publish_queue import get_due_posts, mark_failed, mark_published

    cfg = load_config(config)
    dry_run = dry_run or cfg.publish.dry_run

    due = get_due_posts()
    if not due:
        click.echo("No scheduled posts due.")
        return

    click.echo(f"Found {len(due)} scheduled post(s) due")

    for entry in due:
        draft_path = Path(entry["draft_path"])
        if not draft_path.exists():
            click.echo(f"  Draft not found: {draft_path}")
            if not dry_run:
                mark_failed(entry["draft_id"], "Draft file not found")
            continue
        if entry.get("content_sha256"):
            import hashlib

            if hashlib.sha256(draft_path.read_bytes()).hexdigest() != entry["content_sha256"]:
                message = f"Queued draft changed after approval: {entry['draft_id']}"
                if not dry_run:
                    mark_failed(entry["draft_id"], message)
                raise click.ClickException(message)

        click.echo(f"  Publishing: {entry['draft_id']}")
        try:
            import frontmatter

            from src import StateStore
            from src.linkedin.client import LinkedInClient
            from src.linkedin.publisher import publish_post

            post = frontmatter.load(str(draft_path))
            body = post.content.strip()

            # Ensure proper line breaks for LinkedIn rendering
            body = re.sub(r'([.!?])([A-Z])', r'\1\n\n\2', body)
            body = re.sub(r'([^\n])\n(- )', r'\1\n\n\2', body)

            client = LinkedInClient()
            store = StateStore()
            urn = publish_post(
                client, store, entry["draft_id"], body, post.metadata,
                dry_run=dry_run, image_mode=cfg.publish.image_mode,
            )
            if dry_run:
                if store.find_duplicate(body, entry["draft_id"]):
                    click.echo(f"    DRY RUN: duplicate would be skipped: {draft_path}")
                else:
                    click.echo(f"    DRY RUN: would publish {draft_path}")
                continue
            if not urn:
                from src.publish_queue import mark_duplicate

                mark_duplicate(entry["draft_id"])
                click.echo("    Duplicate skipped; fresh draft requested for approval.")
                continue
            mark_published(entry["draft_id"])
            click.echo(f"    Published: {urn}")
        except Exception as e:
            mark_failed(entry["draft_id"], str(e))
            raise
            click.echo(f"    Failed: {e}")


@main.command()
def preflight() -> None:
    """Validate LinkedIn API access and token semantics."""
    import subprocess
    subprocess.run([sys.executable, "scripts/linkedin_preflight.py"], check=False)


if __name__ == "__main__":
    main()
