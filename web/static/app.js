const state = {
  ipos: [],
  ipo: "tonbo",
  variant: "reviewed",
  role: "dcm",
  tab: "register",
  run: null,
  viewer: null,
  error: "",
  citation: null,
  page: null,
  whatif: null,
};

const TABS = [
  ["register", "Register"],
  ["pipeline", "Pipeline"],
  ["fields", "Fields"],
  ["conflict", "Conflicts"],
  ["policy", "Policy"],
  ["whatif", "What-if"],
  ["review", "Review"],
  ["outputs", "Outputs"],
];

function esc(value) {
  return String(value ?? "").replace(/[&<>]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[ch]));
}

function pill(status) {
  const key = String(status || "note").toLowerCase();
  return `<span class="pill ${esc(key)}">${esc(status || "—")}</span>`;
}

async function api(path, options) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = data.detail;
    throw new Error(typeof detail === "string" ? detail : "Request failed");
  }
  return data;
}

function qs() {
  return `variant=${encodeURIComponent(state.variant)}&role=${encodeURIComponent(state.role)}`;
}

async function loadViewer() {
  try {
    state.viewer = await api("/api/me");
  } catch (error) {
    state.viewer = null;
  }
}

function viewerLine() {
  if (!state.viewer) return "Sign in is required to change a working. Reading the sample does not need it.";
  const simulated = state.viewer.simulated ? " Simulated on this computer." : "";
  return `Changes are recorded as ${state.viewer.name}.${simulated}`;
}

async function loadIpos() {
  const data = await api("/api/ipos");
  state.ipos = data.ipos;
  if (!state.ipos.some((item) => item.id === state.ipo) && state.ipos[0]) state.ipo = state.ipos[0].id;
}

async function loadRun() {
  state.error = "";
  state.citation = null;
  state.page = null;
  state.whatif = null;
  try {
    state.run = await api(`/api/runs/${state.ipo}?${qs()}`);
  } catch (error) {
    state.run = null;
    state.error = error.message;
  }
  render();
}

function render() {
  const viewer = document.getElementById("viewer");
  if (viewer) viewer.textContent = viewerLine();
  document.getElementById("role").value = state.role;
  document.getElementById("variant").value = state.variant;
  document.getElementById("error").innerHTML = state.error ? `<div class="error">${esc(state.error)}</div>` : "";
  document.getElementById("rail").innerHTML = state.ipos.map((ipo) => `
    <article class="card ${ipo.id === state.ipo ? "active" : ""}" data-ipo="${esc(ipo.id)}">
      <h2>${esc(ipo.name)}</h2>
      <p>${esc(ipo.segment)} · ${esc(ipo.template)}</p>
      <p>${ipo.reviewed ? "Reviewed pack ready" : "No reviewed pack"} · ${ipo.draft ? "draft ready" : "no draft"}</p>
    </article>
  `).join("") + `<p class="note">One template for mainboard and SME. Sample filings are public. The policy and the book are synthetic.</p>`;
  document.querySelectorAll("[data-ipo]").forEach((node) => {
    node.onclick = () => { state.ipo = node.dataset.ipo; loadRun(); };
  });
  const run = state.run;
  const meta = document.getElementById("meta");
  if (!run) {
    meta.innerHTML = `<div class="prod"><div><strong>No pack loaded.</strong><p>Run <code>python -m saakshya demo</code> or rebuild this IPO.</p></div></div>`;
  } else {
    const prod = run.productivity || {};
    meta.innerHTML = `
      <div class="prod">
        <div>
          <strong>${esc(run.name)}</strong> · ${esc(run.segment)} · machine ${esc(prod.machine_seconds || run.machine_seconds)}s
          <p>${esc(prod.note || "")}</p>
        </div>
        <div>
          <div>Assumed review ${esc(prod.assumed_review_minutes || "30")} min</div>
          <div>About ${esc(prod.assumed_reduction_percent || "—")}% under the 4.5h midpoint</div>
        </div>
      </div>`;
  }
  document.getElementById("tabs").innerHTML = TABS.map(([id, label]) =>
    `<button class="${state.tab === id ? "active" : ""}" data-tab="${id}">${label}</button>`
  ).join("");
  document.querySelectorAll("[data-tab]").forEach((node) => {
    node.onclick = () => { state.tab = node.dataset.tab; render(); };
  });
  const panel = document.getElementById("panel");
  if (!run) {
    panel.innerHTML = `<p>Nothing to review yet.</p><div class="actions"><button class="primary" id="rebuild">Rebuild draft</button></div>`;
    const button = document.getElementById("rebuild");
    if (button) button.onclick = () => rebuild(0);
    return;
  }
  panel.innerHTML = ({
    register: viewRegister,
    pipeline: viewPipeline,
    fields: viewFields,
    conflict: viewConflict,
    policy: viewPolicy,
    whatif: viewWhatIf,
    review: viewReview,
    outputs: viewOutputs,
  }[state.tab] || viewRegister)(run);
  bind(run);
}

