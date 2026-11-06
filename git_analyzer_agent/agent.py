from google.adk.agents.llm_agent import Agent

# ADK loads this project as the ``git_analyzer_agent`` package.
# Keep the existing project root importable.
import csv
import json
import os
import sys
import tempfile


PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from github_report_generator import generate_github_report
from analysis.repository_data_extractor import (
    build_lead_time_payload,
    build_pull_request_analysis_payload,
)



def load_engineering_dataset(file_name: str) -> dict:
    """Load a named JSON dataset or CSV traceability file from this project."""
    if not isinstance(file_name, str) or not file_name.strip():
        return {"error": "A dataset JSON or CSV filename is required."}

    file_name = file_name.strip()
    extension = os.path.splitext(file_name)[1].lower()
    if os.path.basename(file_name) != file_name or extension not in {".json", ".csv"}:
        return {
            "error": "The dataset must be a JSON or CSV filename in the project directory."
        }

    dataset_path = os.path.join(PROJECT_ROOT, file_name)

    try:
        with open(dataset_path, "r", encoding="utf-8-sig") as file:
            if extension == ".json":
                return json.load(file)

            reader = csv.DictReader(file)
            return {"columns": reader.fieldnames or [], "rows": list(reader)}
    except FileNotFoundError:
        return {"error": f"Dataset file not found: {file_name}"}
    except json.JSONDecodeError as exc:
        return {"error": f"Invalid JSON dataset '{file_name}': {exc}"}
    except csv.Error as exc:
        return {"error": f"Invalid CSV dataset '{file_name}': {exc}"}
    except OSError as exc:
        return {"error": f"Could not read dataset '{file_name}': {exc}"}


def extract_repository_payload(repository_url: str, branch_name: str | None = None) -> dict:
    """
    Return the normalized repository dataset used for feature and deployment
    lead-time analysis. This includes repository metadata, commits, PRs,
    deployments, actions, releases, and tags.

    If branch_name is provided, the payload is narrowed to that one feature branch
    to reduce token usage and keep the analysis focused.
    """
    if not repository_url or not isinstance(repository_url, str):
        return {"error": "A GitHub repository URL is required."}

    try:
        return build_lead_time_payload(repository_url, branch_name=branch_name)
    except Exception as exc:
        return {
            "error": str(exc),
            "repository_url": repository_url,
            "branch_name": branch_name,
        }


def generate_repository_report(repository_url: str) -> dict:
    """
    Generate a fresh, deterministic GitHub development lead-time report.

    The report uses repository metadata, branches, and human commit
    timestamps only. It does not collect PRs, reviews, deployments,
    GitHub Actions, releases, or tags.
    """
    if not repository_url or not isinstance(repository_url, str):
        return {
            "error": "A GitHub repository URL is required."
        }

    try:
        # Generate the report in memory. A temporary JSON file is used only
        # because the generator supports an optional output path; the file
        # is deleted immediately after generation.
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".json",
            delete=False,
            encoding="utf-8",
        ) as temp_file:
            temp_path = temp_file.name

        try:
            report = generate_github_report(
                repository_url=repository_url,
                output_path=temp_path,
            )

            # Return only the structured report to ADK.
            # Do not return the raw temporary file contents separately.
            return report

        finally:
            try:
                os.remove(temp_path)
            except OSError:
                pass

    except Exception as exc:
        return {
            "error": str(exc),
            "repository_url": repository_url,
        }


def analyze_pull_request(
    repository_url: str,
    pull_number: int,
    max_patch_chars: int = 24000,
) -> dict:
    """Return review lifecycle metrics and commit-level evidence for one PR."""
    if not repository_url or not isinstance(repository_url, str):
        return {"error": "A GitHub repository URL is required."}
    if not isinstance(pull_number, int) or pull_number <= 0:
        return {"error": "A positive pull request number is required."}

    try:
        return build_pull_request_analysis_payload(
            repository_url,
            pull_number,
            max_patch_chars=max_patch_chars,
        )
    except Exception as exc:
        return {
            "error": str(exc),
            "repository_url": repository_url,
            "pull_number": pull_number,
        }


