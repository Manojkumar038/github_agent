#!/usr/bin/env python3
"""Local web app that runs the engineering intelligence ADK agent."""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import mean, median
from typing import Any
from urllib.parse import urlparse

import truststore

truststore.inject_into_ssl()

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from jsonschema import Draft202012Validator
from pydantic import BaseModel, Field


PROJECT_ROOT = Path(__file__).resolve().parents[1]
AGENT_ROOT = PROJECT_ROOT / "git_analyzer_agent"
DASHBOARD_ROOT = Path(__file__).resolve().parent
SCHEMA_PATH = AGENT_ROOT / "engineering_intelligence_dashboard.schema.json"
APP_NAME = "engineering_intelligence_dashboard"
JIRA_STORIES_CSV = "data/jira_stories.csv"
JIRA_ANALYTICS_FIELDS = (
    "epic_id",
    "epic_title",
    "feature_id",
    "feature_title",
    "story_id",
    "story_created_at",
    "development_start_at",
    "completion_at",
    "issue_type",
    "story_title",
    "story_status",
    "assignee",
    "delivery_team",
    "story_start_date",
    "story_end_date",
    "sprint_id",
    "sprint_start_date",
    "sprint_end_date",
    "dependency_type",
    "dependency_team",
    "change_ticket_id",
    "change_ticket_description",
    "change_ticket_opened_at",
    "change_ticket_closed_at",
    "change_ticket_elapsed_hours",
    "change_ticket_status",
    "acceptance_notes",
)

load_dotenv(AGENT_ROOT / ".env", override=False)
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from git_analyzer_agent.agent import load_engineering_dataset, root_agent  # noqa: E402
from git_analyzer_agent.analysis.metrics import percentile  # noqa: E402
from git_analyzer_agent.tools.commits import (  # noqa: E402
    get_github_commit_details,
    get_github_commits,
)


class AnalysisRequest(BaseModel):
    repository_url: str = Field(min_length=1, max_length=300)


session_service = InMemorySessionService()
runner = Runner(
    app_name=APP_NAME,
    agent=root_agent,
    session_service=session_service,
)
analysis_lock = asyncio.Lock()
report_schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
Draft202012Validator.check_schema(report_schema)
report_validator = Draft202012Validator(report_schema)
app = FastAPI(title="Engineering Intelligence Dashboard")


def canonical_repository_url(value: str) -> str:
    candidate = value.strip()
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?", candidate):
        owner, repository = candidate.split("/", 1)
        if owner not in {".", ".."} and repository.removesuffix(".git") not in {".", ".."}:
            return f"https://github.com/{owner}/{repository.removesuffix('.git')}"

    parsed = urlparse(candidate)
    if parsed.scheme not in {"https", "http"} or parsed.netloc.lower() not in {
        "github.com",
        "www.github.com",
    } or parsed.query or parsed.fragment:
        raise ValueError("Enter a GitHub repository URL, such as https://github.com/owner/repo.")

    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) != 2:
        raise ValueError("Use a repository URL with an owner and repository name.")
    if not all(re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in parts):
        raise ValueError("The repository URL contains an invalid owner or repository name.")

    owner, repository = parts
    repository = repository.removesuffix(".git")
    if owner in {".", ".."} or repository in {"", ".", ".."}:
        raise ValueError("Both the GitHub owner and repository name are required.")
    return f"https://github.com/{owner}/{repository}"


