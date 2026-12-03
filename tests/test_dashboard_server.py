import json
import sys
from datetime import date
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from engineering_intelligence_dashboard.server import (  # noqa: E402
    build_jira_analytics,
    build_analysis_prompt,
    build_delivery_metrics,
    build_feature_delivery_details,
    canonical_repository_url,
    fetch_runtime_commit_data,
    load_delivery_metric_inputs,
    load_jira_evidence,
    load_local_data_table,
    parse_report,
    stamp_report_generated_at,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://github.com/Manojkumar038/banking-platform", "https://github.com/Manojkumar038/banking-platform"),
        ("http://www.github.com/example/repo.git", "https://github.com/example/repo"),
        ("owner/repo", "https://github.com/owner/repo"),
    ],
)
def test_canonical_repository_url(value, expected):
    assert canonical_repository_url(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "https://example.com/owner/repo",
        "https://github.com/owner",
        "https://github.com/owner/repo/issues",
        "https://github.com/owner/repo?tab=readme",
        "https://github.com/owner/repo@evil",
    ],
)
def test_canonical_repository_url_rejects_non_repository_urls(value):
    with pytest.raises(ValueError):
        canonical_repository_url(value)


def test_parse_report_checks_the_dashboard_schema():
    schema_path = PROJECT_ROOT / "git_analyzer_agent" / "engineering_intelligence_dashboard.schema.json"
    report_path = PROJECT_ROOT / "engineering_intelligence_dashboard" / "banking-platform-dashboard.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    report = json.loads(report_path.read_text(encoding="utf-8"))
    from jsonschema import Draft202012Validator

    Draft202012Validator.check_schema(schema)
    assert parse_report(json.dumps(report))["repository"]["full_name"] == "Manojkumar038/banking-platform"


def test_parse_report_rejects_invalid_json():
    with pytest.raises(ValueError, match="invalid JSON"):
        parse_report("{not json}")


def test_parse_report_accepts_fenced_json():
    report_path = PROJECT_ROOT / "engineering_intelligence_dashboard" / "banking-platform-dashboard.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert parse_report(f"```json\n{json.dumps(report)}\n```")["repository"]["full_name"] == "Manojkumar038/banking-platform"


def test_parse_report_rejects_schema_invalid_objects():
    with pytest.raises(ValueError, match="does not match the dashboard schema"):
        parse_report('{"repository": {}}')


def test_generated_timestamp_comes_from_the_local_server():
    report = {"generated_at": "2000-01-01T00:00:00Z"}
    generated = stamp_report_generated_at(report)["generated_at"]
    assert generated != "2000-01-01T00:00:00Z"
    assert generated.endswith("Z")


def test_data_folder_jira_tables_calculate_feature_and_sprint_metrics():
    evidence = load_jira_evidence()
    analytics = evidence["analytics"]

    assert evidence["source_file"] == "data/jira_stories.csv"
    assert analytics["source_file"] == evidence["source_file"]
    assert "no runtime repository identifier" in analytics["source_classification"]
    assert analytics["work_item_count"] == 23
    assert analytics["story_count"] == 23
    assert analytics["completed_story_count"] == 14
    assert len(analytics["features"]) == 6
    assert len(analytics["sprints"]) == 6

    premium = next(
        feature for feature in analytics["features"]
        if feature["feature_id"] == "Premium Calculation"
    )
    assert premium["issue_count"] == 5
    assert premium["completed_story_count"] == 5
    assert premium["feature_lead_time_calendar_days"] is None
    assert "first associated runtime repository commit" in analytics["metric_definitions"]["feature_lead_time_calendar_days"]
    assert premium["sprints"][0]["sprint_id"] == "SPRINT-1"
    assert premium["change_tickets"]["count"] == 0
    assert analytics["sprints"][0]["sprint_id"] == "SPRINT-1"
    assert analytics["sprints"][4]["sprint_id"] == "SPRINT-5"
    assert analytics["sprints"][4]["story_count"] == 0


