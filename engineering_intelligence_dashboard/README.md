# Engineering Intelligence Dashboard

A local web app for running the GitHub engineering intelligence agent and
viewing its schema-conforming report.

## Use

Install dependencies from the repository root if needed:

```powershell
python -m pip install -r requirements.txt
```

Start the local agent-backed web app:

```powershell
python engineering_intelligence_dashboard/server.py
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765), enter a GitHub repository
URL, and click **Analyze repository**. Progress updates are driven by actual
agent/tool events. The final report is validated against
[`../git_analyzer_agent/engineering_intelligence_dashboard.schema.json`](../git_analyzer_agent/engineering_intelligence_dashboard.schema.json)
before it is shown. The overview fits one desktop viewport; select a card to
open its details. Smaller screens can scroll for readability.

The report's `generated_at` timestamp is set by the local server after the
agent returns and the schema validation succeeds.

The server loads credentials from `git_analyzer_agent/.env`. Configure the
provider key required by the ADK agent and `GITHUB_TOKEN` if access to private
repositories or higher GitHub API limits is needed. Credentials stay on the
local backend. The repository URL and evidence included in the agent prompt are
sent to the configured AI provider. The server binds to localhost only.

The agent uses `jira_epic_feature_user_story_traceability.csv` only for rows
matching the requested repository. Matching rows supply the Jira-style epic,
feature, story, status, estimate, planned-date, and sprint information. The
banking-platform CSV explicitly labels this hierarchy and its linked fixture
metrics as synthetic; the dashboard must preserve that provenance rather than
present it as verified Jira data. Live commits, pull requests, Actions,
deployments, and contributors come from the GitHub tools, not CSV rollups.
Sprint membership and story completion are summarized from the CSV's Story
rows. That CSV does not contain sprint boundaries, so sprint start/end dates and
sprint-specific GitHub activity remain unavailable instead of being inferred.
For repositories without matching CSV rows, Jira and sprint linkage is reported
as unavailable.

To open an existing report instead, click **Open saved report** and choose a
schema-conforming JSON file.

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
