import json
import sys
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from engineering_intelligence_dashboard.server import (  # noqa: E402
    build_analysis_prompt,
    canonical_repository_url,
    matching_traceability_evidence,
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


def test_matching_traceability_csv_provides_work_items_and_sprints():
    evidence = matching_traceability_evidence(
        "https://github.com/Manojkumar038/banking-platform"
    )

    assert evidence is not None
    rows = evidence["rows"]
    assert len(rows) == 22
    assert sum(row["Issue_Type"] == "Epic" for row in rows) == 1
    assert sum(row["Issue_Type"] == "Feature" for row in rows) == 3
    assert sum(row["Issue_Type"] == "Story" for row in rows) == 18
    assert all(row["Sprint_ID"] for row in rows)
    assert all("synthetic" in row["Data_Source"].lower() for row in rows)
    assert "Actual_GitHub_Commit_Object_Count_Repo" not in rows[0]


def test_traceability_csv_matching_uses_github_case_insensitivity():
    evidence = matching_traceability_evidence(
        "https://github.com/manojkumar038/BANKING-PLATFORM"
    )

    assert evidence is not None
    assert len(evidence["rows"]) == 22


def test_traceability_csv_is_not_used_for_another_repository():
    assert matching_traceability_evidence("https://github.com/example/other-repo") is None


def test_agent_prompt_separates_csv_work_items_from_live_github_metrics():
    evidence = matching_traceability_evidence(
        "https://github.com/Manojkumar038/banking-platform"
    )
    prompt = build_analysis_prompt(
        "https://github.com/Manojkumar038/banking-platform",
        evidence,
    )

    assert "Use its rows for the Jira-style epic, feature, story" in prompt
    assert "GitHub tools are authoritative for those metrics" in prompt
    assert '"Sprint_ID": "S01-S12"' in prompt
    assert "Build sprint analytics from distinct Sprint_ID values on Story rows" in prompt
    assert "use null dates and unknown sprint status" in prompt
    assert "synthetic linked Git metrics must not be reported as live GitHub activity" in prompt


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
