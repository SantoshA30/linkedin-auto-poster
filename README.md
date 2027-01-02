# LinkedIn Auto-Poster

Automatically generate and publish LinkedIn posts from industry news, powered by AI.

This tool turns cloud and AI/ML news into source-grounded LinkedIn posts. Scheduled
news runs publish automatically without approval; editorial draft PRs require
production reviewer approval after merge.

It was built for Azure/cloud news, but the feeds, scoring keywords, and voice profile are all configurable. You can adapt it for frontend development, data science, security, DevOps, or any other niche.

## How It Works

```mermaid
flowchart TD
    A[RSS feeds and GitHub releases] --> B[Filter, score, and deduplicate]
    B --> C[Research article and verify claims]
    B -. topic drafts skip research .-> D[Draft in configured voice]
    C --> D
    D --> E[GPT-4.1 drafts; Claude Haiku 4.5 critiques]
    E --> F[Sanitize, validate, and check duplicates]
    F --> G{Publishing path}
    G -->|Weekdays, up to 1 post| H[Automatic publishing]
    G -->|Editorial| I[GitHub PR review and merge]
    I --> J[Production reviewer approval]
    J --> K{Publish now or queue}
    H --> L[LinkedIn UGC Posts API]
    K -->|Now| L
    K -->|Scheduled| M[Hourly scheduled-post check]
    M --> L
    L --> N[Save publishing state]
```

News is collected and ranked by keyword rules. News drafts use the research agent; topic drafts skip research. Generated posts are sanitized and checked for length, hashtags, banned phrases, PII, blocked names, URLs, and duplicates. Invalid drafts get one retry. Scheduled news can publish automatically on weekdays at 03:30 UTC (9:00 AM IST); editorial drafts go through PR review and production approval. Approved posts can be published immediately or queued for a scheduled time.

### Capabilities and ML

| Capability | Where it is used |
|---|---|
| Feed collection and relevance scoring | `src/feeds/fetcher.py`, `src/feeds/filter.py`; deterministic RSS/release handling and keyword rules |
| Source research | `src/feeds/research_agent.py`, `src/feeds/research_tools.py`; article fetch, Microsoft Learn search, Terraform resource checks |
| Drafting and critique | `src/drafts/drafter.py`, `src/drafts/copilot_client.py`; GPT-4.1 writes and Claude Haiku 4.5 critiques through the Copilot SDK |
| Safety, formatting, and duplicate checks | `src/drafts/validator.py`, `src/drafts/duplicates.py`; code-based checks before saving or publishing |
| Publishing and scheduling | `src/linkedin/`, `src/publish_queue.py`; LinkedIn API posts and approved scheduled posts |
| Optional Copilot writer skill | `examples/copilot-writer-skill.md`; install manually for Copilot CLI writing, not used by the app's automated pipeline |

**Do we use ML?** Yes: GPT-4.1 and Claude Haiku 4.5 are machine-learning language models used for research assistance, drafting, and critique. The project does not train its own model or use a custom ML classifier; news scoring is rule-based. The optional writer skill is a set of writing instructions, not an ML model, and is not part of the automated pipeline.

### Adapting for Your Use Case

This is not Azure-specific. Update `config.yaml` with your feeds and keywords, and `src/drafts/voice_profile.md` with your writing style.

| Use Case | Example Feeds | Scoring Keywords |
|---|---|---|
| Azure/Cloud (default) | Azure Blog, K8s, Terraform | AKS, Landing Zone, Bicep |
| Frontend Dev | React Blog, CSS-Tricks, Smashing | React, Next.js, CSS |
| Data Science | Papers With Code, Towards DS | PyTorch, LLM, MLOps |
| Security | Krebs on Security, The Hacker News | CVE, Zero-day, SIEM |
| DevOps | DORA blog, CNCF, DevOps.com | CI/CD, GitOps, Platform |

## Prerequisites