def test_delivery_metrics_use_runtime_commits_and_local_source_tables():
    inputs = {
        "stories": [
            {
                "story_id": "S-1", "epic_id": "E-1", "sprint_id": "SP-1",
                "story_points": "5", "status": "Done",
                "completion_at": "2026-06-10T12:00:00+00:00",
                "planned_completion_at": "2026-06-10T23:59:00+00:00",
            },
            {
                "story_id": "S-2", "epic_id": "E-1", "sprint_id": "SP-2",
                "story_points": "5", "status": "In Progress",
                "completion_at": "", "planned_completion_at": "2026-06-20T23:59:00+00:00",
            },
        ],
        "epics": [{"epic_id": "E-1", "planned_completion_at": "2026-06-30T23:59:00+00:00"}],
        "sprints": [
            {"epic_id": "E-1", "sprint_id": "SP-1", "start_at": "2026-06-01T00:00:00+00:00", "end_at": "2026-06-14T23:59:00+00:00"},
            {"epic_id": "E-1", "sprint_id": "SP-2", "start_at": "2026-06-15T00:00:00+00:00", "end_at": "2026-06-28T23:59:00+00:00"},
        ],
        "blockers": [{"blocker_id": "B-1", "story_id": "S-2", "status": "OPEN", "severity": "HIGH"}],
        "pull_requests": [
            {"pr_number": "1", "created_at": "2026-06-15T10:00:00+00:00", "first_review_at": "2026-06-15T22:00:00+00:00", "source_status": "actual"},
        ],
        "deployments": [
            {"release_id": "R-1", "environment": "DEV", "status": "FAILED", "deployment_kind": "PROMOTION", "source_status": "actual"},
            {"release_id": "R-2", "environment": "DEV", "status": "SUCCESS", "deployment_kind": "PROMOTION", "source_status": "actual"},
        ],
        "releases": [
            {"release_id": "R-2", "created_at": "2026-06-15T12:00:00+00:00", "status": "PARTIALLY_PROMOTED", "source_status": "actual"},
        ],
    }
    commits = [
        {"sha": "a", "message": "Add feature", "date": "2026-06-02T12:00:00Z"},
        {"sha": "b", "message": "Fix defect", "date": "2026-06-16T12:00:00Z"},
    ]
    runtime_data = {
        "commits": commits,
        "eligible_commits": commits,
        "details_by_sha": {
            "a": {"changed_lines": 10},
            "b": {"changed_lines": 20},
        },
        "detail_failures": [],
    }

    metrics = build_delivery_metrics(inputs, runtime_data, date.fromisoformat("2026-06-15"))

    assert metrics["planned_vs_forecast"]["value"] == "2026-07-20"
    assert metrics["planned_vs_forecast"]["forecast_days"] == 34.5
    assert metrics["planned_vs_forecast"]["detail"] == (
        "Planned Jun 30, 2026 · 20 days late · local PR/deployment records"
    )
    assert metrics["delay_risk_score"]["value"] == 41.2
    assert metrics["commit_velocity_change"]["value"] == 0
    assert metrics["avg_pr_review_lag"]["value"] == 12
    assert metrics["avg_pr_review_lag"]["provenance"]["source_type"] == "local_dataset"
    assert metrics["avg_pr_review_lag"]["status"] == "calculated"
    assert metrics["rework_pct"]["value"] == 50
    assert metrics["code_churn_pct"]["value"] == 66.67


