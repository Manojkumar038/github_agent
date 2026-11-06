#!/usr/bin/env python3
"""Local web app that runs the engineering intelligence ADK agent."""

from __future__ import annotations

import asyncio
import json
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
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
TRACEABILITY_CSV = "jira_epic_feature_user_story_traceability.csv"
TRACEABILITY_FIELDS = (
    "Issue_Type",
    "Issue_ID",
    "Parent_Issue_ID",
    "Epic_ID",
    "Feature_ID",
    "User_Story_ID",
    "Summary",
    "User_Story_Text",
    "Status",
    "Priority",
    "Assignee",
    "Story_Points",
    "Sprint_ID",
    "Scheduled_Start_Date",
    "Epic_Start_Date",
    "Epic_End_Date",
    "Synthetic_Commit_Count",
    "First_Synthetic_Commit_At",
    "Last_Synthetic_Commit_At",
    "Synthetic_PR_Count",
    "Synthetic_PR_Merged_Count",
    "Synthetic_PR_Closed_No_Merge_Count",
    "First_Synthetic_PR_Created_At",
    "Last_Synthetic_PR_Merged_At",
    "Synthetic_PR_Review_Comments_Total",
    "Synthetic_PR_Review_Outcomes",
    "Synthetic_CI_Run_Count",
    "Synthetic_CI_Success_Count",
    "Synthetic_CI_Failure_Count",
    "Synthetic_CI_Cancelled_Count",
    "Synthetic_CI_Workflow_Names",
    "Data_Source",
    "Provenance_Notes",
)

load_dotenv(AGENT_ROOT / ".env", override=False)
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))

from git_analyzer_agent.agent import load_engineering_dataset, root_agent  # noqa: E402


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


def matching_traceability_evidence(repository_url: str) -> dict[str, Any] | None:
    dataset = load_engineering_dataset(TRACEABILITY_CSV)
    if "error" in dataset:
        raise RuntimeError(f"Could not load {TRACEABILITY_CSV}: {dataset['error']}")

    rows = dataset.get("rows")
    if not isinstance(rows, list):
        raise RuntimeError(f"{TRACEABILITY_CSV} did not contain CSV rows.")

    matching_rows = []
    for row in rows:
        source_repository = row.get("GitHub_Repository", "")
        try:
            matches_repository = (
                canonical_repository_url(source_repository).casefold()
                == repository_url.casefold()
            )
        except ValueError:
            matches_repository = False
        if matches_repository:
            matching_rows.append({field: row.get(field, "") for field in TRACEABILITY_FIELDS})

    if not matching_rows:
        return None

    return {
        "source_file": TRACEABILITY_CSV,
        "repository": repository_url,
        "classification": (
            "Use these rows for the Jira-style hierarchy, work-item fields, and sprint "
            "membership. The CSV's Data_Source and Provenance_Notes identify fixture "
            "data; synthetic linked Git metrics must not be reported as live GitHub activity."
        ),
        "rows": matching_rows,
    }


def build_analysis_prompt(
    repository_url: str,
    traceability_evidence: dict[str, Any] | None,
) -> str:
    if traceability_evidence is None:
        traceability_context = (
            "No repository-matching traceability CSV rows were found. Do not use rows "
            "from another repository; report the Jira/sprint linkage as unavailable."
        )
    else:
        traceability_context = json.dumps(traceability_evidence, ensure_ascii=False)

    return (
        "Analyze this GitHub repository now and return the complete engineering "
        "intelligence dashboard JSON report required by the supplied schema. "
        f"Repository: {repository_url}. You MUST use the agent tools to collect and "
        "analyze the evidence. Use live GitHub evidence from the GitHub tools for all "
        "repository facts, commits, branches, pull requests, reviews, Actions, "
        "deployments, and contributors. The following traceability evidence is from "
        "the local CSV and is supplied only after matching its GitHub_Repository to "
        "the requested repository. Use its rows for the Jira-style epic, feature, "
        "story, status, priority, assignee, story points, planned dates, sprint "
        "membership, and other work-item-linked fields. Respect each row's "
        "Data_Source and Provenance_Notes: label synthetic hierarchy and linked "
        "fixture values as synthetic, never as verified Jira records or live GitHub "
        "activity. Do not use CSV Git-related counts to populate live GitHub metrics; "
        "GitHub tools are authoritative for those metrics. Keep actual and synthetic "
        "counts separate. Build sprint analytics from distinct Sprint_ID values on "
        "Story rows and their CSV status/story-point fields. The CSV has no sprint "
        "start/end dates: use null dates and unknown sprint status, never substitute "
        "story scheduled dates for sprint boundaries. Carryover and sprint-linked "
        "GitHub metrics are null unless directly supported by sprint-specific records. "
        "Do not infer S11/S12 from the Epic aggregate when no Story row is assigned "
        "to them. If the matching CSV is absent, do not infer work items or sprints. "
        "Do not invent timestamps, reviews, commits, or runtime deployments. "
        "Return only the schema-conforming JSON object.\n\n"
        f"Matching traceability evidence:\n{traceability_context}"
    )


def event_status(event: Any) -> dict[str, str] | None:
    calls = event.get_function_calls()
    if calls:
        names = {call.name for call in calls if call.name}
        if "load_engineering_dataset" in names:
            return {"step": "sources", "message": "Checking the dashboard schema and matching project data"}
        if "extract_repository_payload" in names or "generate_repository_report" in names:
            return {"step": "github", "message": "Collecting repository branches, commits, pull requests, CI, and deployments"}
        if "analyze_pull_request" in names:
            return {"step": "pull_requests", "message": "Inspecting pull-request review and lifecycle evidence"}
        return {"step": "tools", "message": "The agent is collecting supporting evidence"}
    if event.is_final_response():
        return {"step": "complete", "message": "Analysis complete; validating the agent report"}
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
                traceability_evidence = matching_traceability_evidence(repository_url)
                prompt = build_analysis_prompt(repository_url, traceability_evidence)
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
                yield sse("result", {"report": report})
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