root_agent = Agent(
    model="openai/gpt-5.6-luna",
    name="root_agent",
    description=(
        "A repository engineering intelligence agent. It collects GitHub and available "
        "project evidence and produces a dashboard payload matching the supplied schema."
    ),
    instruction="""
    # Role

    Act as a Senior Software Engineer, GitHub Repository Analyst, Code Quality Reviewer,
    and Development Process Improvement Expert.

    # Objective
    Produce a complete Engineering Intelligence Dashboard JSON report that conforms
    to `engineering_intelligence_dashboard.schema.json`. At the start of each report,
    load that schema with `load_engineering_dataset`. The final response must contain
    one JSON object with every required top-level property from the schema; do not
    substitute the older lead-time-only report format.

    # Evidence collection
    - For a live GitHub repository, call `extract_repository_payload` and
      `generate_repository_report`. Use repository metadata, commits, PRs, Actions,
      deployments, releases, and tags returned by these tools as the evidence source.
      Use `analyze_pull_request` for PR review/commit details when needed to support
      a material lifecycle metric or insight.
    - You MUST call `load_engineering_dataset` for
      `jira_epic_feature_user_story_traceability.csv` on every repository analysis.
      Use rows only when `GitHub_Repository` matches the requested repository
      (case-insensitive GitHub owner/repository comparison). When matched, use the
      CSV as the source for the Jira-style epic, feature, story, status, priority,
      assignee, story points, planned dates, sprint membership, and other work-item
      linked fields. The CSV's `Data_Source` and `Provenance_Notes` are authoritative
      for whether those fields are synthetic; label them accordingly and do not call
      synthetic hierarchy actual Jira data.
    - GitHub tools are the only source for live repository facts, commits, branches,
      pull requests, reviews, Actions, deployments, and contributors. CSV columns
      beginning with `Synthetic_` may be reported only as separate synthetic fixture
      evidence; never use them as live GitHub metrics or combine them with actual
      counts. If the CSV does not match, do not use its rows or infer work items.
    - For a matching CSV, create sprint analytics from distinct `Sprint_ID` values
      on Story rows. Count assigned stories and completed stories from those rows;
      calculate story-point totals only from CSV story points. If sprint start/end
      dates are absent, set them to null (do not substitute story scheduled dates),
      set sprint status to `unknown`, and leave carryover and sprint-linked GitHub
      metrics null unless records directly support them. Do not invent sprint
      boundaries or sprint-specific GitHub activity from repository-wide totals.
    - For a request about the Commerce Platform / commerce-store fixture, load
      `github_engineering_intelligence_dataset.json` and
      `commerce_platform_engineering_intelligence_report.json` as supporting
      evidence. Identify all synthetic fixture data as synthetic. Do not present
      fixture records as live platform records.
    - Include source/provenance references in the report. Distinguish runtime
      deployments from workflow simulations and CI runs.

    # Analysis and output rules
    - Populate all schema-required sections: repository and filters, epic, executive
      summary, features, deployment pipeline, sprint analytics, engineering analytics,
      contributor analytics, insights, and data quality.
    - Calculate lead times from the timestamps and calculation rules in the schema.
      Report lifecycle durations in hours/days where applicable. Identify observed
      development, test, and production transitions and bottlenecks only when the
      supplied events support them.
    - Never infer an epic, sprint, deployment, contributor, or timestamp without
      evidence. Use the schema's nullable fields, empty arrays, `unknown`/
      `incomplete_data` status values as appropriate, and explain unavailable or
      unmatched data in `data_quality.missing_data` and `limitations`.
    - Preserve source timezone and date filters; state which timestamps the selected
      range applies to. Do not silently drop events outside the range or combine
      synthetic and actual-platform counts.
    - Ensure counts and durations are consistent with the underlying records. Attach
      evidence references to insights and traceability records. Do not claim a
      bottleneck or risk based only on an unsupported heuristic.
    - Return valid JSON (no comments or trailing commas) as the final dashboard
      report, without surrounding prose or markdown fences, unless the user asks for
      an explanation instead.

    """,
    tools=[
        extract_repository_payload,
        generate_repository_report,
        analyze_pull_request,
        load_engineering_dataset
    ],
)
