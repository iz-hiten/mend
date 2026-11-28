const $ = (id) => document.getElementById(id);
const open = new Set();          // events whose details are expanded
let busy = false;
let state = null;

const LABEL = {
  sync: "Synced", fixed: "Fixed", recovered: "Caught up", approved: "Approved", review: "Needs you",
  held: "Held", incident: "Incident", escalated: "Stopped", rejected: "Rejected", source: "Source", info: "Noticed",
};
const STATUS = {
  idle: ["Not started", ""], healthy: ["Healthy", "healthy"],
  review: ["Waiting for you", "review"], holding: ["Holding", "holding"],
};

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function ago(iso) {
  if (!iso) return "Never";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 10) return "Just now";
  if (s < 60) return `${Math.floor(s)}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  return `${Math.floor(s / 3600)}h ago`;
}

function clock(iso) {
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function money(cents) {
  if (cents == null) return "";
  return (cents / 100).toLocaleString(undefined, { style: "currency", currency: "USD" });
}

function date(epoch) {
  if (epoch == null) return "";
  return new Date(epoch * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

async function call(path, body) {
  const res = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return res.json();
}

function renderStatus(s) {
  const [word, cls] = STATUS[s.status] || STATUS.idle;
  $("s-status").innerHTML = `<span class="dot ${cls}"></span>${word}`;
  $("s-orders").textContent = s.orders.toLocaleString();
  $("s-handled").textContent = s.handled;
  $("s-last").textContent = ago(s.last_sync);
}

function renderVersions(s) {
  $("versions").innerHTML = s.source.versions.map((v) => `
    <li class="${v.key === s.source.version ? "current" : ""}">
      <button data-version="${v.key}">
        <span class="name">${esc(v.name)}</span>${v.key === s.source.version ? '<span class="current-tag">Live</span>' : ""}
        <span class="change">${esc(v.change)}</span>
      </button>
    </li>`).join("");
}

function details(e) {
  const parts = [];
  if (e.why) parts.push(`<h4>Why</h4><p>${esc(e.why)}</p>`);
  if (e.evidence?.length) parts.push(`<h4>Evidence</h4><ul>${e.evidence.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`);
  if (e.rejected?.length) parts.push(`<h4>Ruled out</h4><ul class="ruled-out">${e.rejected.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`);
  if (e.diff?.length) {
    parts.push(`<h4>Change to the connector</h4><div class="diff">${e.diff
      .map(([sign, line]) => `<div class="${sign === "+" ? "plus" : "minus"}">${sign} ${esc(line)}</div>`).join("")}</div>`);
  }
  if (e.risk) parts.push(`<h4>Risk</h4><p>${esc(e.risk)}${e.by === "model" ? " Proposed by a language model." : ""}</p>`);
  return parts.join("");
}

function renderEvents(s) {
  if (!s.events.length) {
    $("events").innerHTML = '<li class="empty">Run a sync to start.</li>';
    return;
  }
  $("events").innerHTML = s.events.map((e) => {
    const more = details(e);
    const waiting = e.kind === "review" && !e.decided && s.pending;
    const isOpen = open.has(e.id) || waiting;
    return `
      <li>
        <div class="when">${clock(e.at)}</div>
        <div>
          <div><span class="kind k-${e.kind}">${LABEL[e.kind] || ""}</span><span class="ev-title">${esc(e.title)}</span></div>
          ${e.detail ? `<div class="ev-detail">${esc(e.detail)}</div>` : ""}
          ${more ? `<div class="details" ${isOpen ? "" : "hidden"} id="d-${e.id}">${more}</div>` : ""}
          ${waiting ? `<div class="ev-actions">
              <button class="primary small" data-act="approve">Approve fix</button>
              <button class="text small" data-act="reject">Reject</button></div>` : ""}
          ${e.decided ? `<div class="decided">${e.decided === "approved" ? "Approved." : "Rejected."}</div>` : ""}
          ${more && !waiting ? `<div class="ev-actions"><button class="text small quiet" data-toggle="${e.id}">${isOpen ? "Hide details" : "Details"}</button></div>` : ""}
        </div>
      </li>`;
  }).join("");
}

function renderRows(s) {
  if (!s.rows.length) {
    $("rows").innerHTML = '<tr><td colspan="5" class="empty">Empty.</td></tr>';
    return;
  }
  $("rows").innerHTML = s.rows.map((r) => `
    <tr>
      <td class="mono">${esc(r.id)}</td>
      <td>${esc(r.email)}</td>
      <td class="num">${money(r.amount_cents)}</td>
      <td>${esc(r.status)}</td>
      <td>${date(r.created_at)}</td>
    </tr>`).join("");
}

/* One line that always says what to do next. Text, not a tooltip or overlay. */
function renderGuide(s) {
  const kinds = s.events.map((e) => e.kind);
  const latest = kinds[0];
  const tried = new Set(s.events.filter((e) => e.kind === "source").map((e) => e.title));
  let text;
  if (!s.events.length) text = "Run a sync to load the first orders.";
  else if (s.pending) text = "Mend proved a fix but won't change money on its own. Read why below, then approve or reject it.";
  else if (latest === "source") text = "Run a sync and watch what Mend does with this change.";
  else if (latest === "escalated" || latest === "held") text = "Mend stopped instead of guessing. Pick Original to restore the API, then run a sync.";
  else if (s.source.version === "original" && tried.size === 0) text = "Now change the API. Try Amounts in dollars, the change that doesn't crash.";
  else if (latest === "recovered" || latest === "fixed") text = "Handled. Try another change. Field removed shows Mend refusing to guess.";
  else text = "Try another change, or open How it thinks to see the reasoning.";
  $("guide").textContent = text;
}

function render(s) {
  state = s;
  renderStatus(s);
  renderVersions(s);
  renderEvents(s);
  renderRows(s);
  renderGuide(s);
  $("auto").setAttribute("aria-checked", String(s.auto));
  $("sync").disabled = busy;
  $("sync").textContent = busy ? "Syncing…" : s.pending ? "Run sync anyway" : "Run sync";
}

async function act(fn) {
  if (busy) return;
  busy = true;
  render(state);
  try {
    const s = await fn();
    const before = state ? state.events.length : 0;
    busy = false;
    render(s);
    if (s.events.length > before && s.events[0].kind !== "source") {
      $("timeline").scrollIntoView({ behavior: "smooth", block: "start" });
    }
  } catch (err) {
    busy = false;
    render(state);
  }
}

$("sync").addEventListener("click", () => act(() => call("/api/sync", {})));
$("reset").addEventListener("click", () => { open.clear(); act(() => call("/api/reset", {})); });
$("auto").addEventListener("click", () => act(() => call("/api/auto", { auto: !state.auto })));

$("versions").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-version]");
  if (b) act(() => call("/api/source", { version: b.dataset.version }));
});

$("events").addEventListener("click", (ev) => {
  const t = ev.target.closest("[data-toggle]");
  if (t) {
    const id = Number(t.dataset.toggle);
    open.has(id) ? open.delete(id) : open.add(id);
    render(state);
    return;
  }
  const a = ev.target.closest("[data-act]");
  if (a) act(() => call(`/api/${a.dataset.act}`, {}));
});

setInterval(() => state && ($("s-last").textContent = ago(state.last_sync)), 5000);
call("/api/state").then(render);

/* Welcome: first visit only, reopen from About. */
const W = { el: $("welcome"), step: 1, total: 5 };

function showStep(n) {
  W.step = n;
  W.el.querySelectorAll(".w-step").forEach((s) => (s.hidden = Number(s.dataset.step) !== n));
  $("w-count").textContent = `${n} of ${W.total}`;
  W.el.querySelector('[data-w="back"]').hidden = n === 1;
  W.el.querySelector('[data-w="next"]').textContent = n === W.total ? "Start" : "Continue";
}

function openWelcome(step = 1) {
  W.el.hidden = false;
  document.body.classList.add("locked");
  showStep(Math.min(Math.max(step, 1), W.total));
}

function closeWelcome() {
  W.el.hidden = true;
  document.body.classList.remove("locked");
  try { localStorage.setItem("mend-welcomed", "1"); } catch (e) { /* storage may be blocked */ }
}

W.el.addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-w]");
  if (!b) return;
  if (b.dataset.w === "skip") closeWelcome();
  if (b.dataset.w === "back") showStep(Math.max(1, W.step - 1));
  if (b.dataset.w === "next") (W.step === W.total ? closeWelcome() : showStep(W.step + 1));
});

document.addEventListener("keydown", (ev) => {
  if (W.el.hidden) return;
  if (ev.key === "Escape") closeWelcome();
  if (ev.key === "ArrowRight") (W.step === W.total ? closeWelcome() : showStep(W.step + 1));
  if (ev.key === "ArrowLeft") showStep(Math.max(1, W.step - 1));
});

$("about").addEventListener("click", (ev) => { ev.preventDefault(); openWelcome(); });

let welcomed = false;
try { welcomed = localStorage.getItem("mend-welcomed") === "1"; } catch (e) { welcomed = false; }
const m = location.hash.match(/^#intro(?:-(\d))?$/);
if (m) openWelcome(Number(m[1] || 1));
else if (!welcomed) openWelcome();
