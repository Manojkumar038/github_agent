# Engineering Intelligence Dashboard

A local web app for running the GitHub engineering intelligence agent and
viewing its schema-conforming report.

## Use

Install dependencies from the repository root if needed. The MCP extra installs
the GitHub MCP client support used by the ADK agent:

```powershell
python -m pip install -r requirements.txt
```

Start the local agent-backed web app:

```powershell
python engineering_intelligence_dashboard/server.py
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765). The repository field is
pre-filled with `Manojkumar038/banking-platform`; click **Analyze repository**
to run the agent against that repository and the local data tables. The dashboard
uses the compact dark engineering-intelligence layout shown in the UI preview. Progress
updates are driven by actual agent/tool events. The final report is validated against
[`../git_analyzer_agent/engineering_intelligence_dashboard.schema.json`](../git_analyzer_agent/engineering_intelligence_dashboard.schema.json)
before it is shown. Sprint filtering uses the local Jira sprint boundaries and
story completion. Metrics without supporting source evidence remain unavailable
instead of being invented. The owner-provided Jira and GitHub tables are treated
as actual source records and are identified as local datasets; they are not
presented as live API queries. The feature portfolio lists story counts, exact
runtime commit matches, feature status, and development lead time. Selecting a
feature opens its linked stories, contributors, PR reviews, blockers, deployment
timeline, and feature-scoped AI analysis. Feature lead time is measured from the
first exact-SHA-linked runtime commit to the last merge of a feature-linked PR,
and is shown only when the feature stories and PRs are complete. The dashboard calculates
forecast, risk, PR review lag, and deployment delays from the local tables.
Commit velocity uses the full runtime repository history; rework and churn are
explicitly labeled estimates based on commit-subject keywords and GitHub commit
change statistics. Metrics that combine local records and runtime commits retain
source/provenance labels. Smaller screens can scroll for readability.

The report's `generated_at` timestamp is set by the local server after the
agent returns and the schema validation succeeds.

The server loads credentials from `git_analyzer_agent/.env`. Configure the
provider key required by the ADK agent and `GITHUB_TOKEN` for the official
GitHub-hosted MCP server at `https://api.githubcopilot.com/mcp/`. The agent uses the MCP server's read-only
commit tools. Deterministic commit counts and per-commit change statistics are
also retrieved by the local backend through the GitHub REST API. Set
`GITHUB_MCP_SERVER_URL` to override the endpoint. The token stays on the local
backend. The repository URL and evidence included in the agent prompt are sent
to the configured AI provider. The server binds to localhost only.

The files in `git_analyzer_agent/data/` supply Jira stories, epics, sprints,
comments, blockers, dependencies, scope changes, story history, and local
GitHub PR/review, deployment, release, and workflow evidence. The agent follows
`DATA_DICTIONARY.csv` and `calculation_rules.csv`; local records are labeled as
local datasets, distinct from runtime GitHub API evidence. The
`github_commits.csv` and
`sample_dashboard_output.json` files are not authoritative commit inputs. Commit
records are retrieved read-only from the repository URL supplied at runtime.
The Jira story table has no repository or commit fields. Feature-level commits
are attributed only when the local PR/story/commit tables provide exact story
IDs and commit SHAs; matching names or dates are not used to infer links.
Unmatched runtime commits remain repository-wide context.

To open an existing report instead, click **Open saved report** and choose a
schema-conforming JSON report. Reports downloaded from the dashboard also
include deterministic Jira analytics and the delivery metrics with their
provenance.

## Creating a real GitHub commit

`commit_and_push.py` commits only the files you explicitly list and pushes the
current branch to a GitHub remote after confirmation. It uses Git's current
system clock; it does not create or backdate historical timestamps.

Run it from the repository root, for example:

```powershell
python engineering_intelligence_dashboard/commit_and_push.py `
  --message "Update engineering dashboard" `
  engineering_intelligence_dashboard/app.js `
  engineering_intelligence_dashboard/styles.css
```

Git author identity and GitHub authentication must already be configured. This
creates a genuine commit for the selected file changes; it does not manufacture
Jira, pull-request, or deployment events.

The `banking-platform-dashboard-demo.json` report is an illustrative scenario:
its generated lifecycle, sprint, PR, and runtime-promotion records are not
historical facts. Live repository evidence is kept separately identified.