function viewRegister(run) {
  const rows = (run.documents || []).map((doc) => `<tr>
    <td>${esc(doc.label)}</td>
    <td><code>${esc((doc.sha256 || "").slice(0, 16))}</code></td>
    <td>${esc(doc.pages ?? "—")}</td>
    <td>${esc(doc.confidentiality)}</td>
    <td>${doc.ocr ? "OCR" : esc(doc.role)}</td>
  </tr>`).join("");
  return `<h3>Document register</h3>
    <p class="note">${esc(run.masking_note || "")} LLM: ${esc((run.llm || {}).label || "")}. Second reader: ${esc((run.llm || {}).values_from || "")}.</p>
    <table><thead><tr><th>Document</th><th>SHA-256</th><th>Pages</th><th>Class</th><th>Read</th></tr></thead><tbody>${rows}</tbody></table>
    <div class="actions">
      <button id="rebuild">Rebuild unresolved draft</button>
      <label class="field">Upload a PDF<input id="upload" type="file" accept="application/pdf,.pdf" /></label>
    </div>`;
}

function viewPipeline(run) {
  const max = Math.max(...(run.stages || []).map((stage) => Number(stage.seconds) || 0), 1);
  const rows = (run.stages || []).map((stage) => `
    <div class="stage">
      <strong>${esc(stage.label)}</strong>
      <div class="bar"><span style="width:${Math.max(6, (Number(stage.seconds) / max) * 100)}%"></span></div>
      <span>${esc(stage.seconds)}s</span>
    </div>
    <p class="note">${esc(stage.detail)}</p>`).join("");
  const ocr = run.ocr_policy || {};
  return `<h3>Seven stages</h3>${rows}
    <p>Policy scan OCR confirmed: ${ocr.confirmed ? "yes" : "no"}. Clause 4.2 seen: ${esc(ocr.clause_4_2_seen)}. Floor 2,000 seen: ${esc(ocr.floor_2000_seen)}. Pinned YAML is the threshold. OCR does not replace it.</p>`;
}

function viewFields(run) {
  const rows = (run.fields || []).map((field) => `<tr>
    <td>${esc(field.label)}</td>
    <td><strong>${esc(field.value)}</strong></td>
    <td>${esc(field.unit)}</td>
    <td>${pill(field.use)} ${esc(field.passed)}/5</td>
    <td>${field.citation ? `<button data-field="${esc(field.id)}">${esc(field.citation.label)}</button>` : "—"}</td>
  </tr>`).join("");
  let drawer = "";
  if (state.citation) {
    const cite = state.citation.citation;
    const highlighted = state.page ? highlight(state.page.text, cite ? cite.quote : "") : "";
    drawer = `<div class="split"><div>
      <h3>${esc(state.citation.label)}</h3>
      <p>${esc(cite ? cite.label : "No citation")} · ${esc(cite ? cite.extractor : "")}</p>
      <blockquote class="quote">${esc(cite ? cite.quote : "")}</blockquote>
      <p class="note">Second reader: ${esc(state.citation.second ? state.citation.second.label : "—")} · agreement ${esc(state.citation.agreement)}</p>
    </div><div>
      <h3>Cited page</h3>
      <div class="page">${highlighted || "Page text is masked or unavailable."}</div>
    </div></div>`;
  }
  return `<h3>Extracted fields</h3><p class="note">A field is used in the working only when both readers agree and all five gates pass.</p>
    <table><thead><tr><th>Field</th><th>Value</th><th>Unit</th><th>Gates</th><th>Citation</th></tr></thead><tbody>${rows}</tbody></table>${drawer}`;
}

function highlight(text, quote) {
  const needle = String(quote || "").replace(/\s+/g, " ").trim().slice(0, 90);
  const hay = String(text || "").replace(/\s+/g, " ");
  const at = needle ? hay.indexOf(needle) : -1;
  if (at < 0) return esc(hay.slice(0, 1200));
  const start = Math.max(0, at - 220);
  const end = Math.min(hay.length, at + needle.length + 280);
  return `${esc(hay.slice(start, at))}<mark>${esc(hay.slice(at, at + needle.length))}</mark>${esc(hay.slice(at + needle.length, end))}`;
}

