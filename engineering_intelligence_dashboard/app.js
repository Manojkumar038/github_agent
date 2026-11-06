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
  const featureSearch = document.getElementById("feature-search");
  const severityFilter = document.getElementById("severity-filter");
  const analysisForm = document.getElementById("analysis-form");
  const analyzeButton = document.getElementById("analyze-button");
  const progressTitle = document.getElementById("progress-title");
  const progressMessage = document.getElementById("progress-message");
  const analysisSteps = document.getElementById("analysis-steps");
  const cancelAnalysisButton = document.getElementById("cancel-analysis");
  const newAnalysisButton = document.getElementById("new-analysis");
  const downloadReportButton = document.getElementById("download-report");
  let currentReport = null;
  let activeAnalysis = null;
  const stepOrder = ["agent", "sources", "github", "pull_requests", "repair", "complete"];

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
      const leadTimeLabel =
        feature.provenance?.event_reality === "synthetic_fixture"
          ? "Synthetic commit window"
          : "Lead time";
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

  function renderSummary(report) {
    summary.replaceChildren();
    const executive = report.executive_summary || {};
    const panel = node("div", "summary-panel compact-summary");
    const message = node("div", "summary-message");
    message.append(node("h1", "", report.repository.full_name || "Engineering overview"));
    message.append(node("p", "summary-headline", executive.headline || "Engineering delivery summary"));
    message.append(node("span", "summary-generated", `Generated ${formatValue(report.generated_at)}`));
    panel.append(message);
    const status = node(
      "span",
      `status-badge ${String(executive.overall_status || "unknown").toLowerCase()}`,
      executive.overall_status || "Unknown",
    );
    panel.append(status);
    summary.append(panel);

    const metrics = scalarMetrics(executive.kpis);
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

  function renderReport(report) {
    currentReport = report;
    loadError.hidden = true;
    analyzer.hidden = true;
    progressPanel.hidden = true;
    dashboard.hidden = false;
    document.body.classList.add("report-loaded");
    newAnalysisButton.hidden = false;
    downloadReportButton.hidden = false;
    renderSummary(report);
    renderOverview();
  }

  function renderOverview() {
    if (!currentReport) return;
    dashboardSections.replaceChildren();
    const query = featureSearch.value.trim().toLowerCase();
    const severity = severityFilter.value;
    const report = currentReport;
    const features = report.features.filter((feature) =>
      !query || JSON.stringify(feature).toLowerCase().includes(query),
    );
    const insights = report.insights.filter((insight) =>
      severity === "all" || String(insight.severity || "").toLowerCase() === severity,
    );
    const doneFeatures = report.features.filter((feature) => feature.status === "done").length;
    const storyCompletion = report.executive_summary.kpis?.story_completion?.display_value || "—";
    const liveCommits = sourceTotal(report.engineering_analytics.commits, "github_api");
    const livePullRequests = sourceTotal(report.engineering_analytics.pull_requests, "github_api");
    const fixturePullRequests = sourceTotal(report.engineering_analytics.pull_requests, "synthetic_fixture");
    const averageSprintCompletion = report.sprint_analytics.sprints.length
      ? `${(
          report.sprint_analytics.sprints.reduce(
            (total, sprint) => total + Number(sprint.completion_rate?.value || 0),
            0,
          ) / report.sprint_analytics.sprints.length
        ).toFixed(1)}% avg`
      : "No sprint data";
    const highInsights = insights.filter((insight) => ["critical", "high"].includes(insight.severity)).length;
    const dataQualityDetails = {
      repository: report.repository,
      filters: report.filters,
      data_quality: report.data_quality,
    };

    const cards = [
      renderOverviewCard(
        "epic",
        "Epic",
        report.epic.name || report.epic.key,
        `${displayName(report.epic.status)} · ${report.epic.story_count} stories · ${report.epic.lead_time.display_value}`,
        renderSection("Epic", report.epic),
      ),
      renderOverviewCard(
        "features",
        "Features",
        `${doneFeatures}/${report.features.length} done`,
        `${storyCompletion} story completion · ${features.length} matching`,
        renderFeatureSection(features),
      ),
      renderOverviewCard(
        "pipeline",
        "Delivery pipeline",
        `${report.deployment_pipeline.stages.length} observed stages`,
        `${report.deployment_pipeline.cycles.length} promotion cycles`,
        renderSection("Deployment pipeline", report.deployment_pipeline),
      ),
      renderOverviewCard(
        "sprints",
        "Sprints",
        `${report.sprint_analytics.sprints.length} sprints`,
        averageSprintCompletion,
        renderSection("Sprint analytics", report.sprint_analytics),
      ),
      renderOverviewCard(
        "engineering",
        "Engineering",
        `${liveCommits} live commits`,
        `${livePullRequests} live PRs · ${fixturePullRequests} fixture PRs`,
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
        `${insights.length} insights`,
        `${highInsights} critical/high · severity filter applies`,
        renderInsightSection(insights),
      ),
      renderOverviewCard(
        "data-quality",
        "Data quality",
        displayName(report.data_quality.overall_status),
        `${report.data_quality.missing_data.length} actual data gaps`,
        renderSection("Repository, filters and data quality", dataQualityDetails),
      ),
    ];
    cards.forEach((card) => dashboardSections.append(card));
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
    sources: "Checking available project data",
    github: "Collecting live GitHub evidence",
    pull_requests: "Reviewing pull-request activity",
    repair: "Checking report formatting",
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
    renderReport(payload.report);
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
    const report = JSON.parse(text);
      const validationError = validateReport(report);
      if (validationError) throw new Error(validationError);
      renderReport(report);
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
    currentReport = null;
    document.body.classList.remove("report-loaded", "card-open");
    dashboard.hidden = true;
    progressPanel.hidden = true;
    analyzer.hidden = false;
    newAnalysisButton.hidden = true;
    downloadReportButton.hidden = true;
    loadError.hidden = true;
    document.getElementById("repository-url").focus();
  });
  downloadReportButton.addEventListener("click", () => {
    if (!currentReport) return;
    const blob = new Blob([`${JSON.stringify(currentReport, null, 2)}\n`], { type: "application/json" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = `${(currentReport.repository.full_name || "engineering-report").replaceAll("/", "-")}-report.json`;
    link.click();
    URL.revokeObjectURL(link.href);
  });
  reportFile.addEventListener("change", () => loadFile(reportFile.files[0]));
  featureSearch.addEventListener("input", renderOverview);
  severityFilter.addEventListener("change", renderOverview);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      dashboardSections.querySelectorAll(".overview-card[open]").forEach((card) => {
        card.open = false;
      });
    }
  });
})();