def test_delivery_metrics_mark_unavailable_inputs_and_incomplete_commit_stats():
    inputs = {
        "stories": [
            {"story_id": "S-1", "epic_id": "E-1", "sprint_id": "SP-1", "story_points": "1", "status": "In Progress", "planned_completion_at": "2026-06-30"},
        ],
        "epics": [{"epic_id": "E-1", "planned_completion_at": "2026-06-30"}],
        "sprints": [{"epic_id": "E-1", "sprint_id": "SP-1", "start_at": "2026-06-01", "end_at": "2026-06-14"}],
        "blockers": [{"blocker_id": "B-1", "story_id": "S-1", "status": "OPEN", "severity": "LOW"}],
        "pull_requests": [],
        "deployments": [{"release_id": "R-1", "environment": "DEV", "status": "SUCCESS", "deployment_kind": "PROMOTION"}],
        "releases": [{"release_id": "R-1", "created_at": "2026-06-10", "status": "PARTIALLY_PROMOTED"}],
    }
    commits = [{"sha": "a", "message": "Fix issue", "date": "2026-06-02T12:00:00Z"}]
    metrics = build_delivery_metrics(
        inputs,
        {"commits": commits, "eligible_commits": commits, "details_by_sha": {}, "detail_failures": ["a: rate limited"]},
        date.fromisoformat("2026-06-15"),
    )

    assert metrics["planned_vs_forecast"]["status"] == "not_available"
    assert "review data is unavailable" in metrics["planned_vs_forecast"]["detail"]
    assert metrics["delay_risk_score"]["status"] == "not_available"
    assert metrics["rework_pct"]["value"] == 100
    assert metrics["code_churn_pct"]["status"] == "not_available"
    assert "could not be retrieved" in metrics["code_churn_pct"]["detail"]


def test_feature_details_use_explicit_story_commit_pr_and_deployment_links():
    analytics = {
        "features": [{
            "feature_id": "Rating API",
            "feature_title": "Rating API",
            "story_count": 1,
            "completed_story_count": 0,
            "development_start_at": "2026-06-02T11:00:00+05:30",
            "development_end_at": None,
            "feature_lead_time_calendar_days": None,
            "work_items": [{
                "story_id": "STORY-1",
                "epic_id": "EPIC-1",
                "epic_title": "Delivery",
                "story_status": "In Progress",
                "assignee": "Developer One",
            }],
        }],
    }
    inputs = {
        "pull_requests": [{
            "pr_number": "10",
            "title": "Implement rating endpoint",
            "author": "Developer Two",
            "created_at": "2026-06-03T09:00:00+05:30",
            "first_review_at": "2026-06-03T21:00:00+05:30",
            "merged_at": "2026-06-04T10:00:00+05:30",
            "status": "MERGED",
            "related_story_ids": "STORY-1",
        }],
        "pr_commits": [
            {"pr_number": "10", "commit_sha": "linked-sha", "story_id": "STORY-1"},
            {"pr_number": "10", "commit_sha": "not-in-runtime", "story_id": "STORY-1"},
        ],
        "pr_reviews": [{
            "pr_number": "10",
            "reviewer": "Reviewer One",
            "submitted_at": "2026-06-03T21:00:00+05:30",
            "state": "APPROVED",
        }],
        "blockers": [{
            "blocker_id": "BLK-1",
            "story_id": "STORY-1",
            "description": "Waiting on an approval",
            "status": "OPEN",
            "severity": "HIGH",
        }],
        "deployments": [
            {
                "commit_sha": "linked-sha",
                "environment": "DEV",
                "status": "SUCCESS",
                "completed_at": "2026-06-05T12:00:00+05:30",
            },
            {
                "commit_sha": "unlinked-sha",
                "environment": "PROD",
                "status": "SUCCESS",
                "completed_at": "2026-06-06T12:00:00+05:30",
            },
        ],
    }
    runtime_data = {
        "eligible_commits": [{
            "sha": "linked-sha",
            "message": "fix: align rating validation",
            "author": "Developer Three",
            "date": "2026-06-03T07:00:00Z",
        }],
        "details_by_sha": {"linked-sha": {"changed_lines": 12}},
    }

    result = build_feature_delivery_details(analytics, inputs, runtime_data)
    feature = result["features"][0]

    assert feature["parent_epic_id"] == "EPIC-1"
    assert feature["status"] == "blocked"
    assert feature["commit_count"] == 1
    assert feature["linked_commit_count"] == 2
    assert feature["average_pr_review_lag_hours"] == 12
    assert feature["rework_pct"] == 100
    assert feature["code_churn_pct"] == 100
    assert feature["timeline"]["first_commit_at"] == "2026-06-03T07:00:00Z"
    assert feature["timeline"]["code_merged_at"] == "2026-06-04T10:00:00+05:30"
    assert feature["timeline"]["deployed_to_dev_at"] == "2026-06-05T12:00:00+05:30"
    assert feature["timeline"]["deployed_to_prod_at"] is None
    assert feature["feature_lead_time_calendar_days"] is None

    completed_analytics = {
        "features": [{
            **analytics["features"][0],
            "completed_story_count": 1,
            "work_items": [{
                **analytics["features"][0]["work_items"][0],
                "story_status": "Done",
            }],
        }],
    }
    completed_inputs = {**inputs, "blockers": []}
    completed_feature = build_feature_delivery_details(
        completed_analytics,
        completed_inputs,
        runtime_data,
    )["features"][0]
    assert completed_feature["feature_lead_time_calendar_days"] == 0.9


