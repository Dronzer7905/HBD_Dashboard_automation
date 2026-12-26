"""Daily & weekly Discord standup reminder tailored to assigned GitHub issues."""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
import os
import sys
import urllib.error
import urllib.request

IST = timezone(timedelta(hours=5, minutes=30))

# Lowercase GitHub username -> Discord numeric User ID
GITHUB_TO_DISCORD: dict[str, str] = {
    "bitsbybhargav": "1575176743411777558",
    "pradeep752007": "1578350781235724320",
    "soham-2056": "563296639260033034",
    "zubaidhoque-a11y": "1578427138632196109",
    "chirags-1206": "1560214019586138146",
    "dronzer7905": "1091065212125319269",
    "g4-uri": "1582967425660620830",
    "honeybee-digital": "1091065212125319269",
    "roopbanerjee": "324864783994060800",
}

DEFAULT_REPOS = [
    "honeybee-digital/HBD_Dashboard_automation",
    "honeybee-digital/whatsapp-bot",
    "honeybee-digital/HR-Recruitment-Automation",
]

MODE_CONFIG = {
    "morning": {
        "title": "Morning Check-In (9:00 AM IST)",
        "color": 0x3498DB,
        "prompt": (
            "Please reply in this thread with your plan for today's 4-hour block:\n"
            "• **Today's target** on your assigned issue(s)\n"
            "• **Any blockers** needing lead/team input"
        ),
    },
    "afternoon": {
        "title": "Afternoon Task Update (2:00 PM IST)",
        "color": 0x2ECC71,
        "prompt": (
            "Please share your daily progress update:\n"
            "• **Completed / in-progress** on your assigned issue(s)\n"
            "• **PR or branch link** (if pushed)\n"
            "• **Blockers / ETA** to wrap up"
        ),
    },
    "wednesday": {
        "title": "Mid-Week Module Progress Check (Wednesday 2:00 PM IST)",
        "color": 0xF39C12,
        "prompt": (
            "Mid-week checkpoint — please reply with:\n"
            "• **Module completion %** for each assigned issue\n"
            "• **What is tested & working** vs. remaining\n"
            "• **Risks or scope questions** before Saturday's weekly review"
        ),
    },
    "saturday": {
        "title": "Weekly Update & Wrap-Up (Saturday 2:00 PM IST)",
        "color": 0x9B59B6,
        "prompt": (
            "Weekly wrap-up — please reply with:\n"
            "• **Summary of work shipped** this week (include PR links)\n"
            "• **Open items / carryover** for next week\n"
            "• **Any pending reviews** needed from `@Dronzer7905` or owner"
        ),
    },
}


def resolve_mode(ist_now: datetime, override: str | None) -> str:
    """Determine which standup template to send based on IST time or override."""
    if override and override != "auto":
        if override not in MODE_CONFIG:
            raise ValueError(f"Unsupported mode: {override}")
        return override
    if ist_now.hour < 12:
        return "morning"
    if ist_now.weekday() == 2:  # Wednesday
        return "wednesday"
    if ist_now.weekday() == 5:  # Saturday
        return "saturday"
    return "afternoon"


def is_queued_issue(issue: dict) -> bool:
    """Return True if an issue is labeled 'queued' (future sub-module)."""
    return any(
        (lbl.get("name") or "").strip().lower() == "queued"
        for lbl in (issue.get("labels") or [])
    )


def fetch_open_issues(repo: str, token: str | None) -> list[dict]:
    """Fetch open active (non-PR, non-queued) issues from GitHub REST API."""
    url = f"https://api.github.com/repos/{repo}/issues?state=open&per_page=100"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "hbd-discord-standup",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        items = json.loads(resp.read().decode("utf-8"))
    short_repo = repo.split("/")[-1]
    result = []
    for item in items:
        if "pull_request" in item or is_queued_issue(item):
            continue
        item["_repo_short"] = short_repo
        result.append(item)
    return result


def fetch_all_repos_issues(repos: list[str], token: str | None) -> list[dict]:
    """Fetch open active issues across all configured repositories."""
    all_issues: list[dict] = []
    for repo in repos:
        try:
            all_issues.extend(fetch_open_issues(repo, token))
        except urllib.error.HTTPError as exc:
            print(f"Warning: failed to fetch issues for {repo} ({exc.code})", file=sys.stderr)
    return all_issues


