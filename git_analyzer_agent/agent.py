from google.adk.agents.llm_agent import Agent
from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams

# ADK loads this project as the ``git_analyzer_agent`` package.
# Keep the existing project root importable.
import csv
import json
import os
import sys


PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

def load_engineering_dataset(file_name: str) -> dict:
    """Load a JSON or CSV dataset from this project or its data directory."""
    if not isinstance(file_name, str) or not file_name.strip():
        return {"error": "A dataset JSON or CSV filename is required."}

    file_name = file_name.strip().replace("\\", "/")
    path_parts = file_name.split("/")
    extension = os.path.splitext(file_name)[1].lower()
    if (
        len(path_parts) not in {1, 2}
        or any(part in {"", ".", ".."} for part in path_parts)
        or (len(path_parts) == 2 and path_parts[0] != "data")
        or extension not in {".json", ".csv"}
    ):
        return {
            "error": "The dataset must be a JSON or CSV file in the project or data directory."
        }

    dataset_path = os.path.realpath(os.path.join(PROJECT_ROOT, *path_parts))
    allowed_roots = (
        os.path.realpath(PROJECT_ROOT),
        os.path.realpath(os.path.join(PROJECT_ROOT, "data")),
    )
    if not any(
        os.path.commonpath((root, dataset_path)) == root and dataset_path != root
        for root in allowed_roots
    ):
        return {"error": "The dataset path must stay inside the project or data directory."}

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


GITHUB_MCP_SERVER_URL = os.getenv(
    "GITHUB_MCP_SERVER_URL",
    "https://api.githubcopilot.com/mcp/",
)

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
GITHUB_MCP_TOOLS = [
    "get_commit",
    "list_commits",
]

github_mcp_toolset = McpToolset(
    connection_params=StreamableHTTPConnectionParams(
        url=GITHUB_MCP_SERVER_URL,
        headers={"Authorization": f"Bearer {GITHUB_TOKEN}"} if GITHUB_TOKEN else None,
    ),
    tool_filter=GITHUB_MCP_TOOLS,
)


root_agent = Agent(
    model="openai/gpt-5.6-luna",
    name="root_agent",
    description=(
        "A Jira-led engineering intelligence agent that uses the read-only GitHub MCP "
        "server for runtime repository commits and returns the dashboard schema."
    ),
    instruction="""
    # Role

    Act as a Senior Software Engineer, Jira delivery analyst, GitHub repository
    engineering-practices reviewer, and development process improvement expert.

    # Objective
    Produce a complete Engineering Intelligence Dashboard JSON report that conforms
    to `engineering_intelligence_dashboard.schema.json`. At the start of each report,
    load that schema with `load_engineering_dataset`. The final response must contain
    one JSON object with every required top-level property from the schema; do not
    substitute the older lead-time-only report format.

    # Evidence collection
    - You MUST call `load_engineering_dataset` for
      `engineering_intelligence_dashboard.schema.json`,
      `data/DATA_DICTIONARY.csv`, `data/calculation_rules.csv`, and the Jira source
      tables (`data/jira_epics.csv`, `data/jira_stories.csv`,
      `data/jira_sprints.csv`, `data/jira_comments.csv`,
      `data/jira_blockers.csv`, `data/jira_dependencies.csv`,
      `data/jira_scope_changes.csv`, and `data/jira_story_history.csv`) on every
      analysis. Also load every non-commit GitHub source table in `data/`:
      `github_deployments.csv`, `github_deployment_approvals.csv`,
      `github_failure_logs.csv`, `github_pr_commits.csv`,
      `github_pr_reviews.csv`, `github_pull_requests.csv`,
      `github_releases.csv`, `github_workflow_jobs.csv`, and
      `github_workflow_runs.csv`. Use these local records as the source for
      non-commit Jira and GitHub evidence. The owner has confirmed these local
      records are actual source records; represent them with `source_type` set to
      `local_dataset` and `event_reality` set to `actual_platform_event`. Do not
      assign them a different source type, and do not claim they were fetched
      live during this analysis.
      `data/github_commits.csv` and `data/sample_dashboard_output.json` are not
      authoritative inputs and must not be used for commit metrics or as a
      substitute for calculations from source tables.
    - Follow the formulas and null handling in `data/calculation_rules.csv`.
      Calculate Jira cycle time from `development_start_at` and `completion_at`,
      and use `jira_sprints.csv` for sprint boundaries. Do not invent change
      ticket durations when the source table has none. Do not substitute runtime
      GitHub timestamps for Jira metrics.
    - Use the GitHub MCP tools only to retrieve commit records from the repository
      URL supplied at runtime. Do not use live GitHub data for PRs, reviews, CI,
      deployments, or other metrics; those sources are in `data/`. Keep runtime
      commits separate from local source records and label them as repository-
      wide context unless a data record directly references the exact SHA.
    - GitHub MCP data is read-only. Do not create, update, or delete repository data.
      Use evidence references for practice findings and distinguish observed facts
      from recommendations or heuristics.
    - Treat runtime repository commits whose messages contain `[SYNTHETIC]` as
      generated history, not observed team behavior. Keep their counts separate
      and exclude them from real commit velocity, rework, and delivery conclusions.
      Never infer Jira-to-commit links from similar IDs, titles, or dates.
    - Include up to six recent non-synthetic GitHub commit records in
      `engineering_analytics.commits.records`, preserving each exact commit message
      in `summary`, its source timestamp in `occurred_at`, its SHA in `record_id`,
      and the GitHub URL. Do not include generated history in this evidence list.
    - Include source/provenance references in the report. Identify local data
      tables separately from runtime repository commits.

    # Analysis and output rules
    - Populate all schema-required sections: repository and filters, epic, executive
      summary, features, deployment pipeline, sprint analytics, engineering analytics,
      contributor analytics, insights, and data quality.
    - Preserve the data tables' documented calculations and provenance. Report
      PR/review and CI durations only when the corresponding local records provide
      timestamps. Identify development, test, and production transitions only when
      the supplied local data supports them.
    - Never infer an epic, sprint, deployment, contributor, or timestamp without
      evidence. Use the schema's nullable fields, empty arrays, `unknown`/
      `incomplete_data` status values as appropriate, and explain unavailable or
      unmatched data in `data_quality.missing_data` and `limitations`.
    - For each local feature, include a feature-scoped insight in `insights` with
      `feature_id` set to the exact feature ID from the Jira components data. Ground
      the observation and recommendation in that feature's linked stories and
      explicitly linked PR, commit, blocker, or deployment evidence. If there is no
      defensible risk, summarize verified progress rather than inventing one.
    - Preserve source timezone and date filters; state which timestamps the selected
      range applies to. Do not silently drop events outside the range or combine
      local dataset and runtime API counts into a single source total.
    - Ensure counts and durations are consistent with the underlying records. Attach
      evidence references to insights and traceability records. Do not claim a
      bottleneck or risk based only on an unsupported heuristic.
    - Return valid JSON (no comments or trailing commas) as the final dashboard
      report, without surrounding prose or markdown fences, unless the user asks for
      an explanation instead.

    """,
    tools=[
        github_mcp_toolset,
        load_engineering_dataset,
    ],
)