| Requirement | Why | How to Get | Notes |
|---|---|---|---|
| Python 3.12+ | Runtime | [python.org](https://python.org) | 3.13+ also works |
| GitHub account | PR workflow, Actions, API | [github.com](https://github.com) | Free tier works |
| GitHub Copilot subscription | AI model access via Copilot SDK | [github.com/features/copilot](https://github.com/features/copilot) | Required for Claude/GPT access. Individual, Business, or Enterprise plan. |
| LinkedIn Developer App | Posting to LinkedIn | [developer.linkedin.com](https://developer.linkedin.com) | Requires a LinkedIn company page. "Share on LinkedIn" product must be approved. |
| Git | Version control | [git-scm.com](https://git-scm.com) | |

> **Note:** The AI models (GPT-4.1, Claude Haiku 4.5) are accessed through the GitHub Copilot SDK  - you do not need separate OpenAI or Anthropic API keys.

## LinkedIn Developer App Setup

Setting up a LinkedIn developer app is the most involved step. Here's a walkthrough:

1. **Create the app** at [developer.linkedin.com/apps](https://developer.linkedin.com/apps). Click "Create app."
2. **Company page required**  - LinkedIn requires every developer app to be associated with a company page. If you don't have one, create a LinkedIn company page first (you can use your personal brand name).
3. **Auth tab**  - After creating the app, go to the **Auth** tab and add `http://localhost:8080/callback` as an authorized redirect URL.
4. **Products tab**  - Request access to:
   - **Share on LinkedIn** (required for posting)
   - **Sign In with LinkedIn using OpenID Connect** (required for authentication)
5. **Wait for approval**  - Product access can take a few hours to a few days. You can check the status on the Products tab.
6. **Copy credentials**  - From the **Auth** tab, copy your **Client ID** and **Client Secret**. You'll need these for the `.env` file.

> **Warning:** LinkedIn's API access can be restrictive. The "Share on LinkedIn" product is required for posting. If your app doesn't have it approved, the publish step will fail with a 403 error.

## Quick Start

### 1. Fork and clone

> **First:** Click the **Fork** button at the top-right of this repo to create your own copy. All commands below assume you're working from your fork.

**Linux / macOS:**
```bash
git clone https://github.com/<your-github-username>/linkedin-auto-poster.git
cd linkedin-auto-poster
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

**Windows:**
```powershell
git clone https://github.com/<your-github-username>/linkedin-auto-poster.git
cd linkedin-auto-poster
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Replace `<your-github-username>` with your actual GitHub username (the one you see at `github.com/<your-github-username>`).

`requirements.txt` pins package versions and hashes. The Copilot SDK has separate
Windows, Linux, and macOS wheels, so the lockfile must include the verified PyPI
hashes for every supported platform, not just the machine used to generate it.
When updating dependencies, regenerate with Python 3.12 and pip-tools:

```bash
python -m piptools compile --generate-hashes --output-file=requirements.txt requirements.in
```

Review and commit the generated hashes. Do not disable hash checking to resolve
an installation mismatch.

For targeted security updates, keep unrelated pins unchanged and update both
lockfiles. For example, the fixes for the reported certifi, idna, and urllib3
advisories are:

```bash
python -m piptools compile --generate-hashes --output-file=requirements.txt --upgrade-package certifi==2026.10.18 --upgrade-package idna==3.15 --upgrade-package urllib3==2.8.0 requirements.in
uv lock --upgrade-package certifi==2026.10.18 --upgrade-package idna==3.15 --upgrade-package urllib3==2.8.0
```

Verify that the SDK's cross-platform hashes remain present, then run the Security
Scan workflow. Keep `pip-audit --strict` enabled; do not ignore these advisories.

### 2. Initialize workspace

```bash
python scripts/init.py
```

This copies the example configs to their working locations:
- `config.example.yaml` → `config.yaml`
- `.env.example` → `.env`
- `content-topics.example.yaml` → `content-topics.yaml`

### 3. Configure your settings

Edit `config.yaml`:
- Set `author_name` to your name
- Add RSS feeds for your industry
- Adjust `filter.include_keywords` and `filter.exclude_keywords`
- Set `filter.standalone_threshold` (default 12  - lower for more standalone posts)
- Optionally add GitHub repos to monitor under `github_releases`

Edit `.env`:
- Add your LinkedIn credentials (`LINKEDIN_CLIENT_ID`, `LINKEDIN_CLIENT_SECRET`)
- Add your GitHub token (`GITHUB_TOKEN`)
- Set `GITHUB_USER` to your GitHub username (for repo monitoring)

### 4. Customize your voice

Edit `src/drafts/voice_profile.md`:
- Replace all `[YOUR NAME]` placeholders with your name
- Replace `[YOUR ROLE]` with your job title
- Replace `[YOUR COMPANY]` with your employer
- Replace `[X]` years with your actual experience
- Update the topic pillars, hashtags, and technical examples
- Add your own writing quirks and patterns

**Minimum changes to get started (change these 8 things first):**
1. `[YOUR NAME]`  - your actual name (appears ~15 times)
2. `[YOUR ROLE]`  - your job title
3. `[YOUR COMPANY]`  - your employer
4. `[X]` years  - your experience
5. Hashtags list (line 102)  - pick tags for YOUR niche
6. Topic pillars (line 117-120)  - YOUR content areas
7. Technical examples (line 82-84)  - tools YOU actually use
8. CTA patterns (line 109-112)  - YOUR repo URL

Everything else can stay as-is for your first draft. Refine later.

The more specific you are, the more human your posts will sound. Study your own emails, messages, and existing posts for patterns.

### 5. Get LinkedIn access token

```bash
python scripts/linkedin_setup.py
```

This opens your browser for LinkedIn authorization, captures the callback, exchanges the auth code for an access token, verifies it works, and updates your `.env` file.

To also set the GitHub Actions secret automatically:
```bash
python scripts/linkedin_setup.py --set-secret
```

### 6. Authenticate for AI (local development)

The Copilot SDK needs authentication to generate drafts. For local development, choose one:

**Option A: GitHub CLI (recommended)**
```bash
gh auth login
copilot auth login
```

**Option B: Environment variable**
Add to your `.env`:
```
COPILOT_GITHUB_TOKEN=your_fine_grained_pat_here
```
See the [PAT creation steps](#a-add-secrets) for how to create this token.

**Option C: Copilot CLI login**
```bash
copilot auth login
```
Follow the browser prompts.

Without authentication, `python main.py draft` will fail with "All models failed".

### 7. Test it

```bash
# Fetch and score news (creates data/candidates.json)
python main.py fetch

# Generate AI drafts (creates files in drafts/)
python main.py draft

# Check LinkedIn auth health
python main.py preflight

# Preview what would be posted (shows full post body)
python main.py publish --dry-run
```

### 8. Set up GitHub Actions (optional but recommended)

GitHub Actions automates the full pipeline  - fetch, draft, PR creation, and publishing. Here's how to set it up:

Under **Settings > Actions > General > Workflow permissions**, enable
**Allow GitHub Actions to create and approve pull requests** so Fetch and Draft
can create draft PRs. The workflows declare their required write permissions;
the repository's default workflow permissions can remain read-only.

#### a. Add secrets

Go to your repo on GitHub → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**. Add these three:

| Secret name | Value | Where to find it |
|---|---|---|
| `LINKEDIN_CLIENT_ID` | Your LinkedIn app client ID | LinkedIn Developer Portal → Auth tab |
| `LINKEDIN_CLIENT_SECRET` | Your LinkedIn app client secret | LinkedIn Developer Portal → Auth tab |
| `LINKEDIN_ACCESS_TOKEN` | Your OAuth access token | Output of `python scripts/linkedin_setup.py` |
| `COPILOT_GITHUB_TOKEN` | A GitHub PAT with `copilot` scope | [github.com/settings/tokens](https://github.com/settings/tokens) |

> **Important: Copilot SDK authentication.** The automatic `GITHUB_TOKEN` provided by Actions does NOT have Copilot API access. You must create a Personal Access Token (PAT) and store it as `COPILOT_GITHUB_TOKEN`. The SDK reads this env var automatically. See [Copilot SDK auth docs](https://docs.github.com/en/copilot/how-tos/copilot-sdk/authenticate-copilot-sdk/authenticate-copilot-sdk) for details.
>
> **How to create the token (fine-grained PAT):**
> 1. Go to [github.com/settings/personal-access-tokens/new](https://github.com/settings/personal-access-tokens/new)
> 2. **Token name:** e.g. `linkedin-poster-copilot`
> 3. **Expiration:** choose your preference (90 days recommended, or no expiration)
> 4. **Repository access:** "Only select repositories" and pick your fork of this repo
> 5. **Account permissions** (NOT repository permissions):
>    - **GitHub Copilot** section: enable **Copilot Requests** (Read access)
> 6. Click **Generate token** and copy the `github_pat_...` value
> 7. In your repo: **Settings** -> **Secrets and variables** -> **Actions** -> **New repository secret**
>    - Name: `COPILOT_GITHUB_TOKEN`
>    - Value: paste the token
>
> **Requirements:** You must have an active GitHub Copilot subscription (Individual, Business, or Enterprise).

#### b. (Optional) Add blocked names

If you want content safety to block specific company/customer names from appearing in posts:
- Go to **Settings** → **Secrets and variables** → **Actions** → **New repository secret**
- Name: `BLOCKED_NAMES`, Value: one name per line

#### c. Automatic publishing schedule

`auto-publish.yml` already runs on weekdays at 03:30 UTC (9:00 AM IST):

```yaml
on:
  schedule:
    - cron: '30 3 * * 1-5'  # Weekdays at 03:30 UTC
  workflow_dispatch:         # Manual trigger always available
```

It publishes at most one new news post per run without an environment approval.
A source article that was already published is never used again.
When no fresh news is eligible, it tries recent, previously seen but unpublished sources
(at most seven days old). Every attempt still needs article retrieval, draft
validation and duplicate checks. If none pass, it logs that nothing was published.
Any unresolved `pending` post outcome stops automatic publishing until reconciled.

> **Tip:** Go to **Actions > Auto Publish News > Run workflow** with **dry_run**
> enabled (the manual default) to generate a test post without uploading or posting.
> Uncheck it only when intentionally requesting a live automatic post.

To publish an AI/ML post with an image, select **content_focus: ai-ml** and
**image_mode: card**, then uncheck **dry_run**. A card is an original 1200x630 PNG
with the post title and up to three takeaways; upload failure stops publishing
rather than silently posting text only. **configured** preserves
`publish.image_mode`, and the weekday schedule keeps the configured topic mix
and image-selection defaults. The equivalent CLI is:

```bash
python main.py auto-post --focus ai-ml --image-mode card --max-posts 1
```

Autonomous drafts reject common unsupported personal-experience claims and retry
with factual recommendations. This is a heuristic safety check, not a guarantee
that every generated claim is correct.
Research and drafting share article-text extraction that prefers `article`/`main`
content and removes navigation, headers and footers before truncation; the critic
also receives the fetched article rather than only the RSS excerpt.

#### d. Configure production approval and optional posting labels

Under **Settings > Environments > production**, enable **Required reviewers**
and select the repository owner (or your designated reviewers). Allow self-review
if the owner must approve their own merged PRs. A merged draft-only PR waits for
**Review deployments > Approve and deploy** in its **Publish Approved** run.
Approval is a separate job, so a pending review does not block cron publishing.

Go to your repo → **Issues** → **Labels** → **New label**:
- Name: `approve-post`
- Color: pick any (green suggested)
- Description: "Approve this draft for LinkedIn publishing"

`approve-post` is optional and retained for compatibility. Draft-only merged PRs
request production approval even without it. `post-tomorrow` and `post-monday`
still select queueing after approval; posting labels remain mutually exclusive.

#### e. Create the `linkedin-draft` label

Go to your repo → **Issues** → **Labels** → **New label**:
- Name: `linkedin-draft`
- Color: pick any (blue suggested)
- Description: "Auto-generated LinkedIn draft PR"

This label is automatically added to draft PRs by the workflow.

#### f. How the automation works once set up

```
Weekdays 03:30 UTC: auto-publish.yml
  Fetch -> source research -> draft/critic -> safety/duplicates -> LinkedIn
  No PR or production approval is required.

Manual editorial flow: fetch-and-draft.yml
  Generate draft PR -> review/edit -> merge
  publish-approved.yml verifies draft-only changes
  -> production approval -> publish only this PR's immutable draft content
  -> completion history (or queue for tomorrow/Monday)
```

Publishing workflows create a missing `config.yaml` from
`config.example.yaml` on the runner; an existing config is left unchanged.
Local `config.yaml` is ignored by Git and is not uploaded to GitHub Actions.

`data/` and local `drafts/` remain gitignored. Workflows explicitly force-stage
each selected draft, and `scripts/stage_state.py` stages only persistent state:
`seen.json`, `published.json`, `features.json`, `known_repos.json`,
`pending-posts.json`, `token_refreshed_at.txt`, and `refresh-requests.json`. Transient candidates and
`data/blocked-names.txt` are never staged by this helper.

To schedule a post, add `post-tomorrow` or `post-monday` to a draft-only PR before
merging it. Use only one posting label. **Publish Scheduled Posts** publishes
only queued posts whose scheduled time has arrived; it does not generate drafts.
Its hourly schedule is enabled and does not require another approval for these
already-approved queued posts. A content checksum blocks edits made after approval.

For a safe manual check, open **Actions > Publish Scheduled Posts > Run workflow**
and enable **dry_run**. This previews due posts and skips saving state without
posting to LinkedIn. The option defaults to **false**, preserving real publishing
for normal manual runs.

#### g. Which workflows run by default

These workflows run on every push/PR:
- **tests.yml**  - runs pytest and ruff linting on `ubuntu-latest` by default,
  without an external reusable workflow.
- **security.yml**  - runs pip-audit for dependency vulnerabilities.
- **codeql.yml**  - scans Python code in public repositories only.

Under **Settings > Secrets and variables > Actions > Variables**, set
`RUNS_ON_LINUX_PERSONAL` to `["ubuntu-latest"]` to use GitHub-hosted runners for
Security Scan, CodeQL, and the other workflows that use this variable.

Tests can optionally use `RUNS_ON_LINUX_PUBLIC`, a JSON array of runner labels
such as `["self-hosted","public-linux"]`. This override applies to pushes to
`main` and same-repository PRs with the `safe-to-test-on-self-hosted` label.
Other PRs, including forks, always use `ubuntu-latest`. If you configure a
self-hosted override, keep a matching runner online; otherwise jobs will queue.

All other workflows require secrets or manual setup (see the table below).

### Troubleshooting your first run

| What you see | What's wrong | Fix |
|---|---|---|
| `config.yaml not found` | Local setup missing or an old publishing workflow | Run `python scripts/init.py` locally; use the updated publishing workflows, which bootstrap config on the runner |
| `All models failed` | No Copilot auth | Run `gh auth login` or set `COPILOT_GITHUB_TOKEN` in `.env` |
| `No candidates to draft` | No matching news items | Lower `standalone_threshold` in config.yaml or check your `include_keywords` |
| `Missing LINKEDIN_ACCESS_TOKEN` | Didn't run OAuth setup | `python scripts/linkedin_setup.py` |

## How Scoring Works

Every news item from RSS feeds goes through a scoring pipeline before drafting:

1. **Exclude keywords**  - Any match → item is immediately dropped (score 0)
2. **Include keywords**  - Count how many include keywords appear in the title + summary + categories. Zero matches → dropped.
3. **Update type weight**  - Classified from the text:
   - GA / "generally available" / "launched" → weight 3
   - Public preview → weight 2
   - Retirement / deprecated → weight 2
   - Private preview → weight 1
   - Blog / notice → weight 1
4. **Category double-weighting**  - Keywords found in RSS categories are counted separately and added again (categories are more reliable signals than free text)
5. **Final score** = `type_weight + include_hits + category_hits`
6. **Standalone threshold**  - Items scoring ≥ `standalone_threshold` (default: 12) get their own dedicated post. Items below that go into a weekly roundup post.
7. **High-relevance preview override**  - Public previews matching high-relevance keywords (AKS, Landing Zone, Terraform, AI Foundry, etc.) are promoted to standalone even if below threshold (max 2 per run).
8. **Dedup**  - Items are deduplicated by normalized URL and title hash against the seen state in `data/seen.json`.
9. **Age cutoff**  - Items older than `dedup_window_days` (default: 7) are skipped.

Tune these settings in `config.yaml` under the `filter:` section.

## How the Approval Workflow Works

This approval workflow applies to editorial draft PRs, not automatic news cron runs:

1. **Draft generation**  - The `fetch-and-draft` workflow (or manual `python main.py draft`) generates markdown draft files in the `drafts/` directory.
2. **PR creation**  - One PR is created per draft, with a rich preview in the PR body showing exactly what will be posted.
3. **Review**  - You review the PR. The full post text is visible in the PR description. You can edit the draft by clicking "Files changed" and using the pencil icon.
4. **Posting action** - Optionally use `post-tomorrow` or `post-monday`; no label means immediate publishing after approval.
5. **Merge**  - Merge the PR into `main`.
6. **Approve deployment** - Open **Publish Approved > Review deployments > Approve and deploy**.
7. **Publish** - Only that PR's draft content from its immutable merge commit is published or queued.
8. **File guard** - Code/mixed/deletion-only PRs never request publishing approval or publish.

The approval job waits instead of being skipped for missing `approve-post`.
Queue-only steps and unrelated jobs can still be skipped by design. Scheduled
auto-publishing never shares the approval job's environment.

Drafts that are not approved within 7 days are automatically closed by the workflow.

## Content Calendar

The content calendar (`content-topics.yaml`) lets you schedule opinion and thought-leadership posts on specific dates, separate from the news pipeline.

### Fields

| Field | Required | Description |
|---|---|---|
| `id` | Yes | Unique identifier (used in filenames and status tracking) |
| `title` | Yes | Post topic  - passed to the AI as the writing subject |
| `scheduled_for` | Yes | Date to generate draft (YYYY-MM-DD) |
| `status` | Yes | `planned` / `drafted` / `posted`  - only `planned` topics are drafted |
| `pattern` | Yes | Writing pattern from voice profile: `observation`, `lessons`, `share`, `showcase`, `reflection` |
| `pillar` | Yes | Content category: `cloud-architecture`, `career`, `iac-devops`, `security`, etc. |
| `notes` | No | Free-text guidance for the AI  - describe the angle, key points, or context |

### Usage

```bash
# Draft all planned topics within the next 7 days
python main.py draft-topic

# Draft a specific topic by ID
python main.py draft-topic --id iac-best-practices

# Draft from a free-text topic (no topics file needed)
python main.py draft-topic --topic "Why I switched from Helm to Kustomize"
```

## Voice Profile

The file `src/drafts/voice_profile.md` controls how the AI writes. It defines:

- **Writing patterns**  - How to structure different post types (observation, lessons, share, showcase, reflection)
- **Technical depth**  - What level of specificity to use
- **Formatting rules**  - Up to two relevant simple emojis, no em dashes, hashtag limits, character counts
- **Banned patterns**  - AI-sounding phrases that trigger validation failures
- **Anti-uniformity rules**  - Prevent every post from having the same 4-paragraph structure

The `pattern` field in content topics maps to a section in the voice profile. The AI uses that section to decide the post's structure.

The validator (`src/drafts/validator.py`) enforces these rules programmatically. It catches:
- Banned phrases (50+ AI-sounding patterns)
- Emoji and em/en dashes
- PII (emails, phone numbers, IP addresses, credentials)
- Customer/company names (from `data/blocked-names.txt`)
- URLs from unapproved domains

## Architecture

```
linkedin-auto-poster/
├── src/
│   ├── __init__.py            # StateStore: seen/published state with file locking
│   ├── feeds/                 # News fetching, scoring, research
│   │   ├── __init__.py        # Pydantic config model (AppConfig)
│   │   ├── fetcher.py         # RSS feed fetcher with retry + normalization
│   │   ├── filter.py          # Relevance scoring, dedup, threshold routing
│   │   ├── article_fetcher.py # Full article content extraction via HTTP
│   │   ├── research_agent.py  # Copilot SDK agentic research (tools enabled)
│   │   ├── research_tools.py  # Tool definitions: article fetch, Learn search, Terraform verify
│   │   ├── github_releases.py # GitHub Releases tracking (new versions)
│   │   ├── repo_monitor.py    # New repo detection (for showcase posts)
│   │   └── tracker.py         # Feature lifecycle tracking (preview → GA → deprecated)
│   ├── drafts/                # Post generation and validation
│   │   ├── __init__.py
│   │   ├── drafter.py         # Dual-model AI pipeline (draft + critique + validate)
│   │   ├── copilot_client.py  # Copilot SDK wrapper (raw generation, no tools)
│   │   ├── validator.py       # Content safety: banned phrases, PII, anti-AI detection
│   │   └── voice_profile.md   # Your writing style guide (customize this!)
│   └── linkedin/              # Publishing
│       ├── __init__.py
│       └── client.py          # LinkedIn API client: OAuth, token refresh, post creation
├── main.py                    # CLI entry point (click commands)
├── config.example.yaml        # Configuration template
├── content-topics.example.yaml # Content calendar template
├── .env.example               # Environment variables template
├── scripts/
│   ├── init.py                # Workspace initializer (copies example configs)
│   ├── linkedin_setup.py      # Interactive OAuth setup (browser-based)
│   ├── linkedin_preflight.py  # Auth validation (credentials + token + API)
│   └── preview_drafts.py      # PR preview generator (markdown for PR body)
├── data/                      # State files (gitignored except structure)
│   ├── seen.json              # Processed article URLs and title hashes
│   ├── published.json         # Published draft metadata (LLM memory)
│   ├── features.json          # Feature lifecycle state
│   ├── known_repos.json       # Known GitHub repos (for new repo detection)
│   └── token_refreshed_at.txt # Last LinkedIn token use timestamp
├── drafts/                    # Generated draft markdown files
├── tests/                     # pytest test suite
└── .github/workflows/
    ├── tests.yml              # Runs pytest + ruff on push/PR
    ├── security.yml           # pip-audit dependency scanning
    ├── fetch-and-draft.yml    # Fetches news, generates drafts, creates PRs
    ├── publish-approved.yml   # Posts approved drafts to LinkedIn on PR merge
    ├── preflight.yml          # Manual LinkedIn auth health check
    ├── token-reminder.yml     # Bi-monthly token expiry alerts
    └── copilot-setup-steps.yml # Copilot coding agent environment setup
```

## GitHub Actions Workflows

### Content, presentation, and uniqueness

**Where posts come from**

- `config.example.yaml` supplies example RSS/Atom sources: Azure Updates,
  Azure Blog, Azure AI and Machine Learning Blog, Microsoft Foundry Blog,
  AWS Machine Learning Blog, Machine Learning Mastery, Kubernetes Blog,
  OpenAI News, Hugging Face Blog, and Google AI Blog.
  The default include keywords cover cloud infrastructure and AI/ML, including
  generative AI, LLMs, inference, fine-tuning, evaluation, RAG, and agentic systems.
  Customize `feeds` and `filter.include_keywords` in your config to change them.
  Existing local `config.yaml` files are not overwritten: copy the new sources
  and keywords into yours. Fresh Actions checkouts bootstrap the updated example.
- `github_releases` adds release notes from selected GitHub repositories (the
  example monitors the AzureRM Terraform provider).
- `content-topics.yaml` / `content-topics.example.yaml` supplies editorial topics.
  Repo showcase drafts come from newly discovered GitHub repositories.
- Fetching normalizes links, filters keywords, scores significance, and tracks
  seen articles and feature lifecycle. High-scoring items get standalone drafts;
  lower-scoring items become roundups.
- The research agent fetches source articles and verifies technical claims using
  Microsoft Learn and Terraform research tools. The Copilot SDK drafts with
  GPT-4.1 and critiques with Claude Haiku 4.5; voice, safety, length, and hashtag
  validation run before a draft PR is created. Editorial topics do not run the
  same article research step: review their technical claims before approval.

For an AI/ML news test, open **Actions → Fetch and Draft → Run workflow** and
select **content_focus: ai-ml**. The default **all** retains the configured topic
mix. AI/ML mode replaces only the news include keywords; configured feeds,
exclusions, score thresholds, age limits, and duplicate checks still apply.
Topic-calendar and repo-showcase steps remain unchanged. The equivalent CLI is
`python main.py fetch --focus ai-ml`, followed by `python main.py draft`.
AI/ML roundups have a distinct draft ID and an **AI/ML News Roundup** PR preview.
Review the source links and draft text before applying a publishing label and
merging; this workflow does not publish to LinkedIn by itself.

**Presentation**

**Publishing diagnostics:** manually run **Actions → Publish Approved → Run workflow**
with **pr_number** empty
to smoke-test feed fetching and validate publishing with `--dry-run`.
Enable **check_image_upload** to additionally register
and upload a diagnostic PNG using the existing LinkedIn secrets. This creates an
unused image asset, not a profile post; diagnostic runs never queue or create posts.
They push state only when explicitly reconciling a manually confirmed published
draft as described below. Image uploads accept only LinkedIn's documented HTTPS
destinations: `api.linkedin.com/mediaUpload/` and `www.linkedin.com/dms-uploads/`.
Other hosts/paths, embedded credentials, nonstandard ports, and redirects are rejected.
Roundup cards and article attachments use the reviewed title and primary source.
Live publishing failures print the captured Python error
and retain its exit code. Do not retry a failed live run until any pending outcome
has been checked and reconciled.

LinkedIn UGC posts use plain text, not Markdown styling. Drafts use a strong
opening, short mobile-friendly paragraphs, blank lines, appropriate lists, and
3–5 relevant hashtags. The updated voice permits at most two simple relevant
emojis, not decorative strings or fake Unicode bold fonts.

`publish.image_mode` supports `auto` (default), `none`, or `card`. A draft can
override it with `image_mode` in its frontmatter. Auto adds an original 1200×630
PNG takeaway card only to technical (cloud, DevOps, AI/ML, security) posts with at least two list items;
narrative posts remain text/article shares. Cards quote the reviewed title and
takeaways, rather than inventing diagrams, statistics, or claims. resvg renders
them locally; no paid image API, stock photos, or third-party artwork is used.
Long excerpts are shortened with an ellipsis. Upload errors stop publishing.
The existing OAuth flow and `/v2/ugcPosts` endpoint remain unchanged. Source
links remain article attachments for text/article shares. Image posts use the
documented `IMAGE` media category and retain a clickable `Source:` link in the
post text, rather than mixing article and image media. The combined text and
source must fit LinkedIn's 3000-character limit.
Images are rendered at publishing time; review the title and lists in the PR.

**Duplicate prevention**

Immediate and scheduled publishing share the same content gate and GitHub
Actions concurrency group. Published history now stores full bodies plus SHA-256
fingerprints in `data/published.json` on the state branch. Normalization ignores
case, whitespace, punctuation, emoji, URLs, source-attribution lines, and hashtags. Exact content matches
and near matches (token overlap or sequence similarity at least 0.85, with
length guards) are skipped even when draft IDs differ. Draft generation checks
this history too and retries once with instructions for a different angle.
Corrupt history fails closed rather than silently treating it as empty.
Definitive HTTP 400/422 validation rejections release only the failed reservation
and remain workflow failures with response details. Timeouts, 5xx responses and
other uncertain outcomes keep the reservation and still require reconciliation.

Legacy records are backfilled from available original draft files before real
publishing. Old posts without stored bodies cannot be fully compared. Ordinary
LinkedIn posting access does **not** grant profile-history reading: the
`r_member_social` permission is restricted. This is not a guarantee against
arbitrary paraphrases or posts made outside this app. To cover earlier/external
posts, import a JSON array of objects with `body` (and optional `linkedin_urn`
and `source_url`) using:

```bash
python main.py import-history old-posts.json
```

Restore current state before importing and persist the updated
`data/published.json` to the state branch; never commit tokens or private export
metadata. Importing makes no LinkedIn requests.

Duplicates found during editorial publishing create `data/refresh-requests.json`.
The next **Fetch and Draft** run executes `python main.py refresh-drafts`,
generates fresh replacements, and creates draft PRs for approval. It never
publishes those replacements automatically. The separate automatic news flow
generates its own source-grounded, duplicate-checked content. Scheduled duplicate entries
are marked `duplicate` rather than retried forever.

Before a real API post, a `pending` content reservation is checkpointed to the
state branch in Actions. Timeouts/5xx responses are not automatically retried:
the post may already exist. Inspect your profile and reconcile a confirmed post:

```bash
python main.py reconcile-post DRAFT_ID --published-urn urn:li:share:VERIFIED_ID
```

If the post is visibly published but its URN is unavailable, use
`python main.py reconcile-post DRAFT_ID --confirmed-published`. This preserves its
body and fingerprint, records manual confirmation, and does not invent a URN or
republish. In Actions, start a **new Publish Approved** manual run on **main**:
set **confirmed_published_draft** to the exact pending draft ID and check
**profile_post_verified** only after finding that exact post on your profile.
This persists the confirmed history to the state branch and then dry-runs publishing.
Do not rerun an old failed workflow: it retains the old YAML and can hide errors.
For an intentional recovery of a merged draft PR, start a new **Publish Approved**
run on **main** with its **pr_number**. It re-verifies immutable draft-only content,
requests production approval, and checks history before any publishing.
A visible post plus a failed workflow indicates publication and completion
tracking had different outcomes; it is not permission to publish again.

Restore and persist state when reconciling locally. Pending content blocks
reposting; do not clear it without checking LinkedIn. Only if you have confirmed
the post does not exist, use `reconcile-post DRAFT_ID --confirmed-not-published`
to release its reservation. Dry runs never upload
images, create posts, or checkpoint state. All state-writing workflows must use
the shared `linkedin-publish` concurrency group to preserve this protection.

| Workflow | Trigger | What it does | Active by default |
|---|---|---|---|
| `tests.yml` | push, PR | Runs pytest + ruff | Yes |
| `security.yml` | push, PR, weekly cron | pip-audit dependency scanning | Yes |
| `codeql.yml` | push, PR, weekly cron | CodeQL Python scanning | Public repos only |
| `dependency-review.yml` | PR | Reviews dependency changes | Public repos with Dependency graph enabled |
| `auto-publish.yml` | weekday 03:30 UTC / manual | Generates and publishes at most one unique news post without approval | Cron enabled; manual dry-run default |
| `fetch-and-draft.yml` | manual | Fetches news, generates editorial drafts, creates PRs | Manual only |
| `publish-approved.yml` | merged draft-only PR / manual diagnostics | Waits for production approval, then publishes only this PR's drafts | Requires configured production reviewers |
| `publish-scheduled.yml` | hourly cron / manual | Publishes already-approved due queue entries; optional dry-run | Cron enabled; no additional approval |
| `preflight.yml` | manual | Checks LinkedIn auth health | Requires secrets |
| `token-reminder.yml` | bi-monthly cron | Creates issue if LinkedIn token is expiring | Requires secrets |
| `copilot-setup-steps.yml` | push to workflow file | Sets up Copilot coding agent environment | Yes |

## Configuration Reference

### Environment Variables

| Variable | Required | Description |
|---|---|---|
| `LINKEDIN_CLIENT_ID` | Yes | LinkedIn app client ID (from Auth tab) |
| `LINKEDIN_CLIENT_SECRET` | Yes | LinkedIn app client secret (from Auth tab) |
| `LINKEDIN_ACCESS_TOKEN` | Yes | OAuth access token (from `scripts/linkedin_setup.py`) |
| `LINKEDIN_REFRESH_TOKEN` | No | Refresh token (only for certain LinkedIn app tiers) |
| `GITHUB_TOKEN` | Yes | GitHub API access (releases, repo monitoring). Alias: `GH_TOKEN` |
| `COPILOT_GITHUB_TOKEN` | Yes (for Actions) | Fine-grained PAT with **Copilot Requests** account permission. Required for AI draft generation in GitHub Actions. Create at [github.com/settings/personal-access-tokens/new](https://github.com/settings/personal-access-tokens/new). |
| `GITHUB_USER` | No | GitHub username for repo monitoring. Fallback: `GITHUB_ACTOR` |
| `AUTHOR_NAME` | No | Override author name (default: from `config.yaml`) |

### config.yaml Reference

```yaml
author_name: "Santosh Kumar Adidawarpu"        # Used in AI prompts

feeds:                           # RSS/Atom feeds to monitor
  - name: "Feed Name"
    url: "https://..."

filter:
  include_keywords: [...]        # Must match at least one
  exclude_keywords: [...]        # Any match → item dropped
  min_significance_score: 3      # Minimum score to keep
  max_posts_per_run: 5           # Cap on drafts per run
  standalone_threshold: 12       # Score for standalone post (vs roundup)

llm:
  provider: "azure_openai"
  model: "gpt-4o"
  temperature: 0.7
  max_tokens: 500

linkedin:
  visibility: "PUBLIC"           # PUBLIC or CONNECTIONS
  max_post_length: 1500

publish:
  max_age_days: 7                # Skip stale drafts
  dry_run: false                 # Preview mode

github_releases:                 # Optional: monitor specific repos
  - repo: "owner/repo"
    name: "Display Name"
    min_release_type: "minor"
```

> **Note:** `author_name` and `github_releases` are read directly from YAML outside the validated schema. All other sections (`feeds`, `filter`, `llm`, `linkedin`, `publish`) are validated via Pydantic on load.

### CLI Commands

| Command | Description |
|---|---|
| `python main.py fetch` | Fetch and score news from configured feeds |
| `python main.py draft` | Generate AI drafts for top-scoring items |
| `python main.py draft-topic` | Generate scheduled topic/opinion posts |
| `python main.py draft-topic --topic "Free text"` | Generate from ad-hoc topic |
| `python main.py draft-repo` | Draft posts about new GitHub repos |
| `python main.py draft-repo --repo owner/name` | Draft about a specific repo |
| `python main.py publish` | Publish approved drafts to LinkedIn |
| `python main.py publish --dry-run` | Preview full post body without posting |
| `python main.py preflight` | Check LinkedIn auth status |

## Token Renewal

LinkedIn access tokens expire every ~60 days. Here's how to renew:

1. Make sure `.env` has your `LINKEDIN_CLIENT_ID` and `LINKEDIN_CLIENT_SECRET`
2. Run the setup script:
   ```bash
   python scripts/linkedin_setup.py
   ```
3. Authorize in the browser when prompted
4. The script will verify the new token and update your `.env`

For GitHub Actions, also update the secret:
```bash
python scripts/linkedin_setup.py --set-secret
```

The `token-reminder.yml` workflow creates a GitHub issue when your token is within 14 days of expiring. It checks the timestamp in `data/token_refreshed_at.txt`.

## Troubleshooting

| Problem | Cause | Fix |
|---|---|---|
| `preflight` fails | Missing or expired access token | Run `python scripts/linkedin_setup.py` |
| No drafts generated | No new items above threshold | Lower `standalone_threshold` in `config.yaml`, or check your `include_keywords` |
| Repo monitoring skipped | `GITHUB_USER` not set | Set `GITHUB_USER` in `.env` for local runs |
| Publish fails with 403 | Expired LinkedIn token or missing "Share on LinkedIn" product | Renew via `linkedin_setup.py`; check LinkedIn app Products tab |
| State files missing | First run | Run `python scripts/init.py` |
| "All models failed" error | Copilot SDK authentication issue | Create a PAT with `copilot` scope and add as `COPILOT_GITHUB_TOKEN` secret. The automatic Actions GITHUB_TOKEN does not support Copilot API. |
| Draft validation fails | Post too short, banned phrases, PII detected | Check the validation errors in the log output  - the validator lists specific issues |
| Draft PR waiting before publish | Production approval required | Open the run > Review deployments > Approve and deploy |
| Code/mixed PR publishing skipped | Not a draft-only PR | Expected: only PRs changing draft Markdown files publish |
| `config.yaml` not found | First run without init | Run `python scripts/init.py` to create from template |

## Security

- No secrets in code - everything via environment variables or GitHub Secrets
- Branch protection on `main` - no direct pushes, all changes via PR
- Content validation catches PII, customer names, monetary amounts, credentials
- SSRF protection on research tools (private IP blocking)
- SHA-pinned GitHub Actions where possible
- Prompt injection protection with XML-style data delimiters
- URL domain warnings for unapproved content sources
- File guard on publish: only `drafts/*.md` changes trigger posting

### Branch protection note

This repo has branch protection enabled on `main` (no force push, no deletion). All changes go through PRs.

If you fork this for personal use in a **private repo**, you may want to relax branch protection since the GitHub Actions bot needs to push state files (seen.json, published.json) to main. Options:
- Add `github-actions[bot]` as a bypass actor in your ruleset
- Use the `state` branch approach (this repo's workflow already does this)
- Disable branch protection entirely if you're the only contributor

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT  - see [LICENSE](LICENSE).