def group_issues_by_assignee(issues: list[dict]) -> tuple[dict[str, list[dict]], list[dict]]:
    """Group open issues by assignee login, separating unassigned issues."""
    by_user: dict[str, list[dict]] = defaultdict(list)
    unassigned: list[dict] = []
    for issue in issues:
        assignees = issue.get("assignees") or []
        if not assignees:
            unassigned.append(issue)
            continue
        for person in assignees:
            by_user[person["login"]].append(issue)
    return dict(sorted(by_user.items(), key=lambda kv: kv[0].lower())), unassigned


def format_issue_lines(issues: list[dict], max_chars: int = 1000) -> str:
    """Format issue list into bulleted markdown links within Discord field limit."""
    lines: list[str] = []
    total = 0
    for idx, issue in enumerate(issues):
        title = issue["title"].strip()
        if len(title) > 70:
            title = title[:67] + "..."
        repo_tag = f"[{issue['_repo_short']}] " if issue.get("_repo_short") and issue["_repo_short"] != "HBD_Dashboard_automation" else ""
        line = f"• [{repo_tag}#{issue['number']} {title}]({issue['html_url']})"
        if total + len(line) + 1 > max_chars:
            remaining = len(issues) - idx
            lines.append(f"• *...and {remaining} more*")
            break
        lines.append(line)
        total += len(line) + 1
    return "\n".join(lines)


def build_payload(repo: str, mode: str, ist_now: datetime, issues: list[dict]) -> dict:
    """Build the Discord webhook JSON payload."""
    cfg = MODE_CONFIG[mode]
    by_user, unassigned = group_issues_by_assignee(issues)

    fields: list[dict] = []
    pinged_ids: list[str] = []
    for login, user_issues in by_user.items():
        if len(fields) >= 24:
            break
        discord_id = GITHUB_TO_DISCORD.get(login.lower())
        issue_lines = format_issue_lines(user_issues)
        if discord_id:
            if discord_id not in pinged_ids:
                pinged_ids.append(discord_id)
            value = f"<@{discord_id}>\n{issue_lines}"
        else:
            value = issue_lines
        fields.append(
            {
                "name": f"@{login} ({len(user_issues)} open)",
                "value": value[:1024],
                "inline": False,
            }
        )

    if unassigned and len(fields) < 25:
        fields.append(
            {
                "name": f"Unassigned ({len(unassigned)})",
                "value": format_issue_lines(unassigned),
                "inline": False,
            }
        )

    if not fields:
        fields.append(
            {
                "name": "Active GitHub Tasks",
                "value": "No open assigned GitHub issues right now. Reply with any ongoing work or blockers.",
                "inline": False,
            }
        )

    date_str = ist_now.strftime("%a, %d %b %Y")
    mentions_str = " ".join(f"<@{uid}>" for uid in pinged_ids)
    payload: dict = {
        "username": "HBD Task Manager",
        "embeds": [
            {
                "title": f"{cfg['title']} — {date_str}",
                "description": cfg["prompt"],
                "color": cfg["color"],
                "fields": fields,
                "footer": {
                    "text": f"{repo} • Active assigned modules synced from GitHub"
                },
            }
        ],
    }
    if pinged_ids:
        payload["content"] = f"{mentions_str} — please share your update on your assigned task(s) below:"
        payload["allowed_mentions"] = {"users": pinged_ids}
    return payload


def post_to_discord(webhook_url: str, payload: dict) -> None:
    """Send JSON payload to a Discord webhook URL."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        webhook_url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "hbd-discord-standup",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            if resp.status not in (200, 204):
                raise RuntimeError(f"Unexpected Discord status: {resp.status}")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Discord webhook failed ({exc.code}): {body}") from exc


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="Print payload instead of posting")
    args = parser.parse_args()

    repos_env = os.environ.get("STANDUP_REPOS", "").strip()
    repos = [r.strip() for r in repos_env.split(",") if r.strip()] if repos_env else DEFAULT_REPOS
    repo = repos[0]
    token = os.environ.get("GITHUB_TOKEN")
    mode_override = os.environ.get("STANDUP_MODE", "auto")
    ist_now = datetime.now(IST)
    mode = resolve_mode(ist_now, mode_override)

    issues = fetch_all_repos_issues(repos, token)
    payload = build_payload(repo, mode, ist_now, issues)

    if args.dry_run:
        print(json.dumps(payload, indent=2))
        return 0

    webhook_url = os.environ.get("STANDUP_WEBHOOK_URL", "").strip()
    if not webhook_url:
        print("STANDUP_WEBHOOK_URL is not set; skipping post.", file=sys.stderr)
        return 1

    post_to_discord(webhook_url, payload)
    print(f"Posted '{mode}' standup to Discord ({len(issues)} open issues checked).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