def _sample_date(row: dict[str, str], field: str) -> date | None:
    value = (row.get(field) or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(
            f"Invalid {field} date for work item {row.get('story_id') or 'unknown'}: {value}"
        ) from exc


def _metric_timestamp(value: str | None, field: str, record_id: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Invalid {field} timestamp for {record_id}: {value}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _is_complete(status: str) -> bool:
    return status.strip().casefold() in {"done", "closed", "resolved", "complete", "completed"}


def _distribution(values: list[float]) -> dict[str, float | int | None]:
    return {
        "count": len(values),
        "average": round(mean(values), 2) if values else None,
        "median": round(median(values), 2) if values else None,
        "p75": percentile(values, 75),
        "p90": percentile(values, 90),
        "minimum": min(values) if values else None,
        "maximum": max(values) if values else None,
    }


def load_local_data_table(file_name: str, required_columns: set[str]) -> list[dict[str, str]]:
    result = load_engineering_dataset(f"data/{file_name}")
    if "error" in result:
        raise RuntimeError(f"Could not load data/{file_name}: {result['error']}")
    columns = result.get("columns")
    rows = result.get("rows")
    if not isinstance(columns, list) or not isinstance(rows, list):
        raise RuntimeError(f"data/{file_name} did not contain CSV headers and rows.")
    missing_columns = sorted(required_columns - set(columns))
    if missing_columns:
        raise RuntimeError(
            f"data/{file_name} is missing required columns: {', '.join(missing_columns)}."
        )
    return rows


def build_jira_analytics(rows: list[dict[str, str]]) -> dict[str, Any]:
    """Calculate Jira work-item, feature, sprint, and change-ticket metrics."""
    if not rows:
        raise ValueError(f"{JIRA_STORIES_CSV} contains no work-item rows.")

    enriched_rows = []
    feature_rows: dict[str, list[dict[str, Any]]] = {}
    sprint_rows: dict[str, list[dict[str, Any]]] = {}
    epic_ids = set()

    for source_row in rows:
        row = {field: (source_row.get(field) or "").strip() for field in JIRA_ANALYTICS_FIELDS}
        missing = [field for field in JIRA_ANALYTICS_FIELDS if not row[field] and field in {
            "epic_id", "feature_id", "story_id", "issue_type", "story_status",
        }]
        if missing:
            raise ValueError(
                f"Work item {row.get('story_id') or 'unknown'} is missing required fields: "
                f"{', '.join(missing)}."
            )

        start = _sample_date(row, "story_start_date")
        end = _sample_date(row, "story_end_date")
        if start and end and end < start:
            raise ValueError(f"Work item {row['story_id']} ends before it starts.")
        cycle_time_days = float((end - start).days) if start and end else None
        item = {
            **row,
            "cycle_time_days": cycle_time_days,
            "completed": _is_complete(row["story_status"]),
        }
        enriched_rows.append(item)
        feature_rows.setdefault(row["feature_id"], []).append(item)
        epic_ids.add(row["epic_id"])
        if row["sprint_id"]:
            sprint_rows.setdefault(row["sprint_id"], []).append(item)

    if len(epic_ids) != 1:
        raise ValueError(f"{JIRA_STORIES_CSV} must contain exactly one epic.")

    global_sprints = []
    for sprint_id, sprint_items in sprint_rows.items():
        boundaries = {
            (item["sprint_start_date"], item["sprint_end_date"])
            for item in sprint_items
        }
        if len(boundaries) != 1:
            raise ValueError(f"Sprint {sprint_id} has inconsistent boundary dates.")
        sprint_start, sprint_end = next(iter(boundaries))
        start_date = _sample_date({"sprint_start_date": sprint_start}, "sprint_start_date")
        end_date = _sample_date({"sprint_end_date": sprint_end}, "sprint_end_date")
        if start_date and end_date and end_date < start_date:
            raise ValueError(f"Sprint {sprint_id} ends before it starts.")
        stories = [item for item in sprint_items if item["issue_type"].casefold() == "story"]
        completed_stories = [item for item in stories if item["completed"]]
        completed_items = [item for item in sprint_items if item["completed"]]
        global_sprints.append({
            "sprint_id": sprint_id,
            "start_date": sprint_start or None,
            "end_date": sprint_end or None,
            "duration_calendar_days_inclusive": (
                (end_date - start_date).days + 1 if start_date and end_date else None
            ),
            "work_item_count": len(sprint_items),
            "completed_work_item_count": len(completed_items),
            "work_item_completion_percent": (
                round(len(completed_items) / len(sprint_items) * 100, 2)
                if sprint_items
                else None
            ),
            "story_count": len(stories),
            "completed_story_count": len(completed_stories),
            "story_completion_percent": (
                round(len(completed_stories) / len(stories) * 100, 2) if stories else None
            ),
            "feature_ids": sorted({item["feature_id"] for item in sprint_items}),
        })
    global_sprints.sort(key=lambda sprint: sprint["start_date"] or "")

    features = []
    for feature_id, feature_items in feature_rows.items():
        work_items = sorted(feature_items, key=lambda item: (item["story_start_date"], item["story_id"]))
        stories = [item for item in work_items if item["issue_type"].casefold() == "story"]
        completed_stories = [item for item in stories if item["completed"]]
        completed_items = [item for item in work_items if item["completed"]]
        item_durations = [
            item["cycle_time_days"] for item in work_items
            if item["cycle_time_days"] is not None
        ]
        starts = [_sample_date(item, "story_start_date") for item in work_items]
        ends = [_sample_date(item, "story_end_date") for item in work_items]
        valid_starts = [value for value in starts if value]
        valid_ends = [value for value in ends if value]
        created_at_values = [
            _metric_timestamp(item["story_created_at"], "created_at", item["story_id"])
            for item in work_items
        ]
        valid_created_at_values = [value for value in created_at_values if value]
        development_starts = [
            _metric_timestamp(
                item["development_start_at"],
                "development_start_at",
                item["story_id"],
            )
            for item in work_items
        ]
        valid_development_starts = [value for value in development_starts if value]
        completion_times = [
            _metric_timestamp(item["completion_at"], "completion_at", item["story_id"])
            for item in work_items
        ]
        all_items_completed = bool(work_items) and all(item["completed"] for item in work_items)
        issue_type_counts: dict[str, int] = {}
        status_counts: dict[str, int] = {}
        assignee_counts: dict[str, int] = {}
        for item in work_items:
            issue_type = item["issue_type"]
            status = item["story_status"]
            issue_type_counts[issue_type] = issue_type_counts.get(issue_type, 0) + 1
            status_counts[status] = status_counts.get(status, 0) + 1
            if item["assignee"]:
                assignee_counts[item["assignee"]] = assignee_counts.get(item["assignee"], 0) + 1

        tickets = []
        ticket_hours = []
        for item in work_items:
            if not item["change_ticket_id"]:
                continue
            elapsed = None
            raw_elapsed = item["change_ticket_elapsed_hours"]
            if raw_elapsed:
                try:
                    elapsed = float(raw_elapsed)
                except ValueError as exc:
                    raise ValueError(
                        f"Invalid change-ticket elapsed hours for {item['change_ticket_id']}."
                    ) from exc
                if not math.isfinite(elapsed) or elapsed < 0:
                    raise ValueError(
                        f"Invalid change-ticket elapsed hours for {item['change_ticket_id']}."
                    )
                ticket_hours.append(elapsed)
            tickets.append({
                "ticket_id": item["change_ticket_id"],
                "work_item_id": item["story_id"],
                "description": item["change_ticket_description"] or None,
                "opened_at": item["change_ticket_opened_at"] or None,
                "closed_at": item["change_ticket_closed_at"] or None,
                "elapsed_hours": elapsed,
                "elapsed_days": round(elapsed / 24, 2) if elapsed is not None else None,
                "status": item["change_ticket_status"] or None,
                "dependency_team": item["dependency_team"] or None,
            })

        features.append({
            "feature_id": feature_id,
            "feature_title": work_items[0]["feature_title"],
            "issue_count": len(work_items),
            "completed_work_item_count": len(completed_items),
            "work_item_completion_percent": (
                round(len(completed_items) / len(work_items) * 100, 2) if work_items else None
            ),
            "issue_type_counts": issue_type_counts,
            "status_counts": status_counts,
            "story_count": len(stories),
            "completed_story_count": len(completed_stories),
            "story_completion_percent": (
                round(len(completed_stories) / len(stories) * 100, 2) if stories else None
            ),
            "assignee_work_item_counts": assignee_counts,
            "first_work_item_start_date": min(valid_starts).isoformat() if valid_starts else None,
            "last_work_item_end_date": max(valid_ends).isoformat() if valid_ends else None,
            "feature_lead_time_calendar_days": None,
            "story_created_at": (
                min(valid_created_at_values).isoformat()
                if len(valid_created_at_values) == len(work_items)
                else None
            ),
            "development_start_at": (
                min(valid_development_starts).isoformat()
                if valid_development_starts
                else None
            ),
            "development_end_at": (
                max(completion_times).isoformat()
                if all_items_completed and all(completion_times)
                else None
            ),
            "work_item_cycle_time_days": _distribution(item_durations),
            "sprints": [
                sprint for sprint in global_sprints if feature_id in sprint["feature_ids"]
            ],
            "change_tickets": {
                "count": len(tickets),
                "elapsed_hours": _distribution(ticket_hours),
                "records": tickets,
            },
            "work_items": work_items,
        })

    epic = {
        "epic_id": enriched_rows[0]["epic_id"],
        "epic_title": enriched_rows[0]["epic_title"],
        "feature_count": len(features),
        "issue_count": len(enriched_rows),
        "completed_work_item_count": sum(
            feature["completed_work_item_count"] for feature in features
        ),
        "story_count": sum(feature["story_count"] for feature in features),
        "completed_story_count": sum(
            feature["completed_story_count"] for feature in features
        ),
        "first_work_item_start_date": min(
            (item["story_start_date"] for item in enriched_rows if item["story_start_date"]),
            default=None,
        ),
        "last_work_item_end_date": max(
            (item["story_end_date"] for item in enriched_rows if item["story_end_date"]),
            default=None,
        ),
    }
    epic["lead_time_calendar_days"] = None
    epic["story_completion_percent"] = (
        round(epic["completed_story_count"] / epic["story_count"] * 100, 2)
        if epic["story_count"]
        else None
    )
    epic["work_item_completion_percent"] = (
        round(epic["completed_work_item_count"] / epic["issue_count"] * 100, 2)
        if epic["issue_count"]
        else None
    )
    return {
        "epic": epic,
        "features": features,
        "sprints": global_sprints,
        "work_item_count": len(enriched_rows),
        "story_count": sum(feature["story_count"] for feature in features),
        "completed_story_count": epic["completed_story_count"],
        "completed_work_item_count": epic["completed_work_item_count"],
        "story_completion_percent": epic["story_completion_percent"],
        "work_item_completion_percent": epic["work_item_completion_percent"],
        "metric_definitions": {
            "work_item_cycle_time_days": (
                "story_end_date minus story_start_date, elapsed calendar days; "
                "reported only when both dates are present."
            ),
            "feature_lead_time_calendar_days": (
                "Elapsed time from the first associated runtime repository commit to the last required PR merge; "
                "available only when every linked story is complete and all linked PRs are merged."
            ),
            "sprint_duration_calendar_days_inclusive": (
                "sprint_end_date minus sprint_start_date plus one calendar day."
            ),
            "change_ticket_elapsed_hours": (
                "The numeric change_ticket_elapsed_hours value supplied by the CSV."
            ),
        },
    }


def load_jira_evidence() -> dict[str, Any]:
    def load_table(file_name: str, required_columns: set[str]) -> list[dict[str, str]]:
        return load_local_data_table(file_name, required_columns)

    stories = load_table(
        "jira_stories.csv",
        {"story_id", "epic_id", "sprint_id", "title", "status", "assignee",
         "development_start_at", "completion_at", "components", "acceptance_criteria"},
    )
    epics = load_table("jira_epics.csv", {"epic_id", "name"})
    sprints = load_table(
        "jira_sprints.csv", {"sprint_id", "epic_id", "start_at", "end_at"}
    )
    dependencies = load_table(
        "jira_dependencies.csv", {"story_id", "depends_on_story_id", "dependency_type"}
    )

    epic_names = {row["epic_id"]: row["name"] for row in epics}
    sprint_dates = {
        row["sprint_id"]: (
            row["start_at"][:10] if row.get("start_at") else "",
            row["end_at"][:10] if row.get("end_at") else "",
        )
        for row in sprints
    }
    story_dependencies: dict[str, list[str]] = {}
    for dependency in dependencies:
        story_dependencies.setdefault(dependency["story_id"], []).append(
            dependency["dependency_type"]
        )

    normalized_rows = []
    for story in stories:
        sprint_start, sprint_end = sprint_dates.get(story["sprint_id"], ("", ""))
        component = story.get("components", "").strip()
        normalized_rows.append({
            "epic_id": story["epic_id"],
            "epic_title": epic_names.get(story["epic_id"], story["epic_id"]),
            "feature_id": component or "Unassigned component",
            "feature_title": component or "Unassigned component",
            "story_id": story["story_id"],
            "story_created_at": story.get("created_at", ""),
            "development_start_at": story.get("development_start_at", ""),
            "completion_at": story.get("completion_at", ""),
            "issue_type": "Story",
            "story_title": story["title"],
            "story_status": story["status"],
            "assignee": story.get("assignee", ""),
            "delivery_team": "",
            "story_start_date": (story.get("development_start_at") or "")[:10],
            "story_end_date": (story.get("completion_at") or "")[:10],
            "sprint_id": story.get("sprint_id", ""),
            "sprint_start_date": sprint_start,
            "sprint_end_date": sprint_end,
            "dependency_type": "; ".join(story_dependencies.get(story["story_id"], [])),
            "dependency_team": "",
            "change_ticket_id": "",
            "change_ticket_description": "",
            "change_ticket_opened_at": "",
            "change_ticket_closed_at": "",
            "change_ticket_elapsed_hours": "",
            "change_ticket_status": "",
            "acceptance_notes": story.get("acceptance_criteria", ""),
        })

    analytics = build_jira_analytics(normalized_rows)
    sprint_analytics = {sprint["sprint_id"]: sprint for sprint in analytics["sprints"]}
    for source_sprint in sprints:
        sprint_id = source_sprint["sprint_id"]
        if sprint_id in sprint_analytics:
            continue
        start, end = sprint_dates[sprint_id]
        start_date = date.fromisoformat(start) if start else None
        end_date = date.fromisoformat(end) if end else None
        analytics["sprints"].append({
            "sprint_id": sprint_id,
            "start_date": start or None,
            "end_date": end or None,
            "duration_calendar_days_inclusive": (
                (end_date - start_date).days + 1 if start_date and end_date else None
            ),
            "work_item_count": 0,
            "completed_work_item_count": 0,
            "work_item_completion_percent": None,
            "story_count": 0,
            "completed_story_count": 0,
            "story_completion_percent": None,
            "feature_ids": [],
        })
    analytics["sprints"].sort(key=lambda sprint: sprint["start_date"] or "")

    classification = (
        "Jira story, epic, sprint, and dependency records loaded from data/*.csv. "
        "The Jira story table contains no runtime repository identifier or commit links. "
        "Use exact story/SHA relationships from local GitHub PR source tables when present; "
        "never infer them from titles or dates."
    )
    return {
        "source_file": JIRA_STORIES_CSV,
        "classification": classification,
        "analytics": {
            **analytics,
            "source_file": JIRA_STORIES_CSV,
            "source_classification": classification,
        },
    }


def load_delivery_metric_inputs() -> dict[str, list[dict[str, str]]]:
    return {
        "stories": load_local_data_table(
            "jira_stories.csv",
            {
                "story_id", "epic_id", "sprint_id", "story_points", "status",
                "planned_completion_at", "completion_at", "created_at",
                "development_start_at", "components", "assignee", "title",
            },
        ),
        "epics": load_local_data_table(
            "jira_epics.csv", {"epic_id", "planned_completion_at", "status"}
        ),
        "sprints": load_local_data_table(
            "jira_sprints.csv", {"sprint_id", "epic_id", "start_at", "end_at"}
        ),
        "blockers": load_local_data_table(
            "jira_blockers.csv", {"blocker_id", "story_id", "status", "severity"}
        ),
        "pull_requests": load_local_data_table(
            "github_pull_requests.csv",
            {
                "pr_number", "title", "author", "created_at", "first_review_at",
                "merged_at", "status", "related_story_ids",
            },
        ),
        "pr_commits": load_local_data_table(
            "github_pr_commits.csv",
            {"pr_number", "commit_sha", "associated_at", "story_id"},
        ),
        "pr_reviews": load_local_data_table(
            "github_pr_reviews.csv",
            {"pr_number", "reviewer", "submitted_at", "state"},
        ),
        "deployments": load_local_data_table(
            "github_deployments.csv",
            {
                "release_id", "environment", "status", "deployment_kind",
                "commit_sha", "completed_at",
            },
        ),
        "releases": load_local_data_table(
            "github_releases.csv", {"release_id", "created_at", "status"}
        ),
    }


def _display_calendar_date(value: date) -> str:
    return f"{value.strftime('%b')} {value.day}, {value.year}"


def _delivery_metric(
    value: Any,
    unit: str,
    display_value: str,
    definition: str,
    detail: str,
    provenance: dict[str, Any],
    *,
    status: str = "calculated",
    unavailable_reason: str | None = None,
) -> dict[str, Any]:
    return {
        "value": value,
        "unit": unit,
        "display_value": display_value if value is not None else "Unavailable",
        "status": status if value is not None else "not_available",
        "definition": definition,
        "detail": detail if value is not None else unavailable_reason or detail,
        "unavailable_reason": unavailable_reason,
        "provenance": provenance,
    }


def _local_data_provenance(
    source_files: list[str],
    record_count: int,
) -> dict[str, Any]:
    return {
        "source_type": "local_dataset",
        "source_files": source_files,
        "record_count": record_count,
        "notes": "Owner-provided actual records loaded from local data tables.",
    }


def fetch_runtime_commit_data(owner: str, repo: str) -> dict[str, Any]:
    commit_result = get_github_commits(owner, repo)
    commits = commit_result["commits"]
    eligible_commits = [
        commit for commit in commits
        if "[SYNTHETIC]" not in (commit.get("message") or "")
    ]
    details_by_sha: dict[str, dict[str, Any]] = {}
    failures: list[str] = []

    def fetch_detail(commit: dict[str, Any]) -> tuple[str, dict[str, Any] | None, str | None]:
        sha = commit.get("sha")
        if not sha:
            return "", None, "A runtime commit did not include a SHA."
        try:
            return sha, get_github_commit_details(owner, repo, sha), None
        except (ValueError, OSError) as exc:
            return sha, None, str(exc)

    with ThreadPoolExecutor(max_workers=5) as executor:
        for sha, details, error in executor.map(fetch_detail, eligible_commits):
            if error:
                failures.append(f"{sha or 'unknown SHA'}: {error}")
            elif details is not None:
                details_by_sha[sha] = details

    return {
        "commits": commits,
        "eligible_commits": eligible_commits,
        "details_by_sha": details_by_sha,
        "detail_failures": failures,
    }


def build_feature_delivery_details(
    jira_analytics: dict[str, Any],
    inputs: dict[str, list[dict[str, str]]],
    runtime_commit_data: dict[str, Any],
) -> dict[str, Any]:
    """Attach feature details only through explicit Jira, PR, commit, and deployment links."""
    features = jira_analytics["features"]
    feature_by_id = {feature["feature_id"]: feature for feature in features}
    story_to_feature = {
        item["story_id"]: feature["feature_id"]
        for feature in features
        for item in feature["work_items"]
    }
    story_ids_by_feature = {
        feature_id: {item["story_id"] for item in feature["work_items"]}
        for feature_id, feature in feature_by_id.items()
    }
    pull_requests = inputs.get("pull_requests", [])
    pull_request_by_number = {row["pr_number"]: row for row in pull_requests}
    pr_stories: dict[str, set[str]] = {}
    feature_pr_numbers: dict[str, set[str]] = {
        feature_id: set() for feature_id in feature_by_id
    }
    feature_commit_shas: dict[str, set[str]] = {
        feature_id: set() for feature_id in feature_by_id
    }
    pr_commits_by_feature: dict[str, dict[str, set[str]]] = {
        feature_id: {} for feature_id in feature_by_id
    }

    for row in pull_requests:
        pr_number = row["pr_number"]
        linked_stories = {
            story_id.strip()
            for story_id in row.get("related_story_ids", "").split(";")
            if story_id.strip()
        }
        pr_stories.setdefault(pr_number, set()).update(linked_stories)
        for story_id in linked_stories:
            feature_id = story_to_feature.get(story_id)
            if feature_id:
                feature_pr_numbers[feature_id].add(pr_number)

    for row in inputs.get("pr_commits", []):
        pr_number = row["pr_number"]
        story_id = row["story_id"]
        sha = row["commit_sha"].strip()
        pr_stories.setdefault(pr_number, set()).add(story_id)
        feature_id = story_to_feature.get(story_id)
        if not feature_id:
            continue
        feature_pr_numbers[feature_id].add(pr_number)
        if sha:
            feature_commit_shas[feature_id].add(sha)
            pr_commits_by_feature[feature_id].setdefault(pr_number, set()).add(sha)

    runtime_commits = {
        commit["sha"]: commit
        for commit in runtime_commit_data.get("eligible_commits", [])
        if commit.get("sha")
    }
    commit_details = runtime_commit_data.get("details_by_sha", {})
    deployment_by_feature: dict[str, list[dict[str, str]]] = {
        feature_id: [] for feature_id in feature_by_id
    }
    for deployment in inputs.get("deployments", []):
        deployment_sha = deployment.get("commit_sha", "")
        for feature_id, commit_shas in feature_commit_shas.items():
            if deployment_sha and deployment_sha in commit_shas:
                deployment_by_feature[feature_id].append(deployment)

    review_rows_by_pr: dict[str, list[dict[str, str]]] = {}
    for review in inputs.get("pr_reviews", []):
        review_rows_by_pr.setdefault(review["pr_number"], []).append(review)

    blocker_rows_by_story: dict[str, list[dict[str, str]]] = {}
    for blocker in inputs.get("blockers", []):
        blocker_rows_by_story.setdefault(blocker["story_id"], []).append(blocker)

    rework_pattern = re.compile(
        r"\b(?:fix(?:es|ed)?|bug(?:fix)?|rework|revert|regression)\b",
        re.IGNORECASE,
    )
    for feature_id, feature in feature_by_id.items():
        story_ids = story_ids_by_feature[feature_id]
        blockers = [
            blocker
            for story_id in story_ids
            for blocker in blocker_rows_by_story.get(story_id, [])
        ]
        open_blockers = [
            blocker for blocker in blockers
            if blocker.get("status", "").casefold() not in {"resolved", "closed", "done"}
        ]
        if any(item["story_status"].casefold() == "blocked" for item in feature["work_items"]) or open_blockers:
            feature_status = "blocked"
        elif feature["story_count"] and feature["completed_story_count"] == feature["story_count"]:
            feature_status = "done"
        else:
            feature_status = "in_progress"

        linked_shas = feature_commit_shas[feature_id]
        matched_commits = [
            runtime_commits[sha]
            for sha in linked_shas
            if sha in runtime_commits
        ]
        matched_commits.sort(
            key=lambda commit: commit.get("date") or commit.get("committer_date") or ""
        )
        rework_commits = [
            commit for commit in matched_commits
            if (commit.get("message") or "").splitlines()
            and rework_pattern.search((commit.get("message") or "").splitlines()[0])
        ]
        has_commit_subjects = bool(matched_commits) and all(
            (commit.get("message") or "").splitlines() for commit in matched_commits
        )
        rework_pct = (
            round(len(rework_commits) / len(matched_commits) * 100, 2)
            if has_commit_subjects
            else None
        )
        changed_lines_by_sha = {
            sha: commit_details.get(sha, {}).get("changed_lines")
            for sha in linked_shas
            if sha in runtime_commits
        }
        all_change_stats_available = (
            bool(matched_commits)
            and all(value is not None for value in changed_lines_by_sha.values())
        )
        total_changed_lines = (
            sum(changed_lines_by_sha.values())
            if all_change_stats_available
            else None
        )
        rework_changed_lines = (
            sum(changed_lines_by_sha.get(commit["sha"], 0) for commit in rework_commits)
            if all_change_stats_available and has_commit_subjects
            else None
        )
        churn_pct = (
            round(rework_changed_lines / total_changed_lines * 100, 2)
            if rework_changed_lines is not None
            and total_changed_lines
            else None
        )

        feature_prs = []
        review_lags = []
        contributors: dict[str, set[str]] = {}

        def add_contributor(name: str, role: str) -> None:
            if name.strip():
                contributors.setdefault(name.strip(), set()).add(role)

        for item in feature["work_items"]:
            add_contributor(item.get("assignee", ""), "Jira assignee")

        for pr_number in sorted(feature_pr_numbers[feature_id], key=lambda value: int(value)):
            pull_request = pull_request_by_number.get(pr_number)
            if not pull_request:
                continue
            reviews = sorted(
                review_rows_by_pr.get(pr_number, []),
                key=lambda review: review.get("submitted_at", ""),
            )
            first_review_at = (
                reviews[0].get("submitted_at")
                if reviews
                else pull_request.get("first_review_at")
            )
            review_lag_hours = None
            if pull_request.get("created_at") and first_review_at:
                created_at = _metric_timestamp(
                    pull_request["created_at"], "created_at", f"PR {pr_number}"
                )
                reviewed_at = _metric_timestamp(
                    first_review_at, "first_review_at", f"PR {pr_number}"
                )
                review_lag_hours = round(
                    (reviewed_at - created_at).total_seconds() / 3600,
                    2,
                )
                if review_lag_hours < 0:
                    raise ValueError(f"PR {pr_number} was reviewed before it was created.")
                review_lags.append(review_lag_hours)
            add_contributor(pull_request.get("author", ""), "PR author")
            for review in reviews:
                add_contributor(review.get("reviewer", ""), "PR reviewer")
            feature_prs.append({
                "pr_number": pr_number,
                "title": pull_request.get("title"),
                "status": pull_request.get("status"),
                "author": pull_request.get("author"),
                "created_at": pull_request.get("created_at"),
                "first_review_at": first_review_at,
                "review_lag_hours": review_lag_hours,
                "merged_at": pull_request.get("merged_at"),
                "reviewers": sorted({
                    review.get("reviewer", "").strip()
                    for review in reviews
                    if review.get("reviewer", "").strip()
                }),
                "commit_count": len(
                    pr_commits_by_feature[feature_id].get(pr_number, set())
                    & set(runtime_commits)
                ),
                "story_ids": sorted(pr_stories.get(pr_number, set()) & story_ids),
            })

        commit_records = []
        for commit in matched_commits:
            sha = commit["sha"]
            detail = commit_details.get(sha, {})
            add_contributor(commit.get("author") or detail.get("author") or "", "Commit author")
            commit_records.append({
                "sha": sha,
                "message": commit.get("message"),
                "author": commit.get("author") or detail.get("author"),
                "date": commit.get("date") or commit.get("committer_date"),
                "url": commit.get("url") or detail.get("url"),
                "changed_lines": detail.get("changed_lines"),
            })

        linked_deployments = deployment_by_feature[feature_id]

        def first_successful_deployment(environment: str) -> str | None:
            completed = [
                deployment.get("completed_at", "")
                for deployment in linked_deployments
                if deployment.get("environment", "").casefold() == environment.casefold()
                and deployment.get("status", "").casefold() in {"success", "succeeded", "successful"}
                and deployment.get("completed_at")
            ]
            return min(completed) if completed else None

        merged_timestamps = [
            pull_request["merged_at"]
            for pull_request in feature_prs
            if pull_request.get("merged_at")
            and pull_request.get("status", "").casefold() == "merged"
        ]
        first_commit_at = (
            min(
                (
                    commit.get("date") or commit.get("committer_date")
                    for commit in matched_commits
                    if commit.get("date") or commit.get("committer_date")
                ),
                default=None,
            )
        )
        all_required_prs_merged = bool(feature_prs) and all(
            pull_request.get("status", "").casefold() == "merged"
            and pull_request.get("merged_at")
            for pull_request in feature_prs
        )
        feature_lead_time = None
        if (
            feature["story_count"] > 0
            and feature["completed_story_count"] == feature["story_count"]
            and all_required_prs_merged
            and first_commit_at
        ):
            first_commit_time = _metric_timestamp(
                first_commit_at, "first_commit_at", feature_id
            )
            last_merge_time = max(
                _metric_timestamp(
                    pull_request["merged_at"], "merged_at", f"PR {pull_request['pr_number']}"
                )
                for pull_request in feature_prs
            )
            elapsed_days = (last_merge_time - first_commit_time).total_seconds() / 86400
            if elapsed_days < 0:
                raise ValueError(f"Feature {feature_id} merged before its first linked commit.")
            feature_lead_time = round(elapsed_days, 2)
        development_start_at = feature.get("development_start_at")
        development_end_at = feature.get("development_end_at")
        feature.update({
            "parent_epic_id": feature["work_items"][0]["epic_id"],
            "parent_epic_title": feature["work_items"][0]["epic_title"],
            "status": feature_status,
            "feature_created_at": None,
            "commit_count": len(matched_commits),
            "linked_commit_count": len(linked_shas),
            "feature_lead_time_calendar_days": feature_lead_time,
            "commits": commit_records,
            "pull_request_count": len(feature_prs),
            "pull_requests": feature_prs,
            "average_pr_review_lag_hours": (
                round(mean(review_lags), 2) if review_lags else None
            ),
            "rework_pct": rework_pct,
            "code_churn_pct": churn_pct,
            "rework_commit_count": len(rework_commits) if has_commit_subjects else None,
            "rework_definition": (
                "Estimated from linked runtime commit subjects containing fix, bug, rework, "
                "revert, or regression terms."
            ),
            "code_churn_definition": (
                "Estimated share of changed lines in linked runtime commits classified as rework."
            ),
            "contributors": [
                {"name": name, "roles": sorted(roles)}
                for name, roles in sorted(contributors.items())
            ],
            "blockers": blockers,
            "timeline": {
                "feature_created_at": None,
                "development_started_at": development_start_at,
                "development_ended_at": development_end_at,
                "first_commit_at": first_commit_at,
                "code_merged_at": max(merged_timestamps) if merged_timestamps else None,
                "deployed_to_dev_at": first_successful_deployment("DEV"),
                "deployed_to_test_at": first_successful_deployment("TEST"),
                "deployed_to_prod_at": first_successful_deployment("PROD"),
            },
            "timeline_notes": {
                "feature_created_at": (
                    "No feature-level creation event is present in the supplied Jira tables."
                ),
                "commit_count": (
                    f"{len(matched_commits)} runtime commits matched exact SHAs from "
                    f"{len(linked_shas)} local PR-to-story commit links."
                ),
            },
        })

    return jira_analytics


def build_delivery_metrics(
    inputs: dict[str, list[dict[str, str]]],
    runtime_commit_data: dict[str, Any],
    as_of_date: date | None = None,
) -> dict[str, Any]:
    as_of = as_of_date or date.today()
    stories = inputs["stories"]
    selected_epic_id = stories[0]["epic_id"] if stories else None
    epic_stories = [
        story for story in stories if story.get("epic_id") == selected_epic_id
    ]
    epic = next(
        (row for row in inputs["epics"] if row.get("epic_id") == selected_epic_id),
        None,
    )
    story_points: dict[str, float] = {}
    for story in epic_stories:
        value = story.get("story_points", "").strip()
        try:
            points = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid story_points for {story['story_id']}: {value}") from exc
        if points < 0:
            raise ValueError(f"Story points cannot be negative for {story['story_id']}.")
        story_points[story["story_id"]] = points

    incomplete_stories = [
        story for story in epic_stories if not _is_complete(story.get("status", ""))
    ]
    remaining_points = sum(story_points[story["story_id"]] for story in incomplete_stories)
    total_points = sum(story_points.values())
    sprints = sorted(
        (row for row in inputs["sprints"] if row.get("epic_id") == selected_epic_id),
        key=lambda row: row.get("start_at", ""),
    )
    sprint_velocities: list[float] = []
    sprint_ranges: list[tuple[str, datetime, datetime]] = []
    boundaries_valid = True
    completion_timestamps_valid = True
    for sprint in sprints:
        start_value = sprint.get("start_at", "")
        end_value = sprint.get("end_at", "")
        if not start_value or not end_value:
            boundaries_valid = False
            continue
        start = _metric_timestamp(start_value, "start_at", sprint["sprint_id"])
        end = _metric_timestamp(end_value, "end_at", sprint["sprint_id"])
        if start is None or end is None:
            boundaries_valid = False
            continue
        if end < start:
            raise ValueError(f"Sprint {sprint['sprint_id']} ends before it starts.")
        start_text = start.date().isoformat()
        end_text = end.date().isoformat()
        completed_points = 0.0
        for story in epic_stories:
            if not _is_complete(story.get("status", "")):
                continue
            completed_at_value = story.get("completion_at", "")
            if not completed_at_value:
                completion_timestamps_valid = False
                continue
            completed_at = _metric_timestamp(
                completed_at_value, "completion_at", story["story_id"]
            )
            if completed_at and start_text <= completed_at.date().isoformat() <= end_text:
                completed_points += story_points[story["story_id"]]
        sprint_velocities.append(completed_points)
        sprint_ranges.append((sprint["sprint_id"], start, end))
    average_velocity = (
        mean(sprint_velocities)
        if sprint_velocities and boundaries_valid and completion_timestamps_valid
        else None
    )

    blocker_rows = inputs["blockers"]
    open_blockers = [
        row for row in blocker_rows if row.get("status", "").strip().casefold() == "open"
    ]
    blocker_delay_days: int | None = 0
    for blocker in open_blockers:
        severity = blocker.get("severity", "").strip().casefold()
        if severity == "high":
            blocker_delay_days += 2
        elif severity in {"medium", "low"}:
            blocker_delay_days += 1
        else:
            blocker_delay_days = None
            break

    pull_requests = inputs["pull_requests"]
    review_lags: list[float] = []
    for pr in pull_requests:
        if not pr.get("first_review_at"):
            continue
        created_at = _metric_timestamp(
            pr.get("created_at"), "created_at", f"PR {pr.get('pr_number', 'unknown')}"
        )
        first_review_at = _metric_timestamp(
            pr.get("first_review_at"), "first_review_at", f"PR {pr.get('pr_number', 'unknown')}"
        )
        if created_at is None or first_review_at is None:
            raise ValueError(
                f"PR {pr.get('pr_number', 'unknown')} has a review but is missing a timestamp."
            )
        lag = (first_review_at - created_at).total_seconds() / 3600
        if lag < 0:
            raise ValueError(f"PR {pr.get('pr_number', 'unknown')} has a review before creation.")
        review_lags.append(lag)
    average_review_lag = mean(review_lags) if review_lags else None

    deployments = inputs["deployments"]
    promotion_attempts = [
        row for row in deployments
        if row.get("deployment_kind", "").strip().casefold() == "promotion"
    ]
    failure_rate = (
        100 * sum(row.get("status", "").strip().casefold() == "failed" for row in promotion_attempts)
        / len(promotion_attempts)
        if promotion_attempts
        else None
    )
    releases = inputs["releases"]
    latest_release = max(
        releases,
        key=lambda row: _metric_timestamp(
            row.get("created_at"), "created_at", row.get("release_id", "release")
        ) or datetime.min.replace(tzinfo=timezone.utc),
        default=None,
    )
    pending_environments: list[str] | None = None
    if latest_release and deployments:
        successful_environments = {
            row.get("environment", "").strip().upper()
            for row in deployments
            if row.get("release_id") == latest_release.get("release_id")
            and row.get("deployment_kind", "").strip().casefold() == "promotion"
            and row.get("status", "").strip().casefold() == "success"
        }
        pending_environments = [
            environment for environment in ("DEV", "TEST", "PROD")
            if environment not in successful_environments
        ]

    runtime_commits = runtime_commit_data.get("eligible_commits", [])
    details_by_sha = runtime_commit_data.get("details_by_sha", {})
    detail_failures = runtime_commit_data.get("detail_failures", [])
    commit_provenance = {
        "source_type": "github_api",
        "source_files": [],
        "record_count": len(runtime_commits),
        "notes": "Runtime repository commit history.",
    }
    scenario_rows = pull_requests + deployments + releases
    local_git_provenance = _local_data_provenance(
        [
            "data/github_pull_requests.csv",
            "data/github_deployments.csv",
            "data/github_releases.csv",
        ],
        len(scenario_rows),
    )
    mixed_provenance = {
        "source_type": "mixed_sources",
        "source_files": [
            "data/jira_stories.csv",
            "data/jira_sprints.csv",
            "data/jira_blockers.csv",
            "data/github_pull_requests.csv",
            "data/github_deployments.csv",
            "data/github_releases.csv",
        ],
        "runtime_repository": True,
        "notes": (
            "Jira and local GitHub tables contain owner-provided actual records; "
            "runtime commit evidence is fetched from the selected repository."
        ),
    }

    planned_date = None
    if epic and epic.get("planned_completion_at"):
        planned_at = _metric_timestamp(
            epic["planned_completion_at"], "planned_completion_at", selected_epic_id or "epic"
        )
        planned_date = planned_at.date() if planned_at else None

    forecast_days: float | None = None
    forecast_date: date | None = None
    forecast_missing: list[str] = []
    if total_points <= 0:
        forecast_missing.append("story points are missing or zero")
    if average_velocity is None or average_velocity <= 0:
        forecast_missing.append("positive historical sprint velocity is unavailable")
    if not blocker_rows:
        forecast_missing.append("blocker data is unavailable")
    elif blocker_delay_days is None:
        forecast_missing.append("severity for one or more open blockers is unavailable")
    if average_review_lag is None:
        forecast_missing.append("review data is unavailable")
    if pending_environments is None:
        forecast_missing.append("deployment readiness is unavailable")
    if not epic or not planned_date:
        forecast_missing.append("planned epic completion is unavailable")
    if (
        not forecast_missing
        and blocker_delay_days is not None
        and average_review_lag is not None
        and average_velocity is not None
        and pending_environments is not None
    ):
        review_delay_days = min(average_review_lag / 24, 5)
        deployment_delay_days = 2 * len(pending_environments or [])
        development_days = remaining_points / average_velocity * 14
        forecast_days = (
            development_days
            + blocker_delay_days
            + review_delay_days
            + deployment_delay_days
        )
        forecast_date = as_of + timedelta(days=math.ceil(forecast_days))
    planned_vs_forecast_value = (
        forecast_date.isoformat() if forecast_date else None
    )
    planned_detail = ""
    if forecast_date and planned_date:
        variance_days = (forecast_date - planned_date).days
        if variance_days > 0:
            planned_detail = (
                f"Planned {_display_calendar_date(planned_date)} · {variance_days} days late · "
                "local PR/deployment records"
            )
        elif variance_days < 0:
            planned_detail = (
                f"Planned {_display_calendar_date(planned_date)} · {abs(variance_days)} days early · "
                "local PR/deployment records"
            )
        else:
            planned_detail = (
                f"Planned {_display_calendar_date(planned_date)} · on plan · "
                "local PR/deployment records"
            )
    forecast_metric = _delivery_metric(
        planned_vs_forecast_value,
        "calendar_date",
        _display_calendar_date(forecast_date) if forecast_date else "Unavailable",
        "Forecast date from remaining points / mean completed story points per sprint × 14 days, plus blocker, review, and pending deployment-stage delays.",
        planned_detail,
        mixed_provenance,
        status="estimated",
        unavailable_reason="Forecast unavailable: " + "; ".join(forecast_missing),
    )
    forecast_metric["planned_date"] = planned_date.isoformat() if planned_date else None
    forecast_metric["forecast_days"] = round(forecast_days, 1) if forecast_days is not None else None

    rework_pattern = re.compile(
        r"\b(?:fix(?:es|ed)?|bug(?:fix)?|rework|revert|regression)\b", re.I
    )
    commit_subjects = [
        (commit.get("message") or "").splitlines()[0].strip()
        for commit in runtime_commits
    ]
    rework_commits = [
        commit for commit, subject in zip(runtime_commits, commit_subjects)
        if rework_pattern.search(subject)
    ]
    rework_pct = (
        100 * len(rework_commits) / len(runtime_commits)
        if runtime_commits and all(commit_subjects)
        else None
    )

    incomplete_count = len(incomplete_stories)
    epic_story_ids = {story["story_id"] for story in epic_stories}
    blocked_story_ids = {
        row.get("story_id") for row in open_blockers
        if row.get("story_id") in epic_story_ids
    }
    overdue_count = sum(
        bool(story.get("planned_completion_at"))
        and story["planned_completion_at"][:10] < as_of.isoformat()
        for story in incomplete_stories
    )
    risk_missing: list[str] = []
    if not epic_stories or total_points <= 0:
        risk_missing.append("story point totals are unavailable")
    if not blocker_rows:
        risk_missing.append("blocker data is unavailable")
    if average_review_lag is None:
        risk_missing.append("review data is unavailable")
    if not runtime_commits:
        risk_missing.append("runtime repository commits are unavailable")
    elif rework_pct is None:
        risk_missing.append("runtime commit subjects are incomplete for rework estimation")
    if failure_rate is None:
        risk_missing.append("deployment failure rate is unavailable")
    if any(not story.get("planned_completion_at") for story in incomplete_stories):
        risk_missing.append("planned completion dates for incomplete stories are unavailable")
    if incomplete_count == 0 and overdue_count:
        risk_missing.append("overdue incomplete-story denominator is unavailable")
    risk_score: float | None = None
    if not risk_missing and rework_pct is not None:
        risk_score = 100 * (
            0.35 * remaining_points / total_points
            + 0.20 * len(blocked_story_ids) / len(epic_stories)
            + 0.15 * min(average_review_lag / 48, 1)
            + 0.10 * rework_pct / 100
            + 0.10 * failure_rate / 100
            + 0.10 * (overdue_count / incomplete_count if incomplete_count else 0)
        )
    risk_metric = _delivery_metric(
        round(risk_score, 1) if risk_score is not None else None,
        "score",
        f"{risk_score:.1f} / 100" if risk_score is not None else "Unavailable",
        "Weighted score of remaining story points, blocked stories, review lag, estimated rework, deployment failure rate, and overdue incomplete stories.",
        (
            f"Deterministic mixed-source estimate · local PR/deployment records · "
            f"as of {_display_calendar_date(as_of)}"
        ),
        mixed_provenance,
        status="estimated",
        unavailable_reason="Risk score unavailable: " + "; ".join(risk_missing),
    )

    velocity_change: float | None = None
    velocity_detail = "Commit velocity change requires two sprints with runtime commit timestamps."
    velocity_timestamps_valid = bool(runtime_commits)
    if len(sprint_ranges) >= 2 and runtime_commits:
        previous_sprint, current_sprint = sprint_ranges[-2], sprint_ranges[-1]
        sprint_commit_counts = []
        for _, start, end in (previous_sprint, current_sprint):
            count = 0
            for commit in runtime_commits:
                timestamp = _metric_timestamp(
                    commit.get("committer_date") or commit.get("date"),
                    "commit timestamp",
                    commit.get("sha", "unknown SHA"),
                )
                if timestamp is None:
                    velocity_timestamps_valid = False
                elif start <= timestamp <= end:
                    count += 1
            sprint_commit_counts.append(count)
        previous_count, current_count = sprint_commit_counts
        if previous_count and velocity_timestamps_valid:
            velocity_change = 100 * (current_count - previous_count) / previous_count
        velocity_detail = (
            f"{current_sprint[0]}: {current_count} vs {previous_sprint[0]}: {previous_count} · "
            "repository-wide commits"
        )
    velocity_metric = _delivery_metric(
        round(velocity_change, 2) if velocity_change is not None else None,
        "percent",
        f"{velocity_change:+.2f}%" if velocity_change is not None else "Unavailable",
        "Percentage change in runtime repository commit count versus the previous sprint.",
        velocity_detail,
        commit_provenance,
        unavailable_reason="Commit velocity change unavailable: previous sprint has zero commits or sprint/commit timestamps are missing.",
    )

    rework_metric = _delivery_metric(
        round(rework_pct, 2) if rework_pct is not None else None,
        "percent",
        f"{rework_pct:.2f}%" if rework_pct is not None else "Unavailable",
        "Estimated share of runtime commits whose subject contains a fix, bug, rework, revert, or regression keyword.",
        (
            f"Message-keyword estimate · {len(rework_commits)} of {len(runtime_commits)} repository commits"
            if rework_pct is not None
            else "Message-keyword estimate unavailable because commit subjects are missing"
        ),
        commit_provenance,
        status="estimated",
        unavailable_reason="Rework percentage unavailable because runtime commits were not returned.",
    )

    total_changed_lines = 0
    rework_changed_lines = 0
    lines_complete = bool(runtime_commits) and not detail_failures and rework_pct is not None
    if lines_complete:
        for commit in runtime_commits:
            details = details_by_sha.get(commit.get("sha"))
            if not details or details.get("changed_lines") is None:
                lines_complete = False
                break
            changed_lines = details["changed_lines"]
            total_changed_lines += changed_lines
            if commit in rework_commits:
                rework_changed_lines += changed_lines
    churn_pct = (
        100 * rework_changed_lines / total_changed_lines
        if lines_complete and total_changed_lines > 0
        else None
    )
    churn_reason = (
        "Code churn unavailable because runtime commit change statistics could not be retrieved for every eligible commit."
        if detail_failures or not lines_complete
        else "Code churn unavailable because the repository has no changed lines."
    )
    churn_metric = _delivery_metric(
        round(churn_pct, 2) if churn_pct is not None else None,
        "percent",
        f"{churn_pct:.2f}%" if churn_pct is not None else "Unavailable",
        "Estimated share of changed lines belonging to commits classified as rework by subject keywords.",
        f"Message-keyword estimate · {rework_changed_lines} of {total_changed_lines} changed lines",
        {
            **commit_provenance,
            "detail_failure_count": len(detail_failures),
            "notes": (
                f"Runtime commit statistics; keyword-based rework estimate. "
                f"{len(detail_failures)} detail requests failed."
            ),
        },
        status="estimated",
        unavailable_reason=churn_reason,
    )

    review_provenance = _local_data_provenance(
        ["data/github_pull_requests.csv"], len(pull_requests)
    )
    return {
        "as_of_date": as_of.isoformat(),
        "planned_vs_forecast": forecast_metric,
        "delay_risk_score": risk_metric,
        "commit_velocity_change": velocity_metric,
        "avg_pr_review_lag": _delivery_metric(
            round(average_review_lag, 2) if average_review_lag is not None else None,
            "hours",
            f"{average_review_lag:.2f} hours" if average_review_lag is not None else "Unavailable",
            "Mean elapsed time from PR creation to first review for PRs with a review.",
            f"{len(review_lags)} reviewed PRs · local PR source records",
            review_provenance,
            status="calculated",
            unavailable_reason="Average PR review lag unavailable because no reviewed PR records were found.",
        ),
        "rework_pct": rework_metric,
        "code_churn_pct": churn_metric,
    }


def build_analysis_prompt(
    repository_url: str,
    jira_evidence: dict[str, Any],
) -> str:
    jira_context = json.dumps(jira_evidence, ensure_ascii=False)

    return (
        "Analyze the supplied local data tables and the runtime GitHub repository. "
        "Return the complete engineering "
        "intelligence dashboard JSON report required by the supplied schema. "
        f"Repository: {repository_url}. Use GitHub MCP read-only tools only for "
        "runtime repository commits. Use the tables in data/ for all other Jira, "
        "pull-request, review, CI, deployment, release, and failure evidence. "
        "Treat runtime repository commit totals as repository-wide context; do not "
        "attribute them to Jira stories or features without an exact SHA link. "
        "Treat the owner-provided local CSV records as actual Jira and GitHub source "
        "records; use source_type=local_dataset and event_reality=actual_platform_event. "
        "Do not assign them a different source type or claim they were fetched live "
        "during this analysis. The provided Jira analytics are "
        "the authoritative source for work-item counts and durations. Preserve their "
        "values and definitions; do not recalculate Jira durations from GitHub "
        "timestamps. The Jira story table has no repository or commit fields. Use "
        "exact story and SHA relationships from github_pull_requests.csv and "
        "github_pr_commits.csv; do not infer them from matching titles, dates, or "
        "similar IDs. "
        "Load DATA_DICTIONARY.csv, calculation_rules.csv, and the relevant local "
        "source tables before analyzing. Do not use data/github_commits.csv or "
        "data/sample_dashboard_output.json as commit evidence or calculated truth. "
        "Do not claim repository-wide GitHub metrics are feature-level or use them "
        "to populate Jira work-item metrics. Sprint boundaries are present in "
        "data/jira_sprints.csv. Inspect runtime repository commit messages for the "
        "literal [SYNTHETIC] marker; report those commits separately as generated "
        "history and do not use them to "
        "claim real team velocity, rework, or delivery behavior. Never infer a Jira "
        "story-to-commit link from similar IDs, titles, or dates. For every local "
        "feature, include a feature-scoped AI insight with feature_id set to the exact "
        "feature ID and evidence_refs tied to its source stories or linked delivery "
        "records; if the evidence supports no risk, summarize verified progress "
        "without inventing a concern. Use story points "
        "and priority from the Jira source tables; report missing values as "
        "unavailable. Use story development_start_at and completion_at for Jira "
        "cycle time, and the calculations documented in data/calculation_rules.csv. "
        "Identify the local source tables in provenance; do not claim those records "
        "were fetched live during this analysis. Cite source "
        "evidence and separate repository-level context from "
        "Jira-derived feature analytics. Include up to six recent non-synthetic "
        "GitHub commit records in commits.records with the exact source message in "
        "summary, source timestamp in occurred_at, SHA in record_id, and GitHub URL. "
        "Return only the schema-conforming JSON object.\n\n"
        f"Jira analytics and source classification:\n{jira_context}"
    )


def event_status(event: Any) -> dict[str, str] | None:
    calls = event.get_function_calls()
    if calls:
        names = {
            call.name.rsplit("__", 1)[-1]
            for call in calls
            if call.name
        }
        if "load_engineering_dataset" in names:
            return {"step": "sources", "message": "Checking the dashboard schema and Jira sample data"}
        if names.intersection({"pull_request_read", "list_pull_requests"}):
            return {"step": "pull_requests", "message": "Inspecting pull-request review and lifecycle evidence"}
        if names.intersection({
            "actions_get",
            "actions_list",
            "get_commit",
            "get_file_contents",
            "list_branches",
            "list_commits",
            "search_code",
            "search_repositories",
        }):
            return {"step": "github", "message": "Collecting repository practices through GitHub MCP"}
        return {"step": "tools", "message": "The agent is collecting supporting evidence"}
    if event.is_final_response():
        return {"step": "metrics", "message": "Agent report validated; calculating delivery metrics"}
    return None


def event_text(event: Any) -> str:
    content = getattr(event, "content", None)
    parts = getattr(content, "parts", None) or []
    return "\n".join(part.text for part in parts if getattr(part, "text", None))


def parse_report(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, count=1, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned, count=1)
    try:
        try:
            report = json.loads(cleaned)
        except json.JSONDecodeError:
            start = cleaned.find("{")
            if start < 0:
                raise
            report, end = json.JSONDecoder().raw_decode(cleaned, start)
            if cleaned[end:].strip().strip("`").strip():
                raise ValueError("The agent returned extra text outside the dashboard JSON object.")
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"The agent returned invalid JSON near line {exc.lineno}, column {exc.colno}: {exc.msg}."
        ) from exc

    if not isinstance(report, dict):
        raise ValueError("The agent response must be a JSON object.")
    errors = sorted(report_validator.iter_errors(report), key=lambda error: list(error.absolute_path))
    if errors:
        first = errors[0]
        location = ".".join(str(part) for part in first.absolute_path) or "report"
        raise ValueError(f"The agent report does not match the dashboard schema at {location}: {first.message}")
    return report


def stamp_report_generated_at(report: dict[str, Any]) -> dict[str, Any]:
    report["generated_at"] = (
        datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    )
    return report


def sse(event_name: str, data: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ready", "agent": root_agent.name}


@app.post("/api/analyze")
async def analyze(request: AnalysisRequest, http_request: Request) -> StreamingResponse:
    try:
        repository_url = canonical_repository_url(request.repository_url)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if not os.getenv("GITHUB_TOKEN", "").strip():
        raise HTTPException(
            status_code=503,
            detail=(
                "GitHub MCP authentication is not configured. Set GITHUB_TOKEN in "
                "git_analyzer_agent/.env and restart the dashboard."
            ),
        )

    if analysis_lock.locked():
        raise HTTPException(status_code=409, detail="Another repository analysis is already running.")

    async def stream():
        async with analysis_lock:
            yield sse("status", {"step": "agent", "message": "Starting the repository analysis agent"})
            session = await session_service.create_session(
                app_name=APP_NAME,
                user_id="dashboard-user",
                session_id=str(uuid.uuid4()),
            )
            try:
                jira_evidence = load_jira_evidence()
                delivery_metric_inputs = load_delivery_metric_inputs()
                prompt = build_analysis_prompt(repository_url, jira_evidence)
                message = types.Content(role="user", parts=[types.Part(text=prompt)])
                report = None
                for attempt in range(2):
                    final_text = ""
                    async for event in runner.run_async(
                        user_id=session.user_id,
                        session_id=session.id,
                        new_message=message,
                    ):
                        if await http_request.is_disconnected():
                            return
                        status = event_status(event)
                        if status:
                            yield sse("status", status)
                        if event.is_final_response():
                            final_text = event_text(event)

                    if not final_text:
                        raise ValueError("The agent finished without returning a report.")
                    try:
                        report = parse_report(final_text)
                        break
                    except ValueError as exc:
                        if attempt == 1:
                            raise
                        yield sse(
                            "status",
                            {
                                "step": "repair",
                                "message": "Checking the report format and asking the agent to correct it",
                            },
                        )
                        message = types.Content(
                            role="user",
                            parts=[
                                types.Part(
                                    text=(
                                        "Your previous response did not pass the dashboard JSON parser/schema "
                                        f"({exc}). Read the dashboard schema again with load_engineering_dataset, "
                                        "then regenerate the complete report. Return exactly one valid JSON "
                                        "object with all required fields; no prose, markdown, or trailing text. "
                                        "Do not invent missing evidence."
                                    )
                                )
                            ],
                        )
                if report is None:
                    raise ValueError("The agent did not produce a schema-valid report.")
                stamp_report_generated_at(report)
                repository_parts = urlparse(repository_url).path.strip("/").split("/")
                yield sse(
                    "status",
                    {
                        "step": "metrics",
                        "message": "Calculating delivery metrics from local tables and runtime repository commits",
                    },
                )
                runtime_commit_data = await asyncio.to_thread(
                    fetch_runtime_commit_data, repository_parts[0], repository_parts[1]
                )
                delivery_metrics = await asyncio.to_thread(
                    build_delivery_metrics, delivery_metric_inputs, runtime_commit_data
                )
                jira_analytics = await asyncio.to_thread(
                    build_feature_delivery_details,
                    jira_evidence["analytics"],
                    delivery_metric_inputs,
                    runtime_commit_data,
                )
                yield sse(
                    "status",
                    {"step": "complete", "message": "Delivery metrics calculated; preparing the dashboard"},
                )
                yield sse(
                    "result",
                    {
                        "report": report,
                        "jira_analytics": jira_analytics,
                        "delivery_metrics": delivery_metrics,
                    },
                )
            except Exception as exc:
                yield sse("error", {"message": str(exc)})

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


app.mount("/", StaticFiles(directory=DASHBOARD_ROOT, html=True), name="dashboard")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="info")
