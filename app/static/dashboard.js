"use strict";
const element = (id) => document.getElementById(id);
const csrf = document.querySelector('meta[name="csrf-token"]').content;
const role = document.querySelector('meta[name="role"]').content;
let selectedJob = null;
let jobsPage = 1;
let findingsPage = 1;
let policies = [];
let refreshing = false;

function node(tag, text, className) {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  if (className) item.className = className;
  return item;
}
async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options, headers: { "X-CSRFToken": csrf, ...options.headers },
  });
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || "Request failed");
  return body;
}
function errorMessage(error) { element("status").textContent = error.message; }
function pageControls(kind, body) {
  element(`${kind}-page`).textContent = `${body.total} results · page ${body.page} of ${Math.max(body.pages, 1)}`;
  element(`prev-${kind}`).disabled = body.page <= 1;
  element(`next-${kind}`).disabled = body.page >= body.pages;
}
function state(text) { return node("span", text, `state ${text}`); }

async function loadJobs() {
  const body = await api(`/api/v2/jobs?page=${jobsPage}&limit=10`);
  element("jobs").replaceChildren();
  element("job-count").textContent = `${body.total} runs`;
  if (!body.items.length) {
    const row = node("tr");
    const cell = node("td", "No evaluations yet. Upload a CSV to start.");
    cell.colSpan = 5; row.append(cell); element("jobs").append(row);
  }
  for (const job of body.items) {
    const row = node("tr");
    if (selectedJob === job.id) row.className = "selected";
    const link = node("button", job.id.slice(0, 8), "text-button");
    link.addEventListener("click", () => {
      selectedJob = job.id; findingsPage = 1;
      for (const id of ["outcome", "severity", "rule-filter"]) element(id).value = "";
      refresh().catch(errorMessage);
    });
    const first = node("td"); first.append(link);
    const statusCell = node("td"); statusCell.append(state(job.state));
    row.append(first, node("td", `${job.industry} / ${job.rule_version}`), statusCell,
      node("td", `${job.processed_rows} / ${job.total_rows}`),
      node("td", job.created_at.replace("T", " ").slice(0, 19)));
    element("jobs").append(row);
  }
  pageControls("jobs", body);
}
function metric(value, label) {
  const box = node("div", undefined, "metric");
  box.append(node("strong", value.toLocaleString()), node("span", label));
  return box;
}
async function loadDetail() {
  if (!selectedJob) return;
  const job = await api(`/api/v2/jobs/${selectedJob}`);
  element("detail").hidden = false;
  element("detail-title").textContent = `${job.industry} · ${job.id.slice(0, 8)}`;
  element("detail-meta").textContent = `Policy ${job.rule_version} · ${job.attempt_count} attempts · evaluated at ${job.evaluation_at}`;
  element("failure").textContent = job.failure_code ? `${job.state}: ${job.failure_code.replaceAll("_", " ")}` : "";
  element("summary").replaceChildren(); element("downloads").replaceChildren();
  element("job-actions").replaceChildren();
  if (role !== "reviewer") {
    if (job.state === "failed") {
      const retry = node("button", "Retry", "secondary");
      retry.addEventListener("click", () => jobAction("retry").catch(errorMessage));
      element("job-actions").append(retry);
    }
    if (!["purging", "purged"].includes(job.state)) {
      const purge = node("button", "Purge data", "text-button danger");
      purge.addEventListener("click", () => {
        if (confirm("Permanently remove this job’s uploaded data, findings and exports?")) jobAction("purge").catch(errorMessage);
      });
      element("job-actions").append(purge);
    }
  }
  const complete = job.state === "succeeded";
  element("findings-section").hidden = !complete;
  if (!complete) return;
  const summary = job.summary;
  element("summary").append(metric(summary.rows, "Rows evaluated"),
    metric(summary.outcomes.fail || 0, "Failed checks"),
    metric(summary.outcomes.error || 0, "Evaluation errors"),
    metric(summary.outcomes.pass || 0, "Passed checks"));
  if (summary.evaluation_incomplete) element("failure").textContent = "Some checks could not be evaluated. Review evaluation errors before interpreting results.";
  const distribution = node("div", undefined, "distribution");
  for (const bucket of ["zero", "1-9", "10+"]) {
    const count = summary.risk_buckets[bucket] || 0;
    const label = node("label", `Risk ${bucket}: ${count} of ${summary.rows} rows `);
    const bar = node("progress"); bar.max = summary.rows; bar.value = count;
    label.append(bar); distribution.append(label);
  }
  element("summary").append(distribution);
  for (const artifact of job.artifacts) {
    const link = node("a", `Download ${artifact.kind}`, "download");
    link.href = artifact.url; element("downloads").append(link);
  }
  const policy = policies.find((item) => item.id === job.rule_set_id);
  const filter = element("rule-filter");
  const prior = filter.value;
  filter.replaceChildren(new Option("All rules", ""));
  for (const rule of policy?.definition.rules || []) filter.add(new Option(rule.id, rule.id));
  filter.value = prior;
  await loadFindings();
}
async function loadFindings() {
  const params = new URLSearchParams({ page: findingsPage, limit: 20 });
  for (const key of ["outcome", "severity"]) if (element(key).value) params.set(key, element(key).value);
  if (element("rule-filter").value) params.set("rule_id", element("rule-filter").value);
  const body = await api(`/api/v2/jobs/${selectedJob}/findings?${params}`);
  element("findings").replaceChildren();
  for (const finding of body.items) {
    const row = node("tr");
    for (const key of ["row_number", "rule_id", "outcome", "severity", "weight", "message"]) {
      const cell = node("td");
      cell.append(key === "outcome" ? state(finding[key]) : document.createTextNode(String(finding[key])));
      row.append(cell);
    }
    element("findings").append(row);
  }
  if (!body.items.length) {
    const row = node("tr"); const cell = node("td", "No findings match these filters.");
    cell.colSpan = 6; row.append(cell); element("findings").append(row);
  }
  pageControls("findings", body);
}
async function jobAction(action) {
  await api(`/api/v2/jobs/${selectedJob}${action === "retry" ? "/retry" : ""}`, {
    method: action === "retry" ? "POST" : "DELETE",
  });
  await refresh();
}
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try { await loadJobs(); await loadDetail(); }
  finally { refreshing = false; }
}
async function start() {
  policies = (await api("/api/v2/rule-sets")).items;
  const select = element("rules");
  if (select) {
    select.replaceChildren();
    for (const policy of policies.filter((p) => !p.retired)) {
      const scope = policy.scope === "workspace" ? " · workspace policy" : "";
      select.add(new Option(`${policy.industry} / ${policy.version}${scope}`, policy.id));
    }
    const showColumns = () => {
      const policy = policies.find((p) => p.id === select.value);
      element("columns").textContent = [...new Set(policy?.definition.rules.flatMap((r) => r.fields) || [])].join(", ");
    };
    select.addEventListener("change", showColumns); showColumns();
    element("upload-form").addEventListener("submit", async (event) => {
      event.preventDefault(); element("submit").disabled = true;
      element("status").textContent = "Validating upload…";
      try {
        const job = await api("/api/v2/jobs", { method: "POST", body: new FormData(event.target),
          headers: { "Idempotency-Key": crypto.randomUUID() } });
        selectedJob = job.id; jobsPage = 1; findingsPage = 1;
        element("status").textContent = "Evaluation queued. You can leave this page and return later.";
        await refresh();
      } catch (error) { errorMessage(error); }
      finally { element("submit").disabled = false; }
    });
  }
  element("refresh").addEventListener("click", () => refresh().catch(errorMessage));
  for (const id of ["outcome", "severity", "rule-filter"]) element(id).addEventListener("change", () => {
    findingsPage = 1; loadFindings().catch(errorMessage);
  });
  for (const [kind, change] of [["jobs", loadJobs], ["findings", loadFindings]]) {
    for (const [direction, delta] of [["prev", -1], ["next", 1]]) element(`${direction}-${kind}`).addEventListener("click", () => {
      if (kind === "jobs") jobsPage += delta; else findingsPage += delta;
      change().catch(errorMessage);
    });
  }
  await refresh();
  setInterval(() => refresh().catch(errorMessage), 5000);
}
start().catch(errorMessage);
