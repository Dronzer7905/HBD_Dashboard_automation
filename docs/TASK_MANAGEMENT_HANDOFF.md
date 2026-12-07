# HBD Team Lead & Task Management Handoff Guide

This document is the single source of truth for **how tasks are planned, split, assigned, tracked, and synced** across **GitHub**, **GitHub Projects**, **ClickUp**, and **Discord** for `honeybee-digital/HBD_Dashboard_automation` and related team work.

---

## 1. Core Operating Rules (Non-Negotiable)

1. **Zero Cross-Intern Dependencies & Zero File Overlap**:
   - No intern's task may block another intern's task.
   - Never assign two interns to edit the same core file in the same sprint. If two tracks must connect (e.g., Scraper + Priority Queue Runner), define a clean function boundary so each intern owns separate files.
2. **Sub-Module Splitting for Visible Progress (4-Hour / 1-Day Rule)**:
   - Interns work ~4 hours/day (with coding-agent assistance).
   - **Never assign a single giant 3–5 day issue** that sits `In Progress` for a week without visible movement.
   - **Always split each track into small, shippable sub-modules** (`1A`, `1B`, `1C`, ...) where each sub-module:
     - Takes **~4 hours (1–2 days max)** to complete and test.
     - Produces **1 focused PR targeting `Staging`**.
     - Moves a card to `Done` on GitHub Projects & ClickUp so managers see continuous daily/weekly progress.
   - Sub-modules *within the same intern's track* can build sequentially (`1A` → `1B` → `1C`), while *across different interns* there remain **zero dependencies**.
3. **Every Technical Issue Must Be Intern-Ready (No Ambiguity)**:
   Every GitHub Issue must include:
   - **Goal & Expected Outcome**
   - **Complete End-to-End Data Flow**
   - **Database Tables & Columns** (exact tables/FKs to use or create)
   - **Files to Review First** (exact repo paths)
   - **Files & Functions to Modify / Create** (exact function names & responsibilities)
   - **Fork & PR Rules + Zero-Overlap Guardrails**
   - **Acceptance Criteria & Exact Verification Commands** (`unittest` / `npm test`)
4. **Fork-Based Branch Protection**:
   - Only `honeybee-digital` (owner) and `Dronzer7905` (lead) merge into `main` and `Staging`.
   - Interns work from their **fork** on a feature branch and open PRs targeting **`Staging`**.

---

## 2. Standard Workflow (Meeting → Live Tasks)

1. **Receive Meeting Notes**: Capture the expected outcome and manager's flow.
2. **Analyze Codebase**: Inspect relevant backend/frontend files, DB models, schemas, and tests.
3. **Design Independent Tracks + Sub-Modules**:
   - Separate work into independent tracks (zero file overlap).
   - Break each track into 4-hour sub-modules (`A`, `B`, `C`).
4. **Confirm Assignees**: Ask the lead/manager who gets each track/sub-module and which non-technical tasks belong on ClickUp.
5. **Publish Everywhere in Sync**:
   - **Technical tasks (this repo)** → Create GitHub Issue(s) → Add to **GitHub Project #3** → Create synced tracking task(s) in **ClickUp** (`CU-<id>`).
   - **Non-technical / External-repo tasks** → Create & assign directly in **ClickUp** (`HBD Data/Python Team`).
   - **Automated Discord Reminders** → Automatically pick up all open assigned GitHub Issues and `@mention` the assignees.

---

## 3. Where & How to Update Each System

### A. GitHub Issues & Labels (`honeybee-digital/HBD_Dashboard_automation`)
- **CLI Path (Windows)**: `C:\Program Files\GitHub CLI\gh.exe` (authenticated as `honeybee-digital` with `repo`, `workflow`, `read:org`, `project` scopes).
- **Create an Issue**:
  ```powershell
  $gh = "C:\Program Files\GitHub CLI\gh.exe"
  & $gh issue create -R honeybee-digital/HBD_Dashboard_automation `
    --title "[Track 1A] <Sub-module title>" `
    --assignee "<github-username>" `
    --label "backend,scraper" `
    --body-file "<temp-markdown-file>"
  ```
- **Standard Labels**: `backend`, `scraper`, `database`, `priority-matrix`, `bug`, `documentation`, `enhancement`.

### B. GitHub Project Board (`HBD Data Dashboard Automation` — Project `#3`)
- **Project ID**: `PVT_kwHOAtzBNc4BuiSp` (Owner: `honeybee-digital`, Number: `3`).
- **Always add new issues directly via CLI**:
  ```powershell
  $gh = "C:\Program Files\GitHub CLI\gh.exe"
  & $gh project item-add 3 --owner honeybee-digital --url "https://github.com/honeybee-digital/HBD_Dashboard_automation/issues/<ISSUE_NUMBER>"
  ```

### C. ClickUp (`HBD Data/Python Team`)
- **Workspace ID**: `9016780712`
- **Space**: `HBD Data/Python Team` (`1300230000005595`)
- **Active List ID**: `1300230000009084`
- **What goes in ClickUp**:
  1. **Non-technical tasks & prerequisites** (e.g., sharing reports, provisioning API keys/credentials, coordination).
  2. **Separate-repo tasks** (anything outside `HBD_Dashboard_automation`).
  3. **GitHub-synced tracking tasks** (`[GH #<num> | Track X] <Title>`) linked to the GitHub Issue URL and assigned to the member's ClickUp User ID.
