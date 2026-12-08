(() => {
  "use strict";

  const requiredSections = [
    "schema_version",
    "generated_at",
    "repository",
    "filters",
    "epic",
    "executive_summary",
    "features",
    "deployment_pipeline",
    "sprint_analytics",
    "engineering_analytics",
    "contributor_analytics",
    "insights",
    "data_quality",
  ];
  const objectSections = [
    "repository",
    "filters",
    "epic",
    "executive_summary",
    "deployment_pipeline",
    "sprint_analytics",
    "engineering_analytics",
    "contributor_analytics",
    "data_quality",
  ];
  const arraySections = ["features", "insights"];
  const reportFile = document.getElementById("report-file");
  const loadError = document.getElementById("load-error");
  const dashboard = document.getElementById("dashboard");
  const analyzer = document.getElementById("analyzer");
  const progressPanel = document.getElementById("progress-panel");
  const summary = document.getElementById("summary");
  const dashboardSections = document.getElementById("dashboard-sections");
  const analysisForm = document.getElementById("analysis-form");
  const analyzeButton = document.getElementById("analyze-button");
  const progressTitle = document.getElementById("progress-title");
  const progressMessage = document.getElementById("progress-message");
  const analysisSteps = document.getElementById("analysis-steps");
  const cancelAnalysisButton = document.getElementById("cancel-analysis");
  const newAnalysisButton = document.getElementById("new-analysis");
  const downloadReportButton = document.getElementById("download-report");
  const featureDialog = document.getElementById("feature-dialog");
  const featureDialogTitle = document.getElementById("feature-dialog-title");
  const featureDialogSubtitle = document.getElementById("feature-dialog-subtitle");
  const featureDialogContent = document.getElementById("feature-dialog-content");
  const closeFeatureDialogButton = document.getElementById("close-feature-dialog");
  let currentReport = null;
  let currentJiraAnalytics = null;
  let currentDeliveryMetrics = null;
  let selectedFeatureKey = null;
  let selectedDelaySprint = "Sprint 1-6";
  let activeAnalysis = null;
  const stepOrder = ["agent", "sources", "github", "pull_requests", "repair", "metrics", "complete"];

  function displayName(value) {
    return String(value)
      .replaceAll("_", " ")
      .replace(/\b\w/g, (letter) => letter.toUpperCase())
      .replace(/\bPr\b/g, "PR")
      .replace(/\bCi\b/g, "CI")
      .replace(/\bApi\b/g, "API")
      .replace(/\bGithub\b/g, "GitHub");
  }

  function formatValue(value) {
    if (value === null || value === undefined || value === "") return "—";
    if (typeof value === "boolean") return value ? "Yes" : "No";
    if (typeof value === "object") {
      if (typeof value.display_value === "string" && typeof value.unit === "string") {
        return value.display_value;
      }
      return JSON.stringify(value);
    }
    return String(value);
  }

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  function validateReport(report) {
    if (!report || typeof report !== "object" || Array.isArray(report)) {
      return "The report must be a JSON object.";
    }
    const missing = requiredSections.filter((key) => !(key in report));
    if (missing.length) {
      return `Missing required dashboard fields: ${missing.join(", ")}.`;
    }
    for (const key of objectSections) {
      if (!report[key] || typeof report[key] !== "object" || Array.isArray(report[key])) {
        return `The report's ${key} field must be an object.`;
      }
    }
    for (const key of arraySections) {
      if (!Array.isArray(report[key])) return `The report's ${key} field must be an array.`;
    }
    if (typeof report.generated_at !== "string") {
      return "The report's generated_at field must be a string.";
    }
    return "";
  }

  function validateJiraAnalytics(analytics) {
    if (analytics === null || analytics === undefined) return "";
    if (
      !analytics ||
      typeof analytics !== "object" ||
      !analytics.epic ||
      typeof analytics.epic !== "object" ||
      !Array.isArray(analytics.features) ||
      !Array.isArray(analytics.sprints)
    ) {
      return "The Jira analytics must include an epic, feature list, and sprint list.";
    }
    if (
      analytics.features.some(
        (feature) =>
          !feature ||
          typeof feature !== "object" ||
          typeof feature.feature_id !== "string" ||
          !Array.isArray(feature.work_items) ||
          !Array.isArray(feature.sprints),
      )
    ) {
      return "Each Jira feature must include its ID, work items, and sprint list.";
    }
    return "";
  }

  function validateDeliveryMetrics(metrics) {
    if (metrics === null || metrics === undefined) return "";
    if (!metrics || typeof metrics !== "object" || Array.isArray(metrics)) {
      return "The delivery metrics must be an object.";
    }
    const requiredMetrics = [
      "planned_vs_forecast",
      "delay_risk_score",
      "commit_velocity_change",
      "avg_pr_review_lag",
      "rework_pct",
      "code_churn_pct",
    ];
    for (const key of requiredMetrics) {
      const metric = metrics[key];
      if (!metric || typeof metric !== "object" || typeof metric.display_value !== "string") {
        return `The delivery metrics are missing a valid ${key} value.`;
      }
    }
    return "";
  }

  function appendValue(parent, value) {
    if (Array.isArray(value)) {
      if (!value.length) {
        parent.append(node("span", "", "No records"));
      } else if (value.every((item) => item && typeof item === "object" && !Array.isArray(item))) {
        parent.append(renderTable(value));
      } else {
        const list = node("ul", "data-list");
        value.forEach((item) => list.append(node("li", "", formatValue(item))));
        parent.append(list);
      }
      return;
    }

    if (value && typeof value === "object") {
      const entries = Object.entries(value);
      if (!entries.length) {
        parent.append(node("span", "", "No data"));
        return;
      }
      const definitionList = node("dl", "data-pairs");
      entries.forEach(([key, item]) => {
        const pair = node("div", "data-pair");
        pair.append(node("dt", "", displayName(key)));
        const valueElement = node("dd", "");
        if (item && typeof item === "object" && !(typeof item.display_value === "string" && typeof item.unit === "string")) {
          appendValue(valueElement, item);
        } else {
          valueElement.textContent = formatValue(item);
        }
        pair.append(valueElement);
        definitionList.append(pair);
      });
      parent.append(definitionList);
      return;
    }

    parent.append(node("span", "", formatValue(value)));
  }

  function renderTable(rows) {
    const columns = [...new Set(rows.flatMap((row) => Object.keys(row)))];
    if (!columns.length) return node("p", "empty-state", "No records");

    const wrapper = node("div", "table-wrap");
    const table = document.createElement("table");
    const head = document.createElement("thead");
    const headingRow = document.createElement("tr");
    columns.forEach((column) => headingRow.append(node("th", "", displayName(column))));
    head.append(headingRow);
    table.append(head);

    const body = document.createElement("tbody");
    rows.forEach((row) => {
      const tableRow = document.createElement("tr");
      columns.forEach((column) => tableRow.append(node("td", "", formatValue(row[column]))));
      body.append(tableRow);
    });
    table.append(body);
    wrapper.append(table);
    return wrapper;
  }

  function renderSection(title, data) {
    const section = node("section", "dashboard-section");
    section.append(node("h2", "", title));
    const content = node("div", "section-content");
    if (Array.isArray(data) && data.every((item) => item && typeof item === "object" && !Array.isArray(item))) {
      content.append(renderTable(data));
    } else if (data && typeof data === "object" && !Array.isArray(data)) {
      Object.entries(data).forEach(([key, value]) => {
        const group = node("div", "data-group");
        group.append(node("h3", "", displayName(key)));
        appendValue(group, value);
        content.append(group);
      });
      if (!Object.keys(data).length) content.append(node("p", "empty-state", "No data available."));
    } else {
      appendValue(content, data);
    }
    section.append(content);
    return section;
  }

  function scalarMetrics(value, prefix = "") {
    if (!value || typeof value !== "object") {
      return value === null || value === undefined ? [] : [[prefix, value]];
    }
    if (Array.isArray(value)) return [];
    return Object.entries(value).flatMap(([key, item]) => {
      const label = prefix ? `${prefix} / ${key}` : key;
      if (
        item &&
        typeof item === "object" &&
        typeof item.display_value === "string" &&
        typeof item.unit === "string"
      ) {
        return [[label, item.display_value]];
      }
      if (item && typeof item === "object") return scalarMetrics(item, label);
      return item === null || item === undefined ? [] : [[label, item]];
    });
  }

  function featureKey(feature) {
    return String(feature.feature_id || feature.key || feature.id || "");
  }

  function featureStories(feature) {
    return feature.work_items || feature.stories || [];
  }

  function featureLeadTime(feature) {
    if (feature.feature_id) {
      return feature.feature_lead_time_calendar_days == null
        ? "Unavailable"
        : `${feature.feature_lead_time_calendar_days} days`;
    }
    return feature.lead_time?.display_value || feature.hover_summary?.lead_time_label || "Unavailable";
  }

  function formatTimestamp(value) {
    return value ? String(value).replace("T", " ").replace(/Z$/, " UTC") : "Not available";
  }

  function featureSection(title, content) {
    const section = node("section", "feature-dialog-section");
    section.append(node("h3", "", title), content);
    return section;
  }

  function featureMetric(label, value) {
    const metric = node("div", "feature-dialog-metric");
    metric.append(node("span", "", label), node("strong", "", value));
    return metric;
  }

  function featureInsights(report, feature) {
    const storyIds = new Set(featureStories(feature).map((story) => String(story.story_id || story.id || story.key || "")));
    return (report.insights || []).filter((insight) =>
      insight.feature_id === featureKey(feature)
      || (insight.evidence_refs || []).some((reference) =>
        reference.record_type === "jira_issue" && storyIds.has(String(reference.record_id)),
      ),
    );
  }

  function renderFeatureAiAnalysis(report, feature) {
    const insights = featureInsights(report, feature);
    const content = node("div", "feature-ai-analysis");
    if (!insights.length) {
      content.append(node(
        "p",
        "feature-dialog-empty",
        "No feature-specific AI analysis was returned for this report.",
      ));
      return content;
    }

    insights.forEach((insight) => {
      const card = node("article", "feature-ai-card");
      const heading = node("div", "feature-ai-heading");
      heading.append(
        node("strong", "", insight.title || "Feature analysis"),
        node("span", `feature-ai-severity ${String(insight.severity || "info").toLowerCase()}`, displayName(insight.severity || "info")),
      );
      card.append(heading);
      if (insight.observation) card.append(node("p", "", insight.observation));
      if (insight.impact) card.append(node("p", "", `Impact: ${insight.impact}`));
      if (insight.recommendation) card.append(node("p", "feature-ai-recommendation", `Recommendation: ${insight.recommendation}`));
      const evidenceIds = (insight.evidence_refs || []).map((reference) => reference.record_id).filter(Boolean);
      if (evidenceIds.length) card.append(node("small", "feature-ai-evidence", `Evidence: ${[...new Set(evidenceIds)].join(", ")}`));
      content.append(card);
    });
    return content;
  }

  function openFeatureDialog(feature, report) {
    const featureId = featureKey(feature);
    const workItems = featureStories(feature);
    const timeline = feature.timeline || {};
    const storyCount = feature.story_count ?? workItems.length;
    const completedStoryCount = feature.completed_story_count
      ?? workItems.filter((story) => ["done", "closed", "resolved", "complete", "completed"].includes(String(story.story_status || story.status || "").toLowerCase())).length;
    const status = feature.status
      || (storyCount && completedStoryCount === storyCount ? "done" : "in_progress");
    const leadTime = feature.feature_lead_time_calendar_days == null
      ? "Unavailable"
      : `${feature.feature_lead_time_calendar_days} calendar days`;
    const averageReview = feature.average_pr_review_lag_hours == null
      ? "Unavailable"
      : `${feature.average_pr_review_lag_hours} hours`;
    const formatPercent = (value) => value == null ? "Unavailable" : `${value}%`;

    featureDialogTitle.textContent = `${featureId} · ${feature.feature_title || feature.name || featureId}`;
    featureDialogSubtitle.textContent = `Parent epic: ${feature.parent_epic_id || report.epic?.key || "Unavailable"} · ${feature.parent_epic_title || report.epic?.name || ""} · ${displayName(status)}`;
    featureDialogContent.replaceChildren();

    const metrics = node("div", "feature-dialog-metrics");
    [
      ["Lead time", leadTime],
      ["Stories", `${completedStoryCount}/${storyCount} done`],
      ["Runtime commits", `${feature.commit_count ?? "—"} matched`],
      ["Pull requests", feature.pull_request_count ?? (feature.pull_requests || []).length],
      ["Average PR review", averageReview],
      ["Rework estimate", formatPercent(feature.rework_pct)],
      ["Churn estimate", formatPercent(feature.code_churn_pct)],
    ].forEach(([label, value]) => metrics.append(featureMetric(label, String(value))));
    featureDialogContent.append(metrics);

    const details = node("dl", "feature-dialog-details");
    [
      ["Feature ID", featureId],
      ["Feature name", feature.feature_title || feature.name || featureId],
      ["Parent epic", `${feature.parent_epic_id || report.epic?.key || "Unavailable"} · ${feature.parent_epic_title || report.epic?.name || ""}`],
      ["Development start", formatTimestamp(feature.development_start_at)],
      ["Development end", formatTimestamp(feature.development_end_at)],
      ["Current status", displayName(status)],
    ].forEach(([label, value]) => {
      const pair = node("div", "");
      pair.append(node("dt", "", label), node("dd", "", value));
      details.append(pair);
    });
    featureDialogContent.append(featureSection("Feature details", details));

    const timelineItems = [
      ["Feature created", timeline.feature_created_at, feature.timeline_notes?.feature_created_at || "No feature-level creation event is available."],
      ["Development started", timeline.development_started_at],
      ["First commit", timeline.first_commit_at, feature.timeline_notes?.commit_count],
      ["Code merged", timeline.code_merged_at],
      ["Deployed to DEV", timeline.deployed_to_dev_at],
      ["Deployed to TEST", timeline.deployed_to_test_at],
      ["Deployed to PROD", timeline.deployed_to_prod_at],
      ["Development ended", timeline.development_ended_at, status === "done" ? "" : "Feature development is still in progress."],
    ];
    const timelineList = node("ol", "feature-timeline");
    timelineItems.forEach(([label, value, note]) => {
      const item = node("li", value ? "feature-timeline-event complete" : "feature-timeline-event");
      item.append(
        node("span", "feature-timeline-marker", ""),
        node("strong", "", label),
        node("time", "", formatTimestamp(value)),
      );
      if (note) item.append(node("small", "", note));
      timelineList.append(item);
    });
    featureDialogContent.append(featureSection("Feature timeline", timelineList));

    const contributors = feature.contributors || [];
    const contributorList = node("ul", "feature-contributor-list");
    if (contributors.length) {
      contributors.forEach((contributor) => {
        const item = node("li", "");
        item.append(
          node("strong", "", contributor.name),
          node("span", "", (contributor.roles || []).join(" · ")),
        );
        contributorList.append(item);
      });
    } else {
      contributorList.append(node("li", "feature-dialog-empty", "No linked assignee or contributor records."));
    }
    featureDialogContent.append(featureSection("Developers who worked on this feature", contributorList));

    const storyRows = workItems.map((story) => ({
      "Story ID": story.story_id || story.id || story.key,
      Story: story.story_title || story.title,
      Status: story.story_status || story.status,
      Assignee: story.assignee,
      "Development start": story.development_start_at || story.story_start_date,
      "Completed at": story.completion_at || story.story_end_date,
    }));
    featureDialogContent.append(featureSection(
      "Associated stories",
      storyRows.length ? renderTable(storyRows) : node("p", "feature-dialog-empty", "No associated stories."),
    ));

    const pullRequestRows = (feature.pull_requests || []).map((pullRequest) => ({
      PR: `#${pullRequest.pr_number}`,
      Title: pullRequest.title,
      Status: pullRequest.status,
      Author: pullRequest.author,
      "Created at": pullRequest.created_at,
      "First review": pullRequest.first_review_at,
      "Review time (hours)": pullRequest.review_lag_hours,
      "Merged at": pullRequest.merged_at,
      Reviewers: (pullRequest.reviewers || []).join(", "),
      Commits: pullRequest.commit_count,
    }));
    featureDialogContent.append(featureSection(
      "Pull requests and reviews",
      pullRequestRows.length
        ? renderTable(pullRequestRows)
        : node("p", "feature-dialog-empty", "No pull requests are linked to this feature by story IDs."),
    ));

    const commitRows = (feature.commits || []).map((commit) => ({
      SHA: commit.sha,
      Message: commit.message,
      Author: commit.author,
      Date: commit.date,
      "Changed lines": commit.changed_lines,
    }));
    featureDialogContent.append(featureSection(
      "Linked runtime commits",
      commitRows.length
        ? renderTable(commitRows)
        : node("p", "feature-dialog-empty", "No exact runtime commit SHA matches were found for this feature."),
    ));

    const rework = node("div", "feature-dialog-note");
    rework.append(
      node("p", "", feature.rework_definition || "Rework is estimated from linked runtime commit subjects."),
      node("p", "", feature.code_churn_definition || "Churn is estimated from changed-line statistics for linked runtime commits."),
      node("p", "", `${feature.commit_count ?? 0} exact runtime commit matches from ${feature.linked_commit_count ?? 0} local PR-to-story commit links.`),
    );
    featureDialogContent.append(featureSection("Rework and code churn", rework));

    const blockers = (feature.blockers || []).map((blocker) => ({
      ID: blocker.blocker_id,
      Description: blocker.description,
      Status: blocker.status,
      Severity: blocker.severity,
      Opened: blocker.opened_at,
      Resolved: blocker.resolved_at,
    }));
    featureDialogContent.append(featureSection(
      "Blockers",
      blockers.length
        ? renderTable(blockers)
        : node("p", "feature-dialog-empty", "No blockers are linked to this feature."),
    ));
    featureDialogContent.append(featureSection("AI feature analysis", renderFeatureAiAnalysis(report, feature)));

    if (!featureDialog.open) featureDialog.showModal();
  }

  function renderFeaturePortfolio(features, report) {
    const panel = node("section", "intel-panel feature-portfolio-panel");
    const header = node("div", "feature-portfolio-header");
    header.append(
      node("h2", "panel-title", "Feature delivery"),
      node("p", "", "Select a feature to inspect its delivery timeline, linked work, and AI analysis."),
    );
    panel.append(header);
    if (!features.length) {
      panel.append(node("p", "chart-empty", "No features were found in the local Jira data."));
      return panel;
    }

    const grid = node("div", "feature-portfolio-grid");
    ["Feature", "Lead time", "Stories", "Commits", "Status"].forEach((label) => {
      grid.append(node("span", "feature-portfolio-column", label));
    });
    panel.append(grid);
    const rows = node("div", "feature-portfolio-rows");
    features.forEach((feature) => {
      const featureId = featureKey(feature);
      const row = node("button", "feature-portfolio-row");
      row.type = "button";
      row.setAttribute("aria-label", `View details for ${feature.feature_title || featureId}`);
      const status = feature.status
        || (feature.story_count && feature.completed_story_count === feature.story_count ? "done" : "in_progress");
      const storyProgress = `${feature.completed_story_count ?? 0}/${feature.story_count ?? featureStories(feature).length}`;
      const leadTime = node("span", "feature-portfolio-value", featureLeadTime(feature));
      leadTime.dataset.label = "Lead time";
      const stories = node("span", "feature-portfolio-value", storyProgress);
      stories.dataset.label = "Stories";
      const commits = node("span", "feature-portfolio-value", feature.commit_count ?? "—");
      commits.dataset.label = "Commits";
      row.append(
        node("span", "feature-portfolio-name", `${featureId} · ${feature.feature_title || feature.name || featureId}`),
        leadTime,
        stories,
        commits,
        node("span", `feature-portfolio-status ${String(status).toLowerCase()}`, displayName(status)),
      );
      row.addEventListener("click", () => openFeatureDialog(feature, report));
      rows.append(row);
    });
    panel.append(rows);
    return panel;
  }

  function renderFeatureList(features) {
    const list = node("div", "feature-list");
    if (!features.length) {
      list.append(node("p", "empty-state", "No features are available."));
      return list;
    }
    features.forEach((feature) => {
      const key = featureKey(feature);
      if (!key) return;
      const button = node("button", "feature-list-row");
      button.type = "button";
      button.append(
        node("span", "feature-list-name", `${key} · ${feature.feature_title || feature.name || key}`),
        node("span", "feature-list-lead-time", featureLeadTime(feature)),
      );
      button.addEventListener("click", () => {
        openFeatureDialog(feature, currentReport);
      });
      list.append(button);
    });
    return list;
  }

  function renderFeatureOverviewCard(features, completedCount, completionLabel) {
    const card = node("article", "overview-card feature-overview-card");
    const header = node("div", "feature-overview-header");
    header.append(
      node("span", "overview-card-title", "Features"),
      node("strong", "overview-card-value", `${completedCount}/${features.length} done`),
      node("span", "overview-card-description", completionLabel),
    );
    card.append(header, renderFeatureList(features));
    return card;
  }

  function renderFeatureSection(features) {
    const section = node("section", "dashboard-section");
    section.append(node("h2", "", "Features"));
    if (!features.length) {
      section.append(node("p", "empty-state", "No features match this filter."));
      return section;
    }

    const content = node("div", "feature-grid");
    features.forEach((feature) => {
      const card = node("article", "data-group feature-card");
      const heading = node("div", "feature-card-heading");
      const title = document.createElement("div");
      title.append(node("h3", "", feature.name || feature.key || "Feature"));
      title.append(node("span", "feature-key", feature.key || ""));
      heading.append(title);
      heading.append(
        node(
          "span",
          `status-badge ${String(feature.status || "unknown").toLowerCase()}`,
          feature.status || "Unknown",
        ),
      );
      card.append(heading);

      const hover = feature.hover_summary || {};
      const stats = node("dl", "feature-stats");
      const leadTimeLabel = "Lead time";
      [
        [leadTimeLabel, hover.lead_time_label],
        ["Story progress", hover.story_progress_label],
        ["Deployment", hover.deployment_status_label],
        ["Commits", hover.commit_count],
        ["PRs", hover.pr_count],
        ["CI failures", hover.ci_failure_count],
      ].forEach(([label, value]) => {
        const pair = node("div", "data-pair");
        pair.append(node("dt", "", label));
        pair.append(node("dd", "", formatValue(value)));
        stats.append(pair);
      });
      card.append(stats);

      const disclosure = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent = `Feature details · ${(feature.stories || []).length} stories`;
      disclosure.append(summary);
      const detail = node("div", "feature-details");
      const featureData = { ...feature };
      delete featureData.hover_summary;
      appendValue(detail, featureData);
      disclosure.append(detail);
      card.append(disclosure);
      content.append(card);
    });
    section.append(content);
    return section;
  }

  function renderJiraFeatureSection(features) {
    const section = node("section", "dashboard-section");
    section.append(node("h2", "", "Jira features"));
    if (!features.length) {
      section.append(node("p", "empty-state", "No Jira features match this filter."));
      return section;
    }

    const content = node("div", "feature-grid");
    features.forEach((feature) => {
      const card = node("article", "data-group feature-card");
      const heading = node("div", "feature-card-heading");
      const title = node("div", "");
      title.append(node("h3", "", feature.feature_title || feature.feature_id));
      title.append(node("span", "feature-key", feature.feature_id || ""));
      heading.append(title);
      heading.append(
        node(
          "span",
          `status-badge ${feature.story_completion_percent === 100 ? "done" : "in_progress"}`,
          `${feature.completed_story_count}/${feature.story_count} stories done`,
        ),
      );
      card.append(heading);

      const stats = node("dl", "feature-stats");
      [
        ["Feature lead time", feature.feature_lead_time_calendar_days, "days"],
        ["Work items", feature.issue_count, ""],
        [
          "Work items completed",
          `${feature.completed_work_item_count}/${feature.issue_count} (${feature.work_item_completion_percent ?? "—"}%)`,
          "",
        ],
        ["Average work-item cycle time", feature.work_item_cycle_time_days?.average, "days"],
        ["Median work-item cycle time", feature.work_item_cycle_time_days?.median, "days"],
        ["Change tickets", feature.change_tickets?.count, ""],
        ["Average change-ticket time", feature.change_tickets?.elapsed_hours?.average, "hours"],
      ].forEach(([label, value, unit]) => {
        const pair = node("div", "data-pair");
        pair.append(node("dt", "", label));
        pair.append(
          node(
            "dd",
            "",
            value === null || value === undefined ? "—" : `${value}${unit ? ` ${unit}` : ""}`,
          ),
        );
        stats.append(pair);
      });
      card.append(stats);

      const disclosure = document.createElement("details");
      const detailsSummary = document.createElement("summary");
      detailsSummary.textContent = `Jira details · ${feature.work_items.length} work items`;
      disclosure.append(detailsSummary);
      const detail = node("div", "feature-details");
      const featureDetails = { ...feature };
      delete featureDetails.change_tickets;
      appendValue(detail, featureDetails);
      const tickets = feature.change_tickets?.records || [];
      const ticketSection = node("section", "dashboard-section");
      ticketSection.append(node("h3", "", "Change ticket details"));
      if (tickets.length) {
        ticketSection.append(renderTable(tickets.map((ticket) => ({
          ticket: ticket.ticket_id,
          description: ticket.description,
          opened: ticket.opened_at,
          closed: ticket.closed_at,
          "time to close (days)": ticket.elapsed_days
            ?? (ticket.elapsed_hours == null ? null : Number((ticket.elapsed_hours / 24).toFixed(2))),
          "time to close (hours)": ticket.elapsed_hours,
          status: ticket.status,
          "handling team": ticket.dependency_team,
        }))));
      } else {
        ticketSection.append(node("p", "empty-state", "No change tickets for this feature."));
      }
      detail.append(ticketSection);
      disclosure.append(detail);
      card.append(disclosure);
      content.append(card);
    });
    section.append(content);
    return section;
  }

  function sourceTotal(metric, sourceType) {
    const source = (metric?.by_source || []).find((item) => item.source_type === sourceType);
    return source?.total ?? 0;
  }

  function renderInsightSection(insights) {
    const section = node("section", "dashboard-section");
    section.append(node("h2", "", "Insights"));
    if (!insights.length) {
      section.append(node("p", "empty-state", "No insights match this filter."));
      return section;
    }

    const content = node("div", "insight-grid");
    insights.forEach((insight) => {
      const card = node("article", `data-group insight-card severity-${String(insight.severity || "info").toLowerCase()}`);
      card.append(node("h3", "", insight.title || insight.id || "Insight"));
      const details = { ...insight };
      delete details.title;
      delete details.id;
      appendValue(card, details);
      content.append(card);
    });
    section.append(content);
    return section;
  }

  function renderDeploymentStages(cycles, repositoryStages, runtimeDeploymentNote) {
    const section = node("section", "dashboard-section");
    const isFeatureLinked = cycles.some((cycle) => (cycle.stages || []).length > 0);
    const stages = isFeatureLinked
      ? cycles.flatMap((cycle) =>
          (cycle.stages || []).map((stage) => ({ cycle_id: cycle.cycle_id, ...stage })),
        )
      : repositoryStages.map((stage) => ({ cycle_id: "Repository-wide", ...stage }));
    section.append(node(
      "p",
      "scope-note",
      isFeatureLinked
        ? "Only deployment stages from release cycles directly linked to this feature are shown."
        : "No feature-linked deployment stages were found; these are repository-wide environment records.",
    ));
    if (runtimeDeploymentNote) {
      section.append(node("p", "scope-note", runtimeDeploymentNote));
    }
    if (!stages.length) {
      section.append(node("p", "empty-state", "No deployment stage records are available."));
      return section;
    }

    section.append(renderTable(stages.map((stage) => ({
      "release cycle": stage.cycle_id,
      environment: stage.environment,
      status: stage.status,
      "started at": stage.started_at,
      "completed at": stage.completed_at,
      "runtime deployment": stage.runtime_deployed === true
        ? "Confirmed"
        : stage.runtime_deployed === false
          ? "Not confirmed"
          : "Unknown",
      "execution mode": stage.execution_mode,
      "workflow run": stage.workflow_run?.url || stage.workflow_run?.run_id,
      notes: stage.notes,
    }))));
    return section;
  }

  function renderOverviewCard(id, title, value, subtitle, content) {
    const card = node("details", "overview-card");
    card.dataset.cardId = id;
    const cardSummary = document.createElement("summary");
    cardSummary.className = "overview-card-summary";
    const heading = node("span", "overview-card-title", title);
    const mainValue = node("strong", "overview-card-value", formatValue(value));
    const description = node("span", "overview-card-description", subtitle);
    cardSummary.append(heading, mainValue, description, node("span", "expand-hint", "Open details"));
    card.append(cardSummary);

    const panel = node("div", "card-detail-panel");
    const panelHeader = node("div", "card-detail-header");
    const panelTitle = node("h2", "", title);
    const closeButton = node("button", "button button-secondary close-card", "Close");
    closeButton.type = "button";
    closeButton.addEventListener("click", () => {
      card.open = false;
    });
    panelHeader.append(panelTitle, closeButton);
    panel.append(panelHeader);
    const panelContent = node("div", "card-detail-content");
    panelContent.append(content);
    panel.append(panelContent);
    card.append(panel);

    card.addEventListener("toggle", () => {
      if (card.open) {
        dashboardSections.querySelectorAll(".overview-card[open]").forEach((openCard) => {
          if (openCard !== card) openCard.open = false;
        });
      }
      document.body.classList.toggle(
        "card-open",
        Boolean(dashboardSections.querySelector(".overview-card[open]")),
      );
    });
    return card;
  }

  function featureReferences(record, feature, storyKeys, sprintIds) {
    const directFeatureKeys = [
      record.feature_key,
      record.feature_id,
      ...(Array.isArray(record.feature_keys) ? record.feature_keys : []),
    ].filter(Boolean).map(String);
    if (directFeatureKeys.length) {
      return directFeatureKeys.includes(String(feature.feature_id || feature.key || feature.id));
    }

    const directStoryKeys = [
      record.story_key,
      record.story_id,
      record.issue_key,
      record.issue_id,
    ].filter(Boolean).map(String);
    if (directStoryKeys.some((key) => storyKeys.has(key))) return true;

    return Boolean(record.sprint_id && sprintIds.has(String(record.sprint_id)));
  }

  function renderSummary(report, feature = null) {
    summary.replaceChildren();
    const executive = report.executive_summary || {};
    const panel = node("div", "summary-panel compact-summary");
    const message = node("div", "summary-message");
    const jiraFeature = Boolean(feature?.feature_id);
    const featureProgress = jiraFeature
      ? `${feature.completed_story_count}/${feature.story_count} stories (${feature.story_completion_percent ?? "—"}%)`
      : feature?.hover_summary?.story_progress_label;
    const featureLeadTime = jiraFeature
      ? (feature.feature_lead_time_calendar_days === null
          ? null
          : `${feature.feature_lead_time_calendar_days} calendar days`)
      : feature?.lead_time?.display_value || feature?.hover_summary?.lead_time_label;
    message.append(
      node(
        "h1",
        "",
        feature
          ? `${report.repository.full_name || "Repository"} · ${feature.feature_title || feature.name || feature.key || feature.feature_id}`
          : report.repository.full_name || "Engineering overview",
      ),
    );
    message.append(
      node(
        "p",
        "summary-headline",
        feature
          ? `${featureProgress || "Feature delivery"} · Jira lead time ${featureLeadTime || "unavailable"} · GitHub signals are repository-wide unless directly linked.`
          : currentJiraAnalytics
            ? `${currentJiraAnalytics.epic.epic_title} · ${currentJiraAnalytics.completed_story_count}/${currentJiraAnalytics.story_count} stories complete · Jira-derived delivery metrics`
            : `${report.epic.name || report.epic.key || "Epic"} · ${displayName(report.epic.status)} · ${report.epic.story_count ?? "—"} stories`,
      ),
    );
    const sourceLabel = currentJiraAnalytics?.source_file
      ? ` · Jira source: ${currentJiraAnalytics.source_file}`
      : "";
    message.append(
      node("span", "summary-generated", `Generated ${formatValue(report.generated_at)}${sourceLabel}`),
    );
    panel.append(message);
    const statusValue = feature?.status
      || (jiraFeature ? (feature.story_completion_percent === 100 ? "done" : "in_progress") : null)
      || (currentJiraAnalytics
        ? (currentJiraAnalytics.story_completion_percent === 100 ? "done" : "in_progress")
        : null)
      || (!feature ? report.epic.status : null)
      || executive.overall_status
      || "unknown";
    const status = node(
      "span",
      `status-badge ${String(statusValue).toLowerCase()}`,
      statusValue,
    );
    if (feature) {
      const actions = node("div", "summary-actions");
      const backButton = node("button", "button button-secondary back-to-overview", "All features");
      backButton.type = "button";
      backButton.addEventListener("click", () => {
        selectedFeatureKey = null;
        renderOverview();
      });
      actions.append(status, backButton);
      panel.append(actions);
    } else {
      panel.append(status);
    }
    summary.append(panel);

    const metrics = feature
      ? jiraFeature
        ? [
            ["Work items", feature.issue_count],
            [
              "Work items completed",
              `${feature.completed_work_item_count}/${feature.issue_count} (${feature.work_item_completion_percent ?? "—"}%)`,
            ],
            ["Stories", `${feature.completed_story_count}/${feature.story_count} done`],
            ...(featureLeadTime ? [["Feature lead time", featureLeadTime]] : []),
            [
              "Average work-item cycle time",
              feature.work_item_cycle_time_days?.average == null
                ? null
                : `${feature.work_item_cycle_time_days.average} days`,
            ],
            [
              "Average change-ticket time",
              feature.change_tickets?.elapsed_hours?.average == null
                ? null
                : `${feature.change_tickets.elapsed_hours.average} hours`,
            ],
          ]
        : [
          ...scalarMetrics(feature.metrics),
          ...(featureLeadTime ? [["Feature lead time", featureLeadTime]] : []),
          ...(featureProgress ? [["Story progress", featureProgress]] : []),
        ]
      : currentJiraAnalytics
        ? [
            ["Features", currentJiraAnalytics.epic.feature_count],
            ["Work items", currentJiraAnalytics.work_item_count],
            [
              "Work items completed",
              `${currentJiraAnalytics.completed_work_item_count}/${currentJiraAnalytics.work_item_count} (${currentJiraAnalytics.work_item_completion_percent ?? "—"}%)`,
            ],
            ["Stories", `${currentJiraAnalytics.completed_story_count}/${currentJiraAnalytics.story_count} done`],
            ["Story completion", `${currentJiraAnalytics.story_completion_percent}%`],
            ...(currentJiraAnalytics.epic.lead_time_calendar_days === null
              ? []
              : [["Epic lead time", `${currentJiraAnalytics.epic.lead_time_calendar_days} calendar days`]]),
          ]
      : [
          ["Stories", report.epic.story_count],
          ...(report.epic.lead_time?.display_value
            ? [["Epic lead time", report.epic.lead_time.display_value]]
            : []),
        ];
    if (metrics.length) {
      const grid = node("div", "kpi-grid compact-kpis");
      metrics.forEach(([label, value]) => {
        const card = node("div", "kpi-card");
        card.append(node("span", "kpi-label", displayName(label)));
        card.append(node("span", "kpi-value", formatValue(value)));
        grid.append(card);
      });
      summary.append(grid);
    }
  }

  function renderReport(report, jiraAnalytics = null, deliveryMetrics = null) {
    if (featureDialog.open) featureDialog.close();
    currentReport = report;
    currentJiraAnalytics = jiraAnalytics;
    currentDeliveryMetrics = deliveryMetrics;
    selectedFeatureKey = null;
    loadError.hidden = true;
    analyzer.hidden = true;
    progressPanel.hidden = true;
    dashboard.hidden = false;
    document.body.classList.add("report-loaded");
    newAnalysisButton.hidden = false;
    downloadReportButton.hidden = false;
    renderOverview();
  }

  function sprintLabel(sprintId) {
    const number = String(sprintId || "").match(/\d+/)?.[0];
    return number ? `Sprint ${Number(number)}` : String(sprintId || "Unassigned");
  }

  function selectedSprintIds(sprints, selection) {
    if (selection === "All sprints") return new Set(sprints.map((sprint) => sprint.sprint_id));
    const range = selection.match(/^Sprint (\d+)-(\d+)$/);
    if (range) {
      const start = Number(range[1]);
      const end = Number(range[2]);
      return new Set(sprints.filter((sprint) => {
        const number = Number(String(sprint.sprint_id).match(/\d+/)?.[0]);
        return number >= start && number <= end;
      }).map((sprint) => sprint.sprint_id));
    }
    return new Set(sprints
      .filter((sprint) => sprintLabel(sprint.sprint_id) === selection)
      .map((sprint) => sprint.sprint_id));
  }

  function sourceMetric(report, section, sourceType) {
    const sources = report.engineering_analytics?.[section]?.by_source || [];
    return sources.find((source) => source.source_type === sourceType) || null;
  }

  function appendPanel(parent, title, className) {
    const panel = node("section", `intel-panel ${className || ""}`.trim());
    panel.append(node("h2", "panel-title", title));
    parent.append(panel);
    return panel;
  }

  function renderJiraSprintChart(parent, sprints, sprintIds) {
    const panel = appendPanel(parent, "Jira story completion by sprint", "burn-panel");
    const visible = sprints.filter((sprint) => sprintIds.has(sprint.sprint_id));
    if (!visible.length) {
      panel.append(node("p", "chart-empty", "No Jira sprint records match this filter."));
      return;
    }
    const namespace = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(namespace, "svg");
    svg.setAttribute("viewBox", "0 0 640 220");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "Completed Jira stories and completion percentage by sprint");
    const left = 43;
    const top = 14;
    const width = 570;
    const chartHeight = 150;
    const step = width / visible.length;
    const maxStories = Math.max(1, ...visible.map((sprint) => Number(sprint.story_count || 0)));
    [0, 1, 2, 3].forEach((line) => {
      const y = top + chartHeight * line / 3;
      const gridline = document.createElementNS(namespace, "line");
      gridline.setAttribute("x1", String(left));
      gridline.setAttribute("x2", String(left + width));
      gridline.setAttribute("y1", String(y));
      gridline.setAttribute("y2", String(y));
      gridline.setAttribute("class", "chart-gridline");
      svg.append(gridline);
    });
    const points = [];
    visible.forEach((sprint, index) => {
      const storyCount = Number(sprint.story_count || 0);
      const completed = Number(sprint.completed_story_count || 0);
      const barHeight = completed / maxStories * chartHeight * 0.72;
      const bar = document.createElementNS(namespace, "rect");
      bar.setAttribute("x", String(left + step * index + step * 0.23));
      bar.setAttribute("y", String(top + chartHeight - barHeight));
      bar.setAttribute("width", String(step * 0.54));
      bar.setAttribute("height", String(barHeight));
      bar.setAttribute("rx", "2");
      bar.setAttribute("class", "chart-bar");
      bar.setAttribute("aria-label", `${sprintLabel(sprint.sprint_id)}: ${completed} of ${storyCount} stories done`);
      svg.append(bar);
      points.push(`${left + step * index + step / 2},${top + chartHeight - Number(sprint.story_completion_percent || 0) / 100 * chartHeight}`);
      const label = document.createElementNS(namespace, "text");
      label.setAttribute("x", String(left + step * index + step / 2));
      label.setAttribute("y", "203");
      label.setAttribute("text-anchor", "middle");
      label.setAttribute("class", "chart-axis-label");
      label.textContent = sprintLabel(sprint.sprint_id).replace("Sprint ", "S");
      svg.append(label);
    });
    const completionLine = document.createElementNS(namespace, "polyline");
    completionLine.setAttribute("points", points.join(" "));
    completionLine.setAttribute("class", "chart-line chart-line-actual");
    svg.append(completionLine);
    panel.append(svg);
    const legend = node("div", "chart-legend");
    legend.append(
      node("span", "legend-item legend-commits", "Completed stories"),
      node("span", "legend-item legend-actual", "Story completion"),
    );
    panel.append(legend);
  }

  function renderAgentInsights(parent, insights) {
    const panel = appendPanel(parent, "Root cause analysis (AI-ranked)", "root-cause-panel");
    if (!insights.length) {
      panel.append(node("p", "chart-empty", "The agent did not return evidence-ranked root causes."));
      return;
    }
    insights.slice(0, 4).forEach((insight) => {
      const row = node("article", "root-cause-row");
      const heading = node("div", "root-cause-heading");
      heading.append(node("strong", "", insight.title || "Agent insight"));
      if (insight.severity) heading.append(node("span", `insight-severity ${String(insight.severity).toLowerCase()}`, displayName(insight.severity)));
      row.append(heading);
      if (insight.observation) row.append(node("p", "root-cause-detail", insight.observation));
      if (insight.impact) row.append(node("p", "root-cause-detail", insight.impact));
      if (insight.recommendation) row.append(node("p", "root-cause-recommendation", insight.recommendation));
      panel.append(row);
    });
  }

  function renderStoryHeatmap(parent, features, sprints, sprintIds) {
    const panel = appendPanel(parent, "Story completion by sprint and feature", "heatmap-panel");
    const visibleSprints = sprints.filter((sprint) => sprintIds.has(sprint.sprint_id));
    if (!visibleSprints.length || !features.length) {
      panel.append(node("p", "chart-empty", "Jira feature/sprint breakdown is not available."));
      return;
    }
    const grid = node("div", "heatmap-grid");
    grid.style.setProperty("--heatmap-columns", String(visibleSprints.length));
    grid.append(node("span", "heatmap-corner", ""));
    visibleSprints.forEach((sprint) => grid.append(node("span", "heatmap-week", sprintLabel(sprint.sprint_id).replace("Sprint ", "S"))));
    features.forEach((feature) => {
      const featureStories = (feature.work_items || []).filter(
        (item) => String(item.issue_type).toLowerCase() === "story",
      );
      grid.append(node("span", "heatmap-label", feature.feature_id));
      visibleSprints.forEach((sprint) => {
        const sprintStories = featureStories.filter((story) => story.sprint_id === sprint.sprint_id);
        const completed = sprintStories.filter((story) => story.completed).length;
        const percent = sprintStories.length ? completed / sprintStories.length * 100 : null;
        const cell = node("span", `heat-cell ${percent == null ? "heat-na" : `heat-${Math.round(Math.max(0, Math.min(100, percent)) / 20)}`}`);
        cell.title = `${feature.feature_id} · ${sprintLabel(sprint.sprint_id)}: ${percent == null ? "no stories" : `${percent}% stories complete`}`;
        cell.setAttribute("aria-label", cell.title);
        grid.append(cell);
      });
    });
    panel.append(grid);
  }

  function renderEvidenceFeed(parent, report, jiraAnalytics, sprintIds) {
    const panel = appendPanel(parent, "Evidence feed", "evidence-panel");
    const list = node("div", "evidence-list");
    const commitSource = sourceMetric(report, "commits", "github_api");
    const prSource = sourceMetric(report, "pull_requests", "github_api");
    const commits = report.engineering_analytics?.commits?.records || [];
    commits.slice(0, 4).forEach((record) => {
      const item = node("article", "evidence-item");
      const copy = node("div", "evidence-copy");
      const date = record.occurred_at ? ` · ${record.occurred_at}` : "";
      copy.append(
        node("strong", "", record.record_id || "GitHub commit"),
        node("p", "", `${record.summary || record.url || "Repository-level commit record"}${date}`),
      );
      item.append(
        node("span", "evidence-marker", "Commit"),
        copy,
      );
      list.append(item);
    });
    if (commitSource) {
      const item = node("article", "evidence-item");
      const copy = node("div", "evidence-copy");
      copy.append(
        node("strong", "", `${commitSource.total} commits observed`),
        node("p", "", "Repository-wide commit count; not attributed to Jira stories."),
      );
      item.append(
        node("span", "evidence-marker", "GitHub"),
        copy,
      );
      list.append(item);
    }
    if (prSource && prSource.total === 0) {
      const item = node("article", "evidence-item warning");
      const copy = node("div", "evidence-copy");
      copy.append(
        node("strong", "", "No pull-request records returned"),
        node("p", "", "PR review lag and per-story PR counts are unavailable in this report."),
      );
      item.append(
        node("span", "evidence-marker", "Pull requests"),
        copy,
      );
      list.append(item);
    }
    const jiraFeatures = jiraAnalytics?.features || [];
    const selectedStoryIds = new Set(jiraFeatures
      .flatMap((feature) => feature.work_items || [])
      .filter((story) => String(story.issue_type).toLowerCase() === "story")
      .filter((story) => !story.sprint_id || sprintIds.has(story.sprint_id))
      .map((story) => story.story_id));
    const tickets = jiraFeatures.flatMap((feature) => feature.change_tickets?.records || [])
      .filter((ticket) => selectedStoryIds.has(ticket.work_item_id));
    tickets.slice(0, 4).forEach((ticket) => {
      const item = node("article", "evidence-item warning");
      const copy = node("div", "evidence-copy");
      copy.append(
        node("strong", "", ticket.ticket_id),
        node("p", "", `${ticket.description || "Change ticket"} · ${formatValue(ticket.elapsed_hours)} hours`),
      );
      item.append(
        node("span", "evidence-marker", "Jira change"),
        copy,
      );
      list.append(item);
    });
    if (!list.childElementCount) {
      panel.append(node("p", "chart-empty", "No commit, pull-request, or change-ticket evidence was returned."));
      return;
    }
    panel.append(list);
  }

  function renderDelayStoryTable(parent, jiraAnalytics, report, sprintIds) {
    const panel = appendPanel(parent, "Story-level delay breakdown", "story-panel");
    const stories = (jiraAnalytics?.features || [])
      .flatMap((feature) => feature.work_items || [])
      .filter((item) => String(item.issue_type).toLowerCase() === "story")
      .filter((item) => !item.sprint_id || sprintIds.has(item.sprint_id));
    if (!stories.length) {
      panel.append(node("p", "chart-empty", "No story records match this sprint filter."));
      return;
    }
    const traceability = report.engineering_analytics?.story_traceability || [];
    const insights = report.insights || [];
    const table = document.createElement("table");
    table.className = "story-table";
    const columns = [
      ["Story", "story"], ["Status", "status"], ["Age alert", "age_alert"], ["Commits", "commits"],
      ["Churn", "churn"], ["PR Lag", "pr_lag"], ["Delay", "delay"],
      ["AI Reason", "reason"], ["Sprint", "sprint"], ["Cycle time", "cycle"],
    ];
    const head = document.createElement("thead");
    const headerRow = document.createElement("tr");
    columns.forEach(([label]) => headerRow.append(node("th", "", label)));
    head.append(headerRow);
    const body = document.createElement("tbody");
    const now = Date.now();
    stories.forEach((story) => {
      const directTrace = traceability.find((record) => record.story_key === story.story_id);
      const storyInsight = insights.find((insight) => JSON.stringify(insight).includes(story.story_id));
      const progressStartedAt = Date.parse(story.development_start_at || "");
      const openForMoreThanTenDays =
        String(story.story_status).trim().toLowerCase() === "in progress"
        && Number.isFinite(progressStartedAt)
        && now - progressStartedAt > 10 * 24 * 60 * 60 * 1000;
      const values = {
        story: `${story.story_id} · ${story.story_title}`,
        status: story.story_status,
        age_alert: "",
        commits: directTrace ? directTrace.commit_count : "—",
        churn: "—",
        pr_lag: directTrace?.pull_request_count ? "Unavailable" : "—",
        delay: "—",
        reason: storyInsight?.recommendation || storyInsight?.observation || "No linked evidence",
        sprint: sprintLabel(story.sprint_id),
        cycle: story.cycle_time_days == null ? "—" : `${story.cycle_time_days}d`,
      };
      const row = document.createElement("tr");
      columns.forEach(([, key], index) => {
        const cell = node("td", key === "story" ? "story-name" : key === "age_alert" ? "story-age-cell" : "");
        if (key === "age_alert" && openForMoreThanTenDays) {
          const button = node("button", "story-age-flag", "⚑");
          button.type = "button";
          button.setAttribute("aria-label", `${story.story_id} is open for more than 10 days`);
          button.setAttribute("aria-expanded", "false");
          const startedDate = new Intl.DateTimeFormat(undefined, {
            year: "numeric",
            month: "short",
            day: "numeric",
          }).format(new Date(progressStartedAt));
          const message = node(
            "span",
            "story-age-message",
            `In progress since ${startedDate}; open for more than 10 days.`,
          );
          message.hidden = true;
          message.setAttribute("role", "status");
          button.addEventListener("click", () => {
            const expanded = button.getAttribute("aria-expanded") === "true";
            button.setAttribute("aria-expanded", String(!expanded));
            message.hidden = expanded;
          });
          cell.append(button, message);
        } else {
          cell.textContent = formatValue(values[key]);
        }
        if (key === "status") {
          cell.className = `story-status status-${String(story.story_status).toLowerCase().replaceAll(" ", "-")}`;
        }
        row.append(cell);
      });
      body.append(row);
    });
    table.append(head, body);
    const wrapper = node("div", "table-wrap");
    wrapper.append(table);
    panel.append(wrapper);
  }

  function renderRecommendations(parent, report, jiraAnalytics, commitSource, prSource) {
    const panel = appendPanel(parent, "AI recommendations", "recommendations-panel");
    const recommendations = (report.insights || [])
      .map((insight) => insight.recommendation)
      .filter(Boolean);
    if (!recommendations.length) {
      if (prSource?.total === 0) recommendations.push("No pull-request records were returned; review turnaround cannot be measured from the available data.");
      recommendations.push("The Jira sample contains no repository, branch, commit, or PR links; keep GitHub signals repository-wide.");
      if (jiraAnalytics?.epic?.story_count) {
        recommendations.push(`The local Jira data reports ${jiraAnalytics.epic.completed_story_count}/${jiraAnalytics.epic.story_count} stories complete; validate these records against live Jira before using them operationally.`);
      }
      if (commitSource?.total > 0) recommendations.push(`${commitSource.total} repository commits were observed; treat them as repository-wide context without inferring Jira story links.`);
    }
    if (!recommendations.length) {
      panel.append(node("p", "chart-empty", "No recommendations were returned by the agent."));
      return;
    }
    const list = node("ol", "recommendation-list");
    recommendations.slice(0, 5).forEach((recommendation, index) => {
      const item = node("li", "recommendation-item");
      item.append(node("span", "recommendation-number", String(index + 1)), document.createTextNode(recommendation));
      list.append(item);
    });
    panel.append(list);
  }

  function renderIntelligenceDashboard(report, jiraAnalytics, deliveryMetrics) {
    dashboardSections.replaceChildren();
    const sprintData = jiraAnalytics?.sprints || [];
    const features = jiraAnalytics?.features || [];
    const sprintOptions = ["All sprints", "Sprint 1-6", ...sprintData.map((sprint) => sprintLabel(sprint.sprint_id))];
    if (!sprintOptions.includes(selectedDelaySprint)) selectedDelaySprint = "Sprint 1-6";
    const sprintIds = selectedSprintIds(sprintData, selectedDelaySprint);
    const epic = jiraAnalytics?.epic || {};
    const commitSource = sourceMetric(report, "commits", "github_api");
    const prSource = sourceMetric(report, "pull_requests", "github_api");
    const totalStories = epic.story_count ?? 0;
    const completedStories = epic.completed_story_count ?? 0;
    const forecastMetric = deliveryMetrics?.planned_vs_forecast;
    const riskMetric = deliveryMetrics?.delay_risk_score;
    const velocityMetric = deliveryMetrics?.commit_velocity_change;
    const reviewLagMetric = deliveryMetrics?.avg_pr_review_lag;
    const reworkMetric = deliveryMetrics?.rework_pct;
    const churnMetric = deliveryMetrics?.code_churn_pct;
    const metricTooltip = (metric) =>
      [metric?.status ? `Status: ${metric.status}` : "", metric?.definition, metric?.provenance?.notes]
        .filter(Boolean)
        .join("\n\n");
    const kpis = [
      ["PLANNED VS FORECAST", forecastMetric?.display_value || "Unavailable", forecastMetric?.detail || forecastMetric?.unavailable_reason || "Forecast inputs are unavailable", "neutral", metricTooltip(forecastMetric)],
      ["DELAY RISK SCORE", riskMetric?.display_value || "Unavailable", riskMetric?.detail || riskMetric?.unavailable_reason || "Risk inputs are unavailable", "neutral", metricTooltip(riskMetric)],
      ["COMMIT VELOCITY", velocityMetric?.display_value || "Unavailable", velocityMetric?.detail || velocityMetric?.unavailable_reason || "Runtime sprint commit counts are unavailable", "blue", metricTooltip(velocityMetric)],
      ["AVG PR REVIEW LAG", reviewLagMetric?.display_value || "Unavailable", reviewLagMetric?.detail || reviewLagMetric?.unavailable_reason || "No reviewed local PR records were found", "danger", metricTooltip(reviewLagMetric)],
      ["REWORK / CHURN", reworkMetric?.display_value || "Unavailable", `${churnMetric?.display_value || "Unavailable"} churn · estimated from commit subjects`, "neutral", `${metricTooltip(reworkMetric)}\n\n${metricTooltip(churnMetric)}`],
      ["STORIES DONE", `${completedStories} / ${totalStories}`, `${epic.story_completion_percent ?? 0}% · ${jiraAnalytics?.source_file || "Jira sample"}`, "blue"],
    ];
    const wrapper = node("div", "epic-intelligence-dashboard");
    const header = node("div", "intel-heading");
    const titleBlock = node("div", "intel-title-block");
    titleBlock.append(
      node("p", "intel-eyebrow", "DELIVERY HEALTH · ENGINEERING INTELLIGENCE"),
      node("h1", "", `${epic.epic_id || report.epic?.key || "Epic"} · ${epic.epic_title || report.epic?.name || "Delivery"}`),
      node("p", "intel-subtitle", `${displayName(epic.status || report.epic?.status || "unknown")} · ${epic.story_count ?? "—"} stories · Last sync ${formatValue(report.generated_at)}`),
    );
    const controls = node("div", "intel-controls");
    const epicSelect = document.createElement("select");
    epicSelect.className = "intel-select epic-select";
    epicSelect.setAttribute("aria-label", "Epic");
    epicSelect.append(node("option", "", `${epic.epic_id || report.epic?.key || "Epic"} · ${epic.epic_title || report.epic?.name || "Delivery"}`));
    epicSelect.disabled = true;
    const sprintSelect = document.createElement("select");
    sprintSelect.className = "intel-select sprint-select";
    sprintSelect.setAttribute("aria-label", "Sprint filter");
    [...new Set(sprintOptions)].forEach((label) => sprintSelect.append(node("option", "", label)));
    sprintSelect.value = selectedDelaySprint;
    const exportButton = node("button", "button intel-button", "Export");
    exportButton.type = "button";
    exportButton.addEventListener("click", () => downloadReportButton.click());
    const askButton = node("button", "button button-primary intel-button", "Ask AI");
    askButton.type = "button";
    askButton.addEventListener("click", () => {
      const repository = report.repository?.full_name || document.getElementById("repository-url").value;
      analyzeRepository(repository);
    });
    controls.append(epicSelect, sprintSelect, exportButton, askButton);
    header.append(titleBlock, controls);
    wrapper.append(header);

    const sourceNote = node(
      "p",
      "data-source-note",
      `${jiraAnalytics?.source_file || "Jira analytics"} · ${epic.story_count ?? "—"} stories / ${epic.issue_count ?? "—"} work items · Feature-level GitHub activity is linked only through exact story and commit IDs in local PR records.`,
    );
    wrapper.append(sourceNote);

    const kpiGrid = node("div", "intel-kpi-grid");
    kpis.forEach(([label, value, detail, tone, tooltip]) => {
      const card = node("article", `intel-kpi ${tone}`);
      if (tooltip) card.title = tooltip;
      card.append(
        node("span", "intel-kpi-label", label),
        node("strong", "intel-kpi-value", value),
        node("span", "intel-kpi-detail", detail),
      );
      kpiGrid.append(card);
    });
    wrapper.append(kpiGrid);

    const summaryPanel = node("section", "ai-summary-panel");
    const summaryCopy = node("div", "ai-summary-copy");
    summaryCopy.append(
      node("strong", "", "AI Summary"),
      node("p", "", report.executive_summary?.headline || "No executive summary was returned by the agent."),
    );
    summaryPanel.append(node("span", "ai-summary-icon", "✦"), summaryCopy);
    wrapper.append(summaryPanel);
    wrapper.append(renderFeaturePortfolio(features, report));

    const primaryRow = node("div", "intel-grid intel-grid-primary");
    renderJiraSprintChart(primaryRow, sprintData, sprintIds);
    renderAgentInsights(primaryRow, report.insights || []);
    wrapper.append(primaryRow);

    const signalRow = node("div", "intel-grid intel-grid-signals");
    renderStoryHeatmap(signalRow, features, sprintData, sprintIds);
    renderEvidenceFeed(signalRow, report, jiraAnalytics, sprintIds);
    wrapper.append(signalRow);

    const detailsRow = node("div", "intel-grid intel-grid-details");
    renderDelayStoryTable(detailsRow, jiraAnalytics, report, sprintIds);
    renderRecommendations(detailsRow, report, jiraAnalytics, commitSource, prSource);
    wrapper.append(detailsRow);

    dashboardSections.append(wrapper);
    sprintSelect.addEventListener("change", () => {
      selectedDelaySprint = sprintSelect.value;
      renderIntelligenceDashboard(report, jiraAnalytics, deliveryMetrics);
    });
  }

  function renderLegacyOverview() {
    if (!currentReport) return;
    dashboardSections.replaceChildren();
    const report = currentReport;
    const availableFeatures = currentJiraAnalytics?.features || report.features;
    const selectedFeature = selectedFeatureKey
      ? availableFeatures.find((feature) => featureKey(feature) === selectedFeatureKey) || null
      : null;
    dashboard.classList.toggle("feature-selected", Boolean(selectedFeature));
    const isJiraFeature = Boolean(currentJiraAnalytics);
    const storyKeys = new Set(
      [
        ...(selectedFeature?.stories || []).flatMap((story) => [story.key, story.id].filter(Boolean)),
        ...(selectedFeature?.work_items || []).flatMap((item) => [item.story_id].filter(Boolean)),
      ].map(String),
    );
    const sprintIds = new Set(
      [
        ...(selectedFeature?.sprints || []),
        ...(selectedFeature?.sprint_breakdown || []),
      ].map((sprint) => String(sprint.sprint_id)),
    );
    const linkedFeatureInsights = selectedFeature
      ? report.insights.filter((insight) => {
          const serialized = JSON.stringify(insight);
          return serialized.includes(featureKey(selectedFeature))
            || [...storyKeys].some((key) => serialized.includes(key));
        })
      : [];
    const repositoryPracticeInsights = selectedFeature
      ? report.insights.filter((insight) => {
          if (linkedFeatureInsights.includes(insight)) return false;
          return (insight.evidence_refs || []).some((reference) => {
            if (!reference || typeof reference !== "object") return false;
            const source = String(reference.source_type || "").toLowerCase();
            const recordType = String(reference.record_type || "").toLowerCase();
            return source.startsWith("github") || recordType.startsWith("github");
          });
        })
      : [];
    const liveCommits = sourceTotal(report.engineering_analytics.commits, "github_api");
    const livePullRequests = sourceTotal(report.engineering_analytics.pull_requests, "github_api");
    const localPullRequests = sourceTotal(report.engineering_analytics.pull_requests, "local_dataset");
    const allSprints = currentJiraAnalytics?.sprints || report.sprint_analytics.sprints || [];
    const selectedSprints = selectedFeature
      ? (selectedFeature.sprints || selectedFeature.sprint_breakdown || [])
      : [];
    const sprintSummary = (sprints) => sprints.length
      ? `${(
          sprints.reduce(
            (total, sprint) => total + Number(
              sprint.story_completion_percent
              ?? sprint.completion_rate?.value
              ?? (sprint.story_count ? sprint.completed_story_count / sprint.story_count * 100 : 0),
            ),
            0,
          ) / sprints.length
        ).toFixed(1)}% avg`
      : "No sprint data";
    const cards = [];
    if (!selectedFeature) {
      cards.push(renderOverviewCard(
        "epic",
        "Epic",
        currentJiraAnalytics?.epic.epic_title || report.epic.name || report.epic.key,
        currentJiraAnalytics
          ? `${currentJiraAnalytics.epic.story_count} stories · ${currentJiraAnalytics.epic.feature_count} features · ${currentJiraAnalytics.epic.lead_time_calendar_days} calendar days`
          : `${displayName(report.epic.status)} · ${report.epic.story_count} stories · ${report.epic.lead_time.display_value}`,
        renderSection("Epic", currentJiraAnalytics?.epic || report.epic),
      ));

      const completedFeatures = isJiraFeature
        ? availableFeatures.filter(
            (feature) => feature.story_count > 0 && feature.story_count === feature.completed_story_count,
          ).length
        : availableFeatures.filter((feature) => feature.status === "done").length;
      const featureCompletion = isJiraFeature
        ? `${currentJiraAnalytics.story_completion_percent ?? "—"}% story completion`
        : `${report.executive_summary.kpis?.story_completion?.display_value || "—"} story completion`;
      cards.push(renderFeatureOverviewCard(availableFeatures, completedFeatures, featureCompletion));

      cards.push(
        renderOverviewCard(
          "pipeline",
          "Delivery pipeline",
          `${(report.deployment_pipeline.stages || []).length} observed stages`,
          `${(report.deployment_pipeline.cycles || []).length} promotion cycles`,
          renderSection("Deployment pipeline", report.deployment_pipeline),
        ),
        renderOverviewCard(
          "sprints",
          "Sprints",
          `${allSprints.length} sprints`,
          sprintSummary(allSprints),
          renderSection("Sprint analytics", currentJiraAnalytics ? allSprints : report.sprint_analytics),
        ),
        renderOverviewCard(
          "engineering",
          "Engineering",
          `${liveCommits} live commits`,
          `${livePullRequests} GitHub API PRs · ${localPullRequests} local PRs`,
          renderSection("Engineering analytics", report.engineering_analytics),
        ),
        renderOverviewCard(
          "contributors",
          "Contributors",
          `${report.contributor_analytics.contributors.length} contributors`,
          "Workload and collaboration",
          renderSection("Contributor analytics", report.contributor_analytics),
        ),
        renderOverviewCard(
          "insights",
          "Insights",
          `${report.insights.length} insights`,
          `${report.insights.filter((insight) => ["critical", "high"].includes(String(insight.severity).toLowerCase())).length} critical/high`,
          renderInsightSection(report.insights),
        ),
      );
    } else {
      cards.push(renderOverviewCard(
        "features",
        "Selected feature",
        isJiraFeature
          ? (selectedFeature.story_completion_percent === 100 ? "Done" : "In progress")
          : selectedFeature.status,
        isJiraFeature
          ? `${selectedFeature.completed_story_count}/${selectedFeature.story_count} stories · ${selectedFeature.feature_lead_time_calendar_days ?? "—"} calendar days`
          : `${selectedFeature.hover_summary?.story_progress_label || "Story progress unavailable"} · ${selectedFeature.lead_time?.display_value || "Lead time unavailable"}`,
        isJiraFeature ? renderJiraFeatureSection([selectedFeature]) : renderFeatureSection([selectedFeature]),
      ));

      const cycles = (report.deployment_pipeline.cycles || []).filter((cycle) =>
        featureReferences(cycle, selectedFeature, storyKeys, sprintIds),
      );
      const deploymentStages = cycles.reduce(
        (total, cycle) => total + (cycle.stages || []).length,
        0,
      );
      const hasLinkedDeploymentStages = deploymentStages > 0;
      const linkedCycleCount = cycles.filter((cycle) => (cycle.stages || []).length > 0).length;
      cards.push(renderOverviewCard(
        "pipeline",
        "Deployment stages",
        hasLinkedDeploymentStages
          ? `${deploymentStages} stages`
          : `${(report.deployment_pipeline.stages || []).length} repository stages`,
        hasLinkedDeploymentStages
          ? `${linkedCycleCount} feature-linked release cycles`
          : "Repository-wide context · not linked to this feature",
        renderDeploymentStages(
          cycles,
          report.deployment_pipeline.stages || [],
          report.deployment_pipeline.runtime_deployment_note,
        ),
      ));

      const engineeringAnalytics = {
        ...report.engineering_analytics,
        story_traceability: (report.engineering_analytics.story_traceability || []).filter(
          (record) => featureReferences(record, selectedFeature, storyKeys, sprintIds),
        ),
        scope_note: "GitHub commit, PR, and CI metrics are repository-wide context; no feature attribution is inferred without direct links.",
      };
      cards.push(
        renderOverviewCard(
          "sprints",
          "Feature sprints",
          `${selectedSprints.length} sprints`,
          sprintSummary(selectedSprints),
          renderSection("Feature sprint breakdown", selectedSprints),
        ),
        renderOverviewCard(
          "engineering",
          "GitHub repository practices",
          `${liveCommits} live commits`,
          `${livePullRequests} live PRs · repository-wide context`,
          renderSection("Repository-wide engineering context", engineeringAnalytics),
        ),
      );
      if (repositoryPracticeInsights.length) {
        cards.push(renderOverviewCard(
          "repository-practice-insights",
          "Repository practice insights",
          `${repositoryPracticeInsights.length} insights`,
          "GitHub-evidence context · not attributed to this feature",
          renderInsightSection(repositoryPracticeInsights),
        ));
      }
    }

    renderSummary(report, selectedFeature);
    cards.forEach((card) => dashboardSections.append(card));
  }

  function renderOverview() {
    if (!currentReport) return;
    renderIntelligenceDashboard(currentReport, currentJiraAnalytics, currentDeliveryMetrics);
  }

  function setAnalysisStep(step, message) {
    const activeIndex = stepOrder.indexOf(step);
    if (activeIndex >= 0) {
    analysisSteps.querySelectorAll("[data-step]").forEach((item) => {
      const index = stepOrder.indexOf(item.dataset.step);
      item.classList.toggle("complete", index >= 0 && index < activeIndex);
      item.classList.toggle("active", item.dataset.step === step);
    });
    }
    if (message) progressMessage.textContent = message;
    const title = {
    agent: "Starting the analysis agent",
    sources: "Checking Jira sample data",
    github: "Collecting GitHub MCP repository evidence",
    pull_requests: "Reviewing pull-request activity",
    repair: "Checking report formatting",
    metrics: "Calculating delivery metrics",
    complete: "Building your engineering dashboard",
    }[step];
    if (title) progressTitle.textContent = title;
  }

  function handleAnalysisEvent(eventName, payload) {
    if (eventName === "status") {
    setAnalysisStep(payload.step, payload.message);
    return;
    }
    if (eventName === "result") {
    if (!payload.report) throw new Error("The agent did not return a dashboard report.");
    const validationError = validateReport(payload.report);
    if (validationError) throw new Error(validationError);
    const jiraError = validateJiraAnalytics(payload.jira_analytics || null);
    if (jiraError) throw new Error(jiraError);
    const metricsError = validateDeliveryMetrics(payload.delivery_metrics || null);
    if (metricsError) throw new Error(metricsError);
    renderReport(payload.report, payload.jira_analytics || null, payload.delivery_metrics || null);
    activeAnalysis = null;
    return;
    }
    if (eventName === "error") {
    throw new Error(payload.message || "The analysis agent could not complete the request.");
    }
  }

  async function readAnalysisStream(response) {
    if (!response.body) throw new Error("The server returned an empty analysis stream.");
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
    const frames = buffer.split(/\r?\n\r?\n/);
    buffer = frames.pop() || "";
    for (const frame of frames) {
      const lines = frame.split(/\r?\n/);
      const eventName = lines.find((line) => line.startsWith("event:"))?.slice(6).trim();
      const data = lines.filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trim()).join("\n");
      if (eventName && data) handleAnalysisEvent(eventName, JSON.parse(data));
    }
    if (done) break;
    }
    if (buffer.trim()) {
    const eventName = buffer.split(/\r?\n/).find((line) => line.startsWith("event:"))?.slice(6).trim();
    const data = buffer.split(/\r?\n/).find((line) => line.startsWith("data:"))?.slice(5).trim();
    if (eventName && data) handleAnalysisEvent(eventName, JSON.parse(data));
    }
    if (activeAnalysis) throw new Error("The analysis stream ended before a report was returned.");
  }

  async function analyzeRepository(repositoryUrl) {
    if (activeAnalysis) activeAnalysis.abort();
    activeAnalysis = new AbortController();
    const controller = activeAnalysis;
    analyzer.hidden = true;
    dashboard.hidden = true;
    progressPanel.hidden = false;
    document.body.classList.remove("report-loaded");
    loadError.hidden = true;
    analyzeButton.disabled = true;
    analyzeButton.querySelector("span").textContent = "Analyzing…";
    analysisSteps.querySelectorAll("li").forEach((step) => step.classList.remove("complete", "active"));
    setAnalysisStep("agent", "Connecting to the local analysis service…");

    try {
    const response = await fetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify({ repository_url: repositoryUrl }),
      signal: controller.signal,
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.detail || `The analysis server returned HTTP ${response.status}.`);
    }
    await readAnalysisStream(response);
    } catch (error) {
    if (error.name === "AbortError") {
      progressPanel.hidden = true;
      analyzer.hidden = false;
      loadError.textContent = "Analysis cancelled.";
      loadError.hidden = false;
    } else {
      progressPanel.hidden = true;
      analyzer.hidden = false;
      loadError.textContent = error instanceof Error ? error.message : "The analysis could not be completed.";
      loadError.hidden = false;
    }
    activeAnalysis = null;
    } finally {
    analyzeButton.disabled = false;
    analyzeButton.querySelector("span").textContent = "Analyze repository";
    }
  }

  function loadText(text) {
    try {
    const payload = JSON.parse(text);
      const report = payload && typeof payload === "object" && payload.report
        ? payload.report
        : payload;
      const validationError = validateReport(report);
      if (validationError) throw new Error(validationError);
      const jiraAnalytics = payload && typeof payload === "object" ? payload.jira_analytics || null : null;
      const jiraError = validateJiraAnalytics(jiraAnalytics);
      if (jiraError) throw new Error(jiraError);
      const deliveryMetrics = payload && typeof payload === "object" ? payload.delivery_metrics || null : null;
      const metricsError = validateDeliveryMetrics(deliveryMetrics);
      if (metricsError) throw new Error(metricsError);
      renderReport(report, jiraAnalytics, deliveryMetrics);
    } catch (error) {
      loadError.textContent = error instanceof Error ? error.message : "Could not read the dashboard report.";
      loadError.hidden = false;
    }
  }

  function loadFile(file) {
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".json")) {
      loadError.textContent = "Choose a .json dashboard report.";
      loadError.hidden = false;
      return;
    }
    const reader = new FileReader();
    reader.addEventListener("load", () => {
      loadText(String(reader.result || ""));
    });
    reader.addEventListener("error", () => {
      loadError.textContent = "The selected report could not be read.";
      loadError.hidden = false;
    });
    reader.readAsText(file);
  }

  analysisForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const repositoryUrl = document.getElementById("repository-url").value.trim();
    if (repositoryUrl) analyzeRepository(repositoryUrl);
  });
  cancelAnalysisButton.addEventListener("click", () => activeAnalysis?.abort());
  newAnalysisButton.addEventListener("click", () => {
    if (featureDialog.open) featureDialog.close();
    currentReport = null;
    currentJiraAnalytics = null;
    currentDeliveryMetrics = null;
    document.body.classList.remove("report-loaded", "card-open");
    dashboard.hidden = true;
    progressPanel.hidden = true;
    analyzer.hidden = false;
    newAnalysisButton.hidden = true;
    downloadReportButton.hidden = true;
    loadError.hidden = true;
    document.getElementById("repository-url").focus();
  });
  closeFeatureDialogButton.addEventListener("click", () => featureDialog.close());
  featureDialog.addEventListener("click", (event) => {
    if (event.target === featureDialog) featureDialog.close();
  });
  downloadReportButton.addEventListener("click", () => {
    if (!currentReport) return;
    const downloadPayload = { report: currentReport };
    if (currentJiraAnalytics) downloadPayload.jira_analytics = currentJiraAnalytics;
    if (currentDeliveryMetrics) downloadPayload.delivery_metrics = currentDeliveryMetrics;
    const blob = new Blob([`${JSON.stringify(downloadPayload, null, 2)}\n`], { type: "application/json" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = `${(currentReport.repository.full_name || "engineering-report").replaceAll("/", "-")}-report.json`;
    link.click();
    URL.revokeObjectURL(link.href);
  });
  reportFile.addEventListener("change", () => loadFile(reportFile.files[0]));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      dashboardSections.querySelectorAll(".overview-card[open]").forEach((card) => {
        card.open = false;
      });
    }
  });
})();