def test_runtime_commit_metrics_exclude_explicit_synthetic_records(monkeypatch):
    from engineering_intelligence_dashboard import server

    commits = [
        {"sha": "actual", "message": "feature", "date": "2026-06-01T00:00:00Z"},
        {"sha": "synthetic", "message": "[SYNTHETIC] sample", "date": "2026-06-01T00:00:00Z"},
    ]
    monkeypatch.setattr(server, "get_github_commits", lambda owner, repo: {"commits": commits})
    monkeypatch.setattr(
        server,
        "get_github_commit_details",
        lambda owner, repo, sha: {"sha": sha, "changed_lines": 10},
    )

    result = fetch_runtime_commit_data("owner", "repo")

    assert [commit["sha"] for commit in result["eligible_commits"]] == ["actual"]
    assert list(result["details_by_sha"]) == ["actual"]


def test_delivery_metric_inputs_load_local_actual_records():
    inputs = load_delivery_metric_inputs()

    assert len(inputs["pull_requests"]) == 25
    assert len(inputs["deployments"]) == 22
    assert all(row["source_status"] == "actual" for row in inputs["pull_requests"])
    assert all(row["source_status"] == "actual" for row in inputs["deployments"])


def test_all_local_github_source_tables_are_marked_actual():
    source_files = [
        "github_deployment_approvals.csv",
        "github_deployments.csv",
        "github_failure_logs.csv",
        "github_pr_reviews.csv",
        "github_pull_requests.csv",
        "github_releases.csv",
        "github_workflow_jobs.csv",
        "github_workflow_runs.csv",
    ]

    for source_file in source_files:
        rows = load_local_data_table(source_file, {"source_status"})
        assert rows
        assert all(row["source_status"] == "actual" for row in rows), source_file


def test_jira_analytics_rejects_an_empty_sample():
    with pytest.raises(ValueError, match="contains no work-item rows"):
        build_jira_analytics([])


def test_agent_uses_read_only_github_mcp_tools():
    from git_analyzer_agent.agent import (
        GITHUB_MCP_SERVER_URL,
        GITHUB_MCP_TOOLS,
        github_mcp_toolset,
        root_agent,
    )
    from google.adk.tools.mcp_tool import McpToolset

    assert GITHUB_MCP_SERVER_URL.startswith("https://")
    assert isinstance(github_mcp_toolset, McpToolset)
    assert github_mcp_toolset in root_agent.tools
    assert set(GITHUB_MCP_TOOLS) == {"get_commit", "list_commits"}
    assert not any(name.startswith(("create_", "update_", "delete_")) for name in GITHUB_MCP_TOOLS)
    assert "[SYNTHETIC]" in root_agent.instruction
    assert "exact commit message" in root_agent.instruction
    assert "data/jira_stories.csv" in root_agent.instruction
    assert "data/github_commits.csv" in root_agent.instruction
    assert "feature-scoped insight" in root_agent.instruction


