/* Guided tour over the real page: the page blurs, one section lifts out at a time,
   a bubble explains it and a curved dashed arrow points at it. */
(() => {
  const $ = (id) => document.getElementById(id);
  const tour = $("tour"), bubble = $("bubble"), path = $("tour-path");

  const STEPS = [
    { target: ".intro",
      text: "Where this started: at my last job I fixed a CRM where timestamps were silently wrong across 30 tables. No error ever fired. That's the kind of failure I wanted a connector to catch on its own." },
    { target: ".status",
      text: "I design for the person watching. One glance tells you if the connector is healthy, holding back data, or waiting on you. Same instinct as the dashboards and client portals I've shipped in React and Next.js." },
    { target: "#play-change",
      text: "Each of these is a real kind of API change. I wrote the sneaky ones on purpose. Amounts in dollars never crashes, which is exactly why it's dangerous." },
    { target: "#play-run",
      text: "This switch is the part I thought about most. I've shipped LLM features with guardrails and hard cost caps, so I don't let automation change money or API versions on its own. Mend proves those fixes, then waits for you." },
    { target: "#timeline",
      text: "Every decision shows its evidence, the fixes it ruled out, and the exact one-line change. I treat explainability like tests: eight scenarios run end to end and check the warehouse against the source, row by row." },
    { target: "#how .principles p:nth-child(5)",
      text: "Under the hood: Python and FastAPI, and a small declarative spec instead of generated code. Rules come first, a language model only when rules have nothing, and nothing reaches the warehouse until it passes the checks." },
    { target: null, links: true,
      text: "That's how I like to build. Think about the failure first, prove things with data, and keep people in the loop where it matters. Your turn: run a sync, then try Amounts in dollars." },
  ];

  let step = -1, focused = null, raf = 0, typing = 0;

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  async function type(el, text, speed = 75) {
    const my = ++typing;
    el.textContent = "";
    for (const ch of text) {
      if (my !== typing) return false;
      el.textContent += ch;
      await sleep(ch === "." || ch === "," ? speed * 4 : speed + Math.random() * 40);
    }
    return true;
  }

  async function hello() {
    tour.classList.add("tour--hello");
    const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
    $("tour-hello").hidden = false;
    $("tour-sub").classList.remove("show");
    $("tour-hello-actions").classList.remove("show");
    $("caret1").hidden = false; $("caret2").hidden = true;
    $("tw1").textContent = ""; $("tw2").textContent = "";
    if (reduced) {
      $("tw1").textContent = "Hi."; $("tw2").textContent = "I'm Hiten.";
    } else {
      await sleep(500);
      if (!(await type($("tw1"), "Hi."))) return;
      await sleep(450);
      $("caret1").hidden = true; $("caret2").hidden = false;
      if (!(await type($("tw2"), "I'm Hiten."))) return;
      await sleep(300);
    }
    $("tour-sub").classList.add("show");
    await sleep(reduced ? 0 : 450);
    $("tour-hello-actions").classList.add("show");
  }

  function unfocus() {
    if (focused) focused.classList.remove("tour-focus");
    focused = null;
  }

  function place() {
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(() => {
      const s = STEPS[step];
      if (!s) return;
      const vw = innerWidth, vh = innerHeight, gap = 34;
      const bw = bubble.offsetWidth, bh = bubble.offsetHeight;
      if (!focused) {                                   // final step: centred, no arrow
        bubble.style.left = `${(vw - bw) / 2}px`;
        bubble.style.top = `${(vh - bh) / 2}px`;
        path.setAttribute("d", "");
        return;
      }
      const t = focused.getBoundingClientRect();
      const mobile = vw < 760;
      let x, y, sx, sy, ex, ey, c1x, c1y, c2x, c2y;
      const below = vh - t.bottom, above = t.top;
      if (mobile) {
        x = 16; y = vh - bh - 16;
        sx = vw * 0.6; sy = y;
        ex = Math.min(t.left + t.width * 0.5, vw - 30); ey = Math.min(t.bottom + 10, y - 30);
        c1x = sx; c1y = sy - 50; c2x = ex + 40; c2y = ey + 40;
      } else if (t.width < vw * 0.6 && Math.max(t.left, vw - t.right) > bw + gap * 2) {   // beside a narrow section
        const onLeft = t.left > vw - t.right, side = 96, dir = onLeft ? 1 : -1;
        x = onLeft ? t.left - side - bw : t.right + side;
        y = Math.min(Math.max(t.top + 10, 80), vh - bh - 20);
        sx = onLeft ? x + bw + 8 : x - 8; sy = y + 34;
        ex = onLeft ? t.left - 12 : t.right + 12; ey = Math.min(Math.max(sy + 40, t.top + 30), t.bottom - 20);
        const d = Math.abs(ex - sx);
        c1x = sx + dir * d * 0.55; c1y = sy - 46; c2x = ex - dir * d * 0.25; c2y = ey - 36;
      } else if (below > bh + gap * 2) {                // bubble below, arrow curves up into the section
        x = Math.min(Math.max(t.left + t.width * 0.5, 16), vw - bw - 16);
        y = t.bottom + gap + 22;
        sx = x + 26; sy = y - 4;
        ex = t.left + Math.min(t.width * 0.32, 260); ey = t.bottom + 8;
        c1x = sx - 10; c1y = sy - 50; c2x = ex + 70; c2y = ey + 40;
      } else if (above > bh + gap * 2) {                // bubble above
        x = Math.min(Math.max(t.left + t.width * 0.5, 16), vw - bw - 16);
        y = t.top - gap - 22 - bh;
        sx = x + 26; sy = y + bh + 4;
        ex = t.left + Math.min(t.width * 0.32, 260); ey = t.top - 8;
        c1x = sx - 10; c1y = sy + 50; c2x = ex + 70; c2y = ey - 40;
      } else {                                          // tall section: bubble floats at its right, arrow curls left into it
        x = vw - bw - 28; y = Math.max(90, Math.min(vh - bh - 28, t.top + 40));
        sx = x - 4; sy = y + bh * 0.4;
        ex = Math.max(t.left + 40, x - 220); ey = Math.max(t.top + 30, 80);
        c1x = sx - 80; c1y = sy + 10; c2x = ex + 60; c2y = ey + 90;
      }
      bubble.style.left = `${x}px`;
      bubble.style.top = `${y}px`;
      path.setAttribute("d", `M ${sx} ${sy} C ${c1x} ${c1y}, ${c2x} ${c2y}, ${ex} ${ey}`);
    });
  }

  async function go(n) {
    typing++;                                            // stop any typing in progress
    step = n;
    tour.classList.remove("tour--hello");
    $("tour-hello").hidden = true;
    bubble.classList.remove("show");
    path.style.opacity = "0";
    unfocus();
    const s = STEPS[n];
    $("b-step").textContent = `${n + 1} of ${STEPS.length}`;
    $("b-text").textContent = s.text;
    $("b-links").hidden = !s.links;
    bubble.querySelector('[data-t="back"]').hidden = n === 0;
    bubble.querySelector('[data-t="next"]').textContent = n === STEPS.length - 1 ? "Start" : "Next";
    if (s.target) {
      focused = document.querySelector(s.target);
      focused.classList.add("tour-focus");
      const r = focused.getBoundingClientRect();
      const top = scrollY + r.top - (r.height < innerHeight * 0.5 ? innerHeight * 0.18 : 90);
      scrollTo({ top: Math.max(0, top), behavior: "smooth" });
      await sleep(520);
    }
    place();
    await sleep(60);
    bubble.classList.add("show");
    path.style.opacity = s.target ? "1" : "0";
  }

  function open() {
    tour.hidden = false;
    document.body.classList.add("touring");
    scrollTo({ top: 0 });
    step = -1;
    bubble.classList.remove("show");
    path.setAttribute("d", "");
    hello();
  }

  function close() {
    typing++;
    unfocus();
    tour.hidden = true;
    bubble.classList.remove("show");
    document.body.classList.remove("touring");
    scrollTo({ top: 0, behavior: "smooth" });
    try { localStorage.setItem("mend-toured", "1"); } catch (e) { /* storage may be blocked */ }
  }

  const next = () => (step >= STEPS.length - 1 ? close() : go(step + 1));
  const back = () => (step <= 0 ? open() : go(step - 1));

  tour.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-t]");
    if (!b) return;
    ({ next, back, skip: close })[b.dataset.t]();
  });
  document.addEventListener("keydown", (ev) => {
    if (tour.hidden) return;
    if (ev.key === "Escape") close();
    if (ev.key === "ArrowRight" || ev.key === "Enter") { ev.preventDefault(); next(); }
    if (ev.key === "ArrowLeft") back();
  });
  addEventListener("resize", place);
  addEventListener("scroll", () => { if (!tour.hidden && step >= 0) place(); }, { passive: true });

  $("about").addEventListener("click", (ev) => { ev.preventDefault(); open(); });

  let toured = false;
  try { toured = localStorage.getItem("mend-toured") === "1"; } catch (e) { toured = false; }
  const m = location.hash.match(/^#tour(?:-(\d))?$/);
  if (m && m[1]) { tour.hidden = false; document.body.classList.add("touring"); go(Number(m[1]) - 1); }
  else if (m || !toured) open();
})();