function viewConflict(run) {
  const conflict = run.conflict || {};
  if (!conflict.applies) return `<h3>Conflicts</h3><p>N/A — this filing has no gross-versus-net offer-size conflict.</p>`;
  const cards = (conflict.candidates || []).map((item) => `
    <article class="candidate ${conflict.choice === item.id ? "chosen" : ""}">
      <h3>${esc(item.label)}</h3>
      <p>Rs ${esc(item.value_cr)} Cr</p>
      <p class="note">${esc(item.source)}</p>
    </article>`).join("");
  const form = conflict.open && state.variant === "draft" ? `
    <form id="resolve">
      <p class="note">${esc(viewerLine())} The basis is recorded under that person, not under a name typed here.</p>
      <label class="field">Basis
        <select name="choice">
          <option value="gross_at_cap">Gross at cap</option>
          <option value="net_of_employee_discount">Net of employee discount</option>
        </select>
      </label>
      <label class="field">Reason<input name="reason" type="text" value="Keep the employee discount visible as its own bridge." /></label>
      <div class="actions"><button class="primary" type="submit">Record choice</button></div>
    </form>` : `<p>Chosen by ${esc(conflict.actor)} (${esc(conflict.actor_type)}): ${esc(conflict.choice_label)}. ${esc(conflict.reason)}</p>`;
  return `<h3>Offer size is not auto-picked</h3><p>${esc(conflict.explanation)}</p><div class="candidates">${cards}</div>${form}
    <h3>Other exceptions</h3><ul>${(run.exceptions || []).filter((item) => item.id !== "offer_size").map((item) => `<li>${pill(item.resolved ? "resolved" : item.severity)} ${esc(item.title)}</li>`).join("")}</ul>`;
}