def test_local_source_data_is_not_filtered_by_runtime_repository():
    evidence = load_jira_evidence()
    prompt = build_analysis_prompt("https://github.com/example/other-repo", evidence)

    assert len(evidence["analytics"]["features"]) == 6
    assert "no runtime repository identifier or commit links" in prompt
    assert "GitHub MCP read-only tools only for runtime repository commits" in prompt
    assert "authoritative source for work-item counts and durations" in prompt
    assert "repository-wide context" in prompt
    assert "data/sample_dashboard_output.json" in prompt
    assert "Do not claim repository-wide GitHub metrics are feature-level" in prompt
    assert "feature-scoped AI insight" in prompt
    assert "[SYNTHETIC]" in prompt
    assert "do not use them to claim real team velocity" in prompt
    assert "exact source message" in prompt


def test_dataset_loader_accepts_data_paths_and_rejects_traversal():
    from git_analyzer_agent.agent import load_engineering_dataset

    dataset = load_engineering_dataset("data/jira_stories.csv")
    assert len(dataset["rows"]) == 23
    assert load_engineering_dataset("data/../DATA_DICTIONARY.csv")["error"]


def test_report_schema_preserves_exact_commit_messages_and_timestamps():
    report_path = PROJECT_ROOT / "engineering_intelligence_dashboard" / "banking-platform-dashboard.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    report["engineering_analytics"]["commits"]["records"] = [{
        "record_type": "commit",
        "record_id": "abc123",
        "url": "https://github.com/example/repo/commit/abc123",
        "source_type": "github_api",
        "event_reality": "actual_platform_event",
        "summary": "ci: clarify environment deployment triggers",
        "occurred_at": "2026-11-03T19:38:15Z",
    }]

    parsed = parse_report(json.dumps(report))

    assert parsed["engineering_analytics"]["commits"]["records"][0]["summary"] == (
        "ci: clarify environment deployment triggers"
    )


def test_report_schema_accepts_missing_sprint_dates_and_unlinked_github_metrics():
    report_path = PROJECT_ROOT / "engineering_intelligence_dashboard" / "banking-platform-dashboard.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    provenance = {
        "source_type": "synthetic_fixture",
        "event_reality": "synthetic_fixture",
        "source_name": "jira_epic_feature_user_story_traceability.csv",
        "record_count": 1,
        "notes": "Sprint membership is fixture data; sprint boundaries are not present.",
    }
    report["sprint_analytics"]["sprints"] = [
        {
            "sprint_id": "S01",
            "name": "S01",
            "start_date": None,
            "end_date": None,
            "goal": None,
            "status": "unknown",
            "planned_story_count": 3,
            "completed_story_count": 3,
            "carryover_story_count": None,
            "story_points_planned": 18,
            "story_points_completed": 18,
            "completion_rate": {
                "value": 100,
                "unit": "percent",
                "display_value": "100%",
                "status": "calculated",
                "definition": "Completed stories divided by planned stories.",
                "numerator": 3,
                "denominator": 3,
                "provenance": provenance,
            },
            "lead_time": {
                "value": None,
                "unit": "days",
                "display_value": "N/A",
                "status": "not_available",
                "definition": "Sprint dates are not available.",
                "numerator": None,
                "denominator": None,
                "provenance": provenance,
            },
            "commit_count": None,
            "pr_count": None,
            "ci_run_count": None,
            "deployment_count": None,
            "feature_keys": ["F1"],
            "provenance": provenance,
        }
    ]
    report["features"][0]["sprint_breakdown"] = [
        {
            "sprint_id": "S01",
            "story_count": 3,
            "completed_story_count": 3,
            "commit_count": None,
            "pr_count": None,
        }
    ]

    assert parse_report(json.dumps(report))["sprint_analytics"]["sprints"][0]["start_date"] is None