- **Auto-updating ClickUp on PR Merge**:
  - ClickUp GitHub integration is linked under `creatoransh786@gmail.com` → `honeybee-digital/HBD_Dashboard_automation`.
  - Include the ClickUp Task ID (e.g., `CU-14yhnhmjuga` or `#14yhnhmjuga`) in the PR title/description or branch name so ClickUp updates task status when PRs open/merge.

### D. Discord Daily Standup Reminders
- **Workflow File**: `.github/workflows/daily-standup.yml` (runs on `main` branch of `honeybee-digital/HBD_Dashboard_automation`).
- **Script**: `.github/scripts/discord_standup.py`
- **Secret**: `STANDUP_WEBHOOK_URL` (stored in GitHub Repo Settings → Secrets → Actions).
- **Schedule (Mon–Sat, IST)** *(uses `:25` off-peak UTC minutes to avoid GitHub Actions `:00`/`:30` cron drops)*:
  - `25 3 * * 1-6` (~8:55 AM IST) → **Morning Check-In** (today's 4-hour target & blockers)
  - `25 8 * * 1-6` (~1:55 PM IST) →
    - Mon/Tue/Thu/Fri: **Afternoon Task Update**
    - Wednesday: **Mid-Week Module Progress Check** (completion %, tested vs. remaining, risks)
    - Saturday: **Weekly Update & Wrap-Up** (shipped summary, carryover, pending reviews)
- **Manual Trigger (Anytime)**:
  ```powershell
  $gh = "C:\Program Files\GitHub CLI\gh.exe"
  & $gh workflow run "daily-standup.yml" -R honeybee-digital/HBD_Dashboard_automation --ref main -f mode=auto
  ```
- **How Tagging Works**: `GITHUB_TO_DISCORD` in `.github/scripts/discord_standup.py` maps lowercase GitHub usernames to numeric Discord User IDs (`<@USER_ID>`). Only members with **open assigned GitHub Issues** are pinged.

---

## 4. Team Roster & ID Mapping

| Name | GitHub Username | ClickUp User ID | Discord User ID |
| :--- | :--- | :--- | :--- |
| Ansh Gautam (Lead) | `Dronzer7905` / `honeybee-digital` | `170667074` | `1091065212125319269` |
| Pradeep | `Pradeep752007` | `314620413` | `1578350781235724320` |
| Soham Gandhi | `soham-2056` | `314620108` | `563296639260033034` |
| Bhargav Sonawane | `BitsbyBhargav` | `314621933` | `1575176743411777558` |
| Anusha Ronda | `rondaanusha1-art` | *(pending)* | `1578626060516458576` |
| Jubaid Hoque | `zubaidhoque-a11y` | `314620424` | `1578427138632196109` |
| Chirag Sethi | `ChiragS-1206` | `106944854` | `1560214019586138146` |
| Roop Banerjee | `RoopBanerjee` | `314618964` | `324864783994060800` |
| Prerna Zende | *(pending)* | `314621959` | *(pending)* |
| Mukesh Garg | `gargmukesh05` | *(pending)* | *(pending)* |

> **When a new intern joins**:
> 1. Add their GitHub username (`Read` / `Triage` access, fork-based PRs).
> 2. Have them join ClickUp (`HBD Data/Python Team`) and Discord (`#daily-standup`).
> 3. Add their `github_username: discord_user_id` entry to `GITHUB_TO_DISCORD` in `.github/scripts/discord_standup.py` and push to `main`.

---

## 5. Sub-Module Splitting Playbook (Example)

When a feature is larger than 4 hours, split it into **1-day sub-modules** for the same assignee (keeping zero cross-intern dependencies):

- **Bad (Too Big — invisible for 4–5 days)**:
  - `[Track 1] Enhance Google Scraper + Menu/Services/Products + Category Mapping + Routes + Tests`
- **Good (Sub-Module Split — visible progress every 1–2 days)**:
  - **`[Track 1A]`** Schema (`business_scraped_items` model + DDL) + `google_maps_item_parser.py` (price/ID/Menu/Services/Products parsers) + unit tests → **PR #1 to `Staging`**
  - **`[Track 1B]`** Upgrade `google_maps_service.py` Phase 2 detail extraction + `transfer_to_master_table()` integration → **PR #2 to `Staging`**
  - **`[Track 1C]`** `scraped_item_category_mapper.py` + `scraped_items_routes.py` + integration tests → **PR #3 to `Staging`**

---

## 6. Sprint Launch Checklist

- [ ] Codebase analyzed; exact files, tables, and functions listed in each issue.
- [ ] Zero file overlap and zero dependencies across different interns.
- [ ] Large modules split into ~4-hour sub-modules (`A`, `B`, `C`) for visible progress.
- [ ] GitHub Issues created, labeled, assigned, and added to Project `#3`.
- [ ] ClickUp tracking + non-technical prerequisite tasks created and assigned in `HBD Data/Python Team`.
- [ ] New team members (if any) added to `GITHUB_TO_DISCORD` in `.github/scripts/discord_standup.py`.