function viewPolicy(run) {
  const rows = (run.policy || []).map((item) => `<tr>
    <td>${esc(item.clause)}</td><td>${esc(item.name)}</td><td>${pill(item.status)}</td><td>${esc(item.detail)} ${esc(item.observation || "")}</td>
  </tr>`).join("");
  return `<h3>Policy and illustrative RBI check</h3>
    <p class="note">Fail closed. A missing bid is manual, not a zero and not a pass. The RBI row is an illustrative encoding, not a Master Direction.</p>
    <table><thead><tr><th>Clause</th><th>Test</th><th>Status</th><th>Detail</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function viewWhatIf(run) {
  const rows = (run.scenarios || []).map((item) => `<tr>
    <td>${esc(item.bid_cr_input || item.bid_cr)}</td>
    <td>${esc(item.holding_pct)}%</td>
    <td>${pill(item.holding_status)}</td>
    <td>${esc(item.industry_cr)}</td>
    <td>${pill(item.industry_status)}</td>
    <td>${pill(item.issuer_status)}</td>
  </tr>`).join("");
  const live = state.whatif ? `<p>Server result for Rs ${esc(state.whatif.bid_cr)} Cr: holding ${esc(state.whatif.holding_pct)}% ${pill(state.whatif.holding_status)} · industry ${esc(state.whatif.industry_cr)} ${pill(state.whatif.industry_status)} · issuer ${pill(state.whatif.issuer_status)} · stop-loss Rs ${esc(state.whatif.stop_loss_trigger_inr)}</p>` : "";
  return `<h3>What-if bid</h3>
    <p class="note">The browser does not do this arithmetic. Each figure comes back from the Decimal engine. Scenarios are not the booked bid.</p>
    <div class="actions">
      <button data-bid="10">Rs 10 Cr</button>
      <button data-bid="15">Rs 15 Cr</button>
      <button data-bid="42">Rs 42 Cr</button>
      <label class="field">Custom<input id="custom-bid" type="text" value="10" /></label>
      <button id="custom-go" class="primary">Calculate</button>
    </div>
    ${live}
    <table><thead><tr><th>Bid Cr</th><th>Holding</th><th>Holding test</th><th>Industry Cr</th><th>Industry test</th><th>Issuer test</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function viewReview(run) {
  const review = run.review || {};
  const maker = review.maker || {};
  const checker = review.checker || {};
  const events = (run.audit || []).slice(-8).map((event) => `<tr>
    <td>${esc(event.seq)}</td><td>${esc(event.actor)}</td><td>${esc(event.actor_type)}</td><td>${esc(event.action)}</td><td>${esc(event.reason || event.detail)}</td>
  </tr>`).join("");
  return `<h3>Maker-checker</h3>
    <p>Decision ${pill(review.decision)}. Hard blocks: ${esc((review.hard_blocks || []).join("; ") || "none")}.</p>
    <p>Maker: ${esc(maker.name || "—")} (${esc(maker.actor_type || "—")}). ${esc(maker.reason || "")}</p>
    <p>Checker: ${esc(checker.name || "—")} (${esc(checker.actor_type || "—")}). ${esc(checker.reason || "")}</p>
    <p class="note">A scripted_demo actor is a recorded walkthrough, not a human committee. The person who submitted cannot approve. A policy fail cannot be flipped to a pass.</p>
    ${state.variant === "draft" ? `<form id="decide">
      <p class="note">${esc(viewerLine())}</p>
      <label class="field">Reason<input name="reason" type="text" value="Conflict is recorded. Manual items stay open." /></label>
      <div class="actions">
        <button class="primary" name="decision" value="approve" type="submit">Approve</button>
        <button name="decision" value="reject" type="submit">Reject</button>
      </div>
    </form>` : `<p class="note">The reviewed pack stays as the offline demo recorded it.</p>`}
    <h3>Audit tail</h3>
    <table><thead><tr><th>#</th><th>Actor</th><th>Type</th><th>Action</th><th>Reason</th></tr></thead><tbody>${events}</tbody></table>`;
}

function viewOutputs(run) {
  const files = ["IPO_Working.xlsx", "IC_Note.docx", "IC_Note.pdf", "Exception_Report.pdf", "Exception_Report.json", "Audit_Trail.json", "Audit_Trail.csv"];
  const links = files.map((name) => `<a class="file" href="/api/runs/${esc(state.ipo)}/download/${name}?${qs()}">${esc(name)}</a>`).join("");
  const completeness = run.completeness || {};
  return `<h3>Four outputs</h3>
    <p>Sections filled ${esc(completeness.filled)}/${esc(completeness.sections)} (${esc(completeness.ratio)}). Downloads follow the selected role, so a public pack masks the book.</p>
    <div>${links}</div>`;
}

function bind() {
  const rebuildDraft = document.getElementById("rebuild");
  if (rebuildDraft) rebuildDraft.onclick = () => rebuild();
  const upload = document.getElementById("upload");
  if (upload) upload.onchange = async () => {
    const body = new FormData();
    body.append("file", upload.files[0]);
    try {
      state.run = await api(`/api/runs/${state.ipo}/upload?variant=draft&role=${encodeURIComponent(state.role)}`, { method: "POST", body });
      state.variant = "draft";
      state.error = "";
    } catch (error) {
      state.error = error.message;
    }
    render();
  };
  document.querySelectorAll("[data-field]").forEach((node) => {
    node.onclick = () => openField(node.dataset.field);
  });
  document.querySelectorAll("[data-bid]").forEach((node) => {
    node.onclick = () => askBid(node.dataset.bid);
  });
  const custom = document.getElementById("custom-go");
  if (custom) custom.onclick = () => askBid(document.getElementById("custom-bid").value);
  const resolveForm = document.getElementById("resolve");
  if (resolveForm) resolveForm.onsubmit = async (event) => {
    event.preventDefault();
    const data = new FormData(resolveForm);
    try {
      state.run = await api(`/api/runs/${state.ipo}/resolve?variant=draft&role=${encodeURIComponent(state.role)}`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ choice: data.get("choice"), reason: data.get("reason") }),
      });
      state.variant = "draft";
      state.error = "";
    } catch (error) {
      state.error = error.message;
    }
    render();
  };
  const decideForm = document.getElementById("decide");
  if (decideForm) decideForm.onsubmit = async (event) => {
    event.preventDefault();
    const data = new FormData(decideForm);
    const decision = event.submitter ? event.submitter.value : "approve";
    try {
      state.run = await api(`/api/runs/${state.ipo}/decide?variant=draft&role=checker`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ decision, reason: data.get("reason") }),
      });
      state.variant = "draft";
      state.error = "";
    } catch (error) {
      state.error = error.message;
    }
    render();
  };
}

async function openField(id) {
  const field = (state.run.fields || []).find((item) => item.id === id);
  state.citation = field;
  state.page = null;
  if (field && field.citation) {
    try {
      state.page = await api(`/api/runs/${state.ipo}/page?doc=${field.citation.doc_id}&pdf_page=${field.citation.pdf_page}&${qs()}`);
    } catch (error) {
      state.error = error.message;
    }
  }
  render();
}

async function askBid(value) {
  try {
    state.whatif = await api(`/api/runs/${state.ipo}/what-if?${qs()}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ bid_cr: value }),
    });
    state.error = "";
  } catch (error) {
    state.error = error.message;
  }
  render();
}

async function rebuild() {
  state.error = "Running the pipeline. The first cold parse takes longer.";
  render();
  try {
    await api(`/api/runs/${state.ipo}/rebuild`, { method: "POST" });
    state.variant = "draft";
    await loadIpos();
    await loadRun();
  } catch (error) {
    state.error = error.message;
    render();
  }
}

document.getElementById("role").onchange = (event) => { state.role = event.target.value; loadRun(); };
document.getElementById("variant").onchange = (event) => { state.variant = event.target.value; loadRun(); };

loadViewer().then(loadIpos).then(loadRun).catch((error) => {
  state.error = error.message;
  render();
});
