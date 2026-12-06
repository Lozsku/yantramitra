// YantraMitra browser client: mic -> 16 kHz PCM16 over WebSocket, 24 kHz PCM16 back to the speaker.
(() => {
  const $ = (id) => document.getElementById(id);
  const talkBtn = $("talkBtn"), state = $("talkState"), convo = $("convo");
  let ws = null, micStream = null, workletNode = null;
  let playHead = 0, playing = [], agentTurnOpen = false, userBubble = null, agentBubble = null;
  let lastVoiceAt = 0, awaitingFirstAudio = false, levelVal = 0, pendingText = null;

  function esc(s) { return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }

  // ---------- phones: one section at a time (Chat, Machine, Plant, Agent); the mic bar stays at the bottom ----------
  const phone = window.matchMedia("(max-width: 760px)");
  function showTab(name) {
    document.body.dataset.tab = name;
    document.querySelectorAll("#tabs button").forEach((b) => { b.classList.toggle("on", b.dataset.tab === name); if (b.dataset.tab === name) b.classList.remove("new"); });
    if (name === "chat") convo.scrollTop = 1e9;
    try { sessionStorage.setItem("ym_tab", name); } catch (e) {}
  }
  // Something changed in a section you are not looking at: put a dot on its tab.
  function notifyTab(name) {
    if (!phone.matches || document.body.dataset.tab === name) return;
    const b = document.querySelector(`#tabs button[data-tab="${name}"]`); b && b.classList.add("new");
  }
  $("tabs").onclick = (e) => { const b = e.target.closest("button[data-tab]"); if (b) showTab(b.dataset.tab); };
  try { const t = sessionStorage.getItem("ym_tab"); if (t) showTab(t); } catch (e) {}
  if (phone.matches) $("typeInput").placeholder = "Type a question";

  // ---------- the plant: every machine, which one the agent is on, which one you are looking at ----------
  const LABELS = { vibration_mm_s: "Vibration mm/s", de_bearing_temp_c: "DE bearing °C", nde_bearing_temp_c: "NDE bearing °C",
    motor_current_a: "Motor current A", pressure_bar: "Pressure bar", oil_temp_c: "Oil °C", filter_dp_bar: "Filter ΔP bar" };
  let plant = {};            // asset id -> latest readings
  let focusAsset = null;     // the machine the agent is working on (from its tool calls)
  let viewAsset = null;      // a machine the technician tapped to look at; null = follow the agent
  let convAssets = [];       // machines discussed in this conversation, in order
  const shown = () => viewAsset || focusAsset || Object.keys(plant)[0];
  const level = (a) => !a ? "unknown" : a.active_alarms.some((x) => x.level === "TRIP") ? "trip" : a.active_alarms.length ? "alarm" : "ok";

  async function refreshPlant() {
    try {
      const list = await (await fetch("/api/plant")).json();
      plant = Object.fromEntries(list.map((a) => [a.asset_id, a]));
      await refreshHistory5();
      renderPlant(); renderAssetCard(); renderTrail();
    } catch (e) {}
  }

  // ---------- how each reading behaved over the last few minutes ----------
  let trendMinutes = 5, hist = null, histSeq = 0, agentLooked = null;  // agentLooked: {asset, minutes, until}
  try { trendMinutes = +sessionStorage.getItem("ym_trend_min") || 5; } catch (e) {}
  // Only the newest request counts: switching machine or window while one is loading must not show stale data.
  async function refreshHistory5() {
    const id = shown(); if (!id) return;
    const my = ++histSeq;
    try {
      const h = await (await fetch(`/api/plant/${encodeURIComponent(id)}/history?minutes=${trendMinutes}`)).json();
      if (my === histSeq && h.asset_id) hist = h;
    } catch (e) {}
  }
  function setTrendWindow(m) {
    trendMinutes = m; try { sessionStorage.setItem("ym_trend_min", String(m)); } catch (e) {}
    document.querySelectorAll("#trendWin button").forEach((b) => b.setAttribute("aria-pressed", String(+b.dataset.min === m)));
    refreshHistory5().then(renderAssetCard);
  }
  $("trendWin").onclick = (e) => { const b = e.target.closest("button[data-min]"); if (b) setTrendWindow(+b.dataset.min); };
  document.querySelectorAll("#trendWin button").forEach((b) => b.setAttribute("aria-pressed", String(+b.dataset.min === trendMinutes)));
  const fmtAgo = (s) => s < 60 ? `${s} s ago` : `${Math.floor(s / 60)} min ${s % 60 ? (s % 60) + " s " : ""}ago`;
  const TREND_WORD = { rising: "▲ rising", falling: "▼ falling", steady: "● steady", spiking: "⚡ spiking" };

  // One reading over the window: a 2px line with a light wash, the alarm limit as a labelled hairline,
  // a dot on the current value and on each peak past the alarm. Hover or drag for the value at any moment.
  function sparkline(tag, h) {
    const ys = h.series[tag], ts = h.t, st = h.tags[tag]; if (!ys || ys.length < 2) return "";
    const W = 160, H = 46, top = 6, bot = 6;
    let lo = Math.min(...ys), hi = Math.max(...ys);
    const lim = st.alarm_limit, span0 = Math.max(hi - lo, Math.abs(hi) * 0.02, 0.01);
    // Show the alarm line when it is close enough to the data to say something; otherwise name it in the label.
    const showLim = lim != null && lim <= hi + span0 * 1.5 && lim >= lo - span0 * 1.5;
    if (showLim) { lo = Math.min(lo, lim); hi = Math.max(hi, lim); }
    // At least 8% of the value tall, so the normal flicker of a steady reading does not look like a swing.
    const minSpan = Math.abs((lo + hi) / 2) * 0.08;
    if (hi - lo < minSpan) { const mid = (hi + lo) / 2; lo = mid - minSpan / 2; hi = mid + minSpan / 2; }
    const pad = (hi - lo) * 0.08 || 0.01; lo -= pad; hi += pad;
    const x = (i) => (i / (ys.length - 1)) * W, y = (v) => top + (1 - (v - lo) / (hi - lo)) * (H - top - bot);
    const pts = ys.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
    const peaks = (st.excursions || []).map((ev) => {
      const i = ts.findIndex((tt) => -tt <= ev.ago_s); if (i < 0) return "";
      let j = i, best = i; while (j < ys.length && (st.limit_side === "low" ? ys[j] <= lim : ys[j] >= lim)) { if (st.limit_side === "low" ? ys[j] < ys[best] : ys[j] > ys[best]) best = j; j++; }
      return dot(x(best), y(ys[best]), "peak");
    }).join("");
    const label = `${LABELS[tag] || tag}, last ${h.minutes} min: ${st.trend}, from ${st.first} to ${st.now}, range ${st.min} to ${st.max}` +
      (st.excursion_count ? `, past alarm ${lim} ${st.excursion_count} times` : "");
    return `<svg class="spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(label)}" data-tag="${esc(tag)}">
      ${showLim ? `<line class="lim" x1="0" x2="${W}" y1="${y(lim).toFixed(1)}" y2="${y(lim).toFixed(1)}"/>` : ""}
      <polygon class="wash" points="0,${H} ${pts} ${W},${H}"/>
      <polyline class="line" points="${pts}"/>${peaks}
      ${dot(W, y(ys[ys.length - 1]), "end")}
      <line class="cross hidden" x1="0" x2="0" y1="0" y2="${H}"/></svg>` +
      (showLim ? `<span class="limlabel" style="top:${(y(lim) / H * 100).toFixed(0)}%">alarm ${lim}</span>` : "");
  }
  // The chart stretches to its tile, so dots are round-capped zero-length strokes (they stay round), with a white ring.
  function dot(cx, cy, cls) {
    const c = `x1="${cx.toFixed(1)}" y1="${cy.toFixed(1)}" x2="${cx.toFixed(1)}" y2="${cy.toFixed(1)}"`;
    return `<line class="ring" ${c}/><line class="dot ${cls}" ${c}/>`;
  }
  // Crosshair and tooltip, shared by every tile (event delegation survives the 5 s re-render).
  const tip = document.createElement("div"); tip.className = "sparktip hidden"; document.body.appendChild(tip);
  function sparkHover(e) {
    const svg = e.target.closest && e.target.closest("svg.spark");
    if (!svg || !hist || !hist.series[svg.dataset.tag]) { tip.classList.add("hidden"); document.querySelectorAll(".spark .cross").forEach((c) => c.classList.add("hidden")); return; }
    const r = svg.getBoundingClientRect(), ys = hist.series[svg.dataset.tag];
    const i = Math.max(0, Math.min(ys.length - 1, Math.round(((e.clientX - r.left) / r.width) * (ys.length - 1))));
    const cross = svg.querySelector(".cross"), cx = (i / (ys.length - 1)) * 160;
    cross.setAttribute("x1", cx); cross.setAttribute("x2", cx); cross.classList.remove("hidden");
    const tag = svg.dataset.tag, lim = hist.tags[tag].alarm_limit, side = hist.tags[tag].limit_side, v = ys[i];
    const past = lim != null && (side === "low" ? v <= lim : v >= lim);
    tip.innerHTML = `<b>${esc(v)}</b> ${esc((LABELS[tag] || tag).split(" ").pop())}<br><small>${esc(fmtAgo(-hist.t[i]))}${past ? " · past alarm " + esc(lim) : ""}</small>`;
    tip.classList.remove("hidden");
    tip.style.left = Math.min(window.innerWidth - 150, e.clientX + 12) + "px"; tip.style.top = (e.clientY - 46) + "px";
  }
  $("assetMetrics").addEventListener("pointermove", sparkHover);
  $("assetMetrics").addEventListener("pointerleave", sparkHover);
  function renderPlant() {
    const ids = Object.keys(plant), alarms = ids.filter((id) => level(plant[id]) !== "ok").length;
    $("plantCount").textContent = `· ${ids.length} machines`;
    const sum = $("plantSummary");
    sum.className = "pill " + (alarms ? "bad" : "ok"); sum.textContent = alarms ? `${alarms} in alarm` : "all normal";
    $("tabAlarms").textContent = alarms || "";
    $("plantList").innerHTML = ids.map((id) => {
      const a = plant[id], lv = level(a), main = Object.entries(a.values)[0] || [];
      const tags = [id === focusAsset ? `<span class="tag focus">Agent focus</span>` : "",
        id === viewAsset && id !== focusAsset ? `<span class="tag view">Viewing</span>` : "",
        convAssets.includes(id) && id !== focusAsset ? `<span class="tag seen">discussed</span>` : ""].join("");
      return `<button type="button" role="listitem" class="machine ${id === focusAsset ? "isfocus" : ""} ${id === shown() ? "shown" : ""}" data-id="${esc(id)}">
        <span class="dot ${lv}" title="${lv}"></span>
        <span class="mname"><b>${esc(a.name)}</b><small>${esc(a.area || "")} · ${esc(id)}</small></span>
        <span class="mval"><small>${esc(LABELS[main[0]] || main[0] || "")}</small><b>${esc(main[1] ?? "")}</b></span>${tags}</button>`;
    }).join("");
  }
  $("plantList").onclick = (e) => {
    const b = e.target.closest(".machine"); if (!b) return;
    viewAsset = b.dataset.id === focusAsset ? null : b.dataset.id; renderPlant(); renderAssetCard();
    refreshHistory5().then(renderAssetCard);
    if (phone.matches) showTab("machine");
  };
  $("backToFocus").onclick = (e) => { e.preventDefault(); viewAsset = null; renderPlant(); renderAssetCard(); refreshHistory5().then(renderAssetCard); };
  function renderAssetCard() {
    const a = plant[shown()]; if (!a) return;
    const following = !viewAsset || viewAsset === focusAsset;
    $("assetLabel").textContent = focusAsset && following ? "Agent focus" : focusAsset ? "Viewing · agent is on " + (plant[focusAsset] || {}).name : "Machine";
    $("assetCard").classList.toggle("following", !!focusAsset && following);
    $("backToFocus").classList.toggle("hidden", following || !focusAsset);
    $("assetName").textContent = a.name;
    const alarmTags = new Set(a.active_alarms.map((x) => x.tag));
    const h = hist && hist.asset_id === a.asset_id ? hist : null;
    $("trendNote").textContent = h && Object.values(h.tags).every((t) => t.trend === "steady" && !t.time_past_alarm_s)
      ? `All readings steady and inside their limits for the last ${h.minutes} min.` : "";
    const looked = agentLooked && agentLooked.asset === a.asset_id && Date.now() < agentLooked.until;
    $("trendHead").innerHTML = h ? `Last ${h.minutes} min${looked ? ` <span class="tag focus">Agent looked at this</span>` : ""}` : "Readings";
    $("assetMetrics").innerHTML = Object.entries(a.values).map(([k, v]) => {
      const st = h && h.tags[k];
      // Up is bad for a high limit and down is bad for a low one: the change is coloured by that, the trend word says it.
      const bad = st && ((st.limit_side === "low" && st.change < 0) || (st.limit_side !== "low" && st.change > 0));
      const moving = st && (st.trend === "rising" || st.trend === "falling");
      const delta = st ? `<span class="delta ${moving ? (bad ? "worse" : "better") : ""}" title="Change over the last ${h.minutes} min">${st.change > 0 ? "+" : ""}${st.change}</span>` : "";
      const word = st ? `<span class="tword ${st.trend}">${TREND_WORD[st.trend] || st.trend}${st.excursion_count && st.trend === "spiking" ? ` ×${st.excursion_count}` : ""}</span>` : "";
      return `<div class="metric ${alarmTags.has(k) ? "alarm" : ""}"><small>${LABELS[k] || k}</small><div class="mrow"><b>${v}</b>${delta}</div>` +
        (st ? `${word}<div class="sparkwrap">${sparkline(k, h)}</div>` : "") + `</div>`;
    }).join("");
    const al = $("assetAlarm");
    if (a.active_alarms.length) { al.className = "pill bad"; al.textContent = a.active_alarms.map((x) => `${LABELS[x.tag] || x.tag} ${x.level}`).join(", "); }
    else { al.className = "pill ok"; al.textContent = "normal"; }
  }
  // Machines this conversation has been through, latest last: "Kiln-2 ID fan → Cooler fan 3".
  function renderTrail() {
    const t = $("trail");
    if (!convAssets.length) { t.classList.add("hidden"); return; }
    t.classList.remove("hidden");
    t.innerHTML = `<small class="muted">Machines in this conversation:</small> ` + convAssets.map((id) =>
      `<span class="chip ${id === focusAsset ? "on" : ""}"><span class="dot ${level(plant[id])}"></span>${esc((plant[id] || {}).name || id)}</span>`).join(`<span class="arrow">→</span>`);
  }
  function flash(el) { if (!el) return; el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash"); }
  function setFocus(id, { divider = false, from = null, via = "" } = {}) {
    if (!id) return;
    const changed = id !== focusAsset;
    focusAsset = id; viewAsset = null;
    if (changed) refreshHistory5().then(renderAssetCard);
    convAssets = convAssets.filter((x) => x !== id).concat(id);
    renderPlant(); renderAssetCard(); renderTrail();
    if (changed) { flash($("assetCard")); flash(document.querySelector(`.machine[data-id="${CSS.escape(id)}"]`)); if (divider) notifyTab("machine"); }
    if (divider && changed) focusDivider(convo, id, from && from.id, via);
  }
  function focusDivider(box, id, fromId, via) {
    const a = plant[id] || {}, f = fromId && plant[fromId];
    const d = document.createElement("div"); d.className = "msg focusmark";
    d.innerHTML = `<span class="dot ${level(plant[id])}"></span><span>${f ? `Moved from <s>${esc(f.name)}</s> to` : "Now on"} <b>${esc(a.name || id)}</b>${a.area ? ` · ${esc(a.area)}` : ""}</span>${via ? `<small>${esc(TOOL_LABEL[via] || via)}</small>` : ""}`;
    box.appendChild(d); box.scrollTop = 1e9;
  }
  refreshPlant(); setInterval(refreshPlant, 5000);

  // ---------- the agent's tools: which exist, which is running now ----------
  const TOOL_LABEL = { get_asset_status: "Live readings", get_reading_history: "Reading history", search_knowledge: "Plant documents", get_work_order_history: "Work order history",
    check_spare_stock: "Spare stock", propose_work_order: "Draft work order", propose_permit: "Draft permit",
    confirm_action: "Execute after yes", cancel_action: "Cancel draft" };
  const toolUses = {};
  function renderToolChips(names) {
    $("toolCount").textContent = `· ${names.length}`;
    $("toolChips").innerHTML = names.map((n) => `<span class="tchip" data-tool="${esc(n)}" title="${esc(n)}">${esc(TOOL_LABEL[n] || n)}<i></i></span>`).join("");
  }
  function toolChip(name, state) {
    const c = document.querySelector(`.tchip[data-tool="${CSS.escape(name)}"]`); if (!c) return;
    if (state === "busy") { c.classList.add("busy"); return; }
    c.classList.remove("busy"); c.classList.add("used"); c.classList.toggle("err", state === "err");
    toolUses[name] = (toolUses[name] || 0) + 1; c.querySelector("i").textContent = toolUses[name];
  }
  // A dropped session or a cut-off answer must not leave a tool looking busy.
  function idleTools() { document.querySelectorAll(".tchip.busy").forEach((c) => c.classList.remove("busy")); }
  renderToolChips(Object.keys(TOOL_LABEL));

  // ---------- conversation UI ----------
  function bubble(cls, text, box = convo) { const d = document.createElement("div"); d.className = "msg " + cls; d.textContent = text; box.appendChild(d); box.scrollTop = 1e9; return d; }
  function sys(text) { bubble("sys", text); }
  function toolLog(name, info, ms, ok = true) {
    const d = document.createElement("div"); d.className = "tl" + (ok ? "" : " err");
    d.innerHTML = `<span class="n">${name}</span>${ms != null ? `<span class="ms">${ms} ms</span>` : ""}<div>${info}</div>`;
    $("toolLog").prepend(d);
  }
  const ago = (ts) => { const s = Date.now() / 1000 - ts; return s < 90 ? "just now" : s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} days ago`; };
  const when = (ts) => new Date(ts * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

  // Draw a saved transcript: [role, text, time, asset id]. Tool calls become a row of small chips,
  // machine switches become a divider, so a past conversation reads like it did live.
  function drawLines(box, lines, cls = "") {
    let tools = null, last = null;
    for (const [role, text, , aid] of lines) {
      if (role === "tool") {
        const name = String(text).split(" -> ")[0];
        if (!tools) { tools = document.createElement("div"); tools.className = "msg toolrow"; box.appendChild(tools); }
        tools.insertAdjacentHTML("beforeend", `<span class="tchip small used">${esc(TOOL_LABEL[name] || name)}</span>`);
        continue;
      }
      tools = null;
      if (role === "focus") { focusDivider(box, aid, last, ""); last = aid; continue; }
      if (String(text).trim()) bubble((role === "user" ? "user" : "agent") + (cls ? " " + cls : ""), text, box);
    }
  }
  let shownConv = null;   // id of the conversation on screen
  function showConversation(c, label, live = false) {
    convo.innerHTML = ""; $("toolLog").innerHTML = ""; $("confirmBox").className = "confirm hidden";
    $("sources").innerHTML = `<small class="muted">Manual pages, SOPs and past work orders appear here.</small>`;
    shownConv = c ? c.id : null; $("convTitle").textContent = c && c.title ? "· " + c.title : "";
    convAssets = []; focusAsset = null;
    if (!c) { renderPlant(); renderAssetCard(); renderTrail(); return; }
    if (label) bubble("sep", label);
    drawLines(convo, c.lines || [], "earlier");
    (c.records || []).forEach((r) => bubble("sys", `${r.id} ${r.status}: ${r.what || ""}`));
    (c.drafts || []).forEach((d) => { const box = $("confirmBox"); box.className = "confirm"; box.innerHTML = `<b>Still waiting for your "yes"</b><div>${esc(d.read_back)}</div><small class="muted">Draft ${esc(d.id)}: nothing has been written yet.</small>`; });
    convAssets = (c.assets || []).slice();
    if (c.asset && c.asset.id) setFocus(c.asset.id); else { renderPlant(); renderAssetCard(); renderTrail(); }
    bubble("sep", live ? "Now" : "Tap the mic or type to continue");
  }

  function onTool(ev) {
    if (ev.type === "tool_call") { notifyTab("agent"); toolChip(ev.name, "busy"); toolLog(ev.name, esc(JSON.stringify(ev.args)), null); return; }
    const r = ev.result || {}, ok = !r.error;
    toolChip(ev.name, ok ? "ok" : "err");
    toolLog(ev.name + (ok ? " ✓" : " ✗"), esc(ok ? summarize(ev.name, r) : r.error), r._ms, ok);
    if (ev.name === "search_knowledge" && r.results) {
      const excerpt = (t) => t.split("\n").filter((l) => l.trim() && !l.startsWith("#")).join(" ").slice(0, 180);
      const tag = (s) => [s.type, s.lang && s.lang !== "en" ? s.lang : ""].filter(Boolean).join(" · ");
      $("sources").innerHTML = r.results.map((s) => `<div class="src"><b>${esc(s.source)}</b>${esc(s.title)}${tag(s) ? ` <small>(${esc(tag(s))})</small>` : ""}<br><small>${esc(excerpt(s.text))}…</small></div>`).join("")
        || `<div class="src"><small>Nothing relevant in the plant documents.</small></div>`;
    }
    if (ev.name === "get_work_order_history" && r.work_orders) {
      $("sources").insertAdjacentHTML("afterbegin", r.work_orders.slice(0, 2).map((w) => `<div class="src"><b>${w.id}</b>${esc(w.problem)} → ${esc(w.action)}</div>`).join(""));
    }
    const box = $("confirmBox");
    if ((ev.name === "propose_work_order" || ev.name === "propose_permit") && r.draft_id) {
      box.className = "confirm"; box.innerHTML = `<b>Waiting for your "yes"</b><div>${esc(r.read_back)}</div><small class="muted">Draft ${r.draft_id}: nothing has been written yet.</small>`;
    }
    if (ev.name === "confirm_action") {
      if (r.status === "DONE") { const rec = r.record; box.className = "confirm done"; box.innerHTML = `<b>${rec.id} ${rec.status}</b><div>${esc(rec.action || rec.work || "")}</div><small>${r.verified ? "Verified by reading it back from the maintenance API" : ""}${rec.reserved ? ` · reserved ${rec.reserved.qty} × ${rec.reserved.part_no} (${rec.reserved.store})` : ""}${evidenceNote(rec.evidence_attached)}</small>`; }
      else if (r.error) { box.className = "confirm"; box.innerHTML = `<b>Blocked</b><div>${esc(r.error)}</div>`; }
    }
    if (ev.name === "cancel_action") box.className = "confirm hidden";
    if (ev.name === "get_reading_history" && r.asset_id) {
      agentLooked = { asset: r.asset_id, minutes: r.minutes, until: Date.now() + 60000 };
      viewAsset = r.asset_id === focusAsset ? null : viewAsset;
      if ([5, 15, 30].includes(r.minutes)) setTrendWindow(r.minutes); else refreshHistory5().then(renderAssetCard);
      flash($("assetCard")); notifyTab("machine");
    }
  }
  function evidenceNote(e) {
    if (!e) return "";
    const parts = [e.readings && `${e.readings} readings`, e.trend && "the trend", e.sources && `${e.sources} source${e.sources > 1 ? "s" : ""}`,
      e.past_work_orders && `${e.past_work_orders} past work orders`].filter(Boolean);
    return parts.length ? `<br>Evidence for the supervisor: ${parts.join(", ")} and your words.` : "";
  }
  function summarize(name, r) {
    if (name === "get_asset_status") return `${r.name}: ` + Object.entries(r.values).map(([k, v]) => `${k}=${v}`).join(", ") + (r.active_alarms.length ? ` · ${r.active_alarms.length} alarm(s)` : "");
    if (name === "search_knowledge") return (r.results || []).map((x) => x.source).join(", ");
    if (name === "check_spare_stock") return `${r.part_no}: ${r.free} free in ${r.store}`;
    if (name.startsWith("propose")) return `draft ${r.draft_id}`;
    if (name === "confirm_action") return r.record ? `${r.record.id} · verified=${r.verified}` : JSON.stringify(r);
    return JSON.stringify(r).slice(0, 140);
  }

  // ---------- identity: Google sign-in when configured, otherwise a random id kept by this browser ----------
  let idToken = null, deviceId = null;
  try { deviceId = localStorage.getItem("ym_device"); if (!deviceId) { deviceId = crypto.randomUUID(); localStorage.setItem("ym_device", deviceId); } }
  catch (e) { deviceId = crypto.randomUUID(); }
  try { idToken = sessionStorage.getItem("ym_idt"); } catch (e) {}
  function showUser(u) {
    const w = $("who");
    if (u) { w.innerHTML = (u.picture ? `<img src="${esc(u.picture)}" alt="">` : "") + esc(u.name); w.classList.remove("hidden"); $("signOut").classList.remove("hidden"); $("gsiBtn").classList.add("hidden"); }
    else { w.classList.add("hidden"); $("signOut").classList.add("hidden"); if (window.google && google.accounts) $("gsiBtn").classList.remove("hidden"); }
  }
  fetch("/api/config").then((r) => r.json()).then((c) => {
    if (!c.google_client_id) return;
    const sc = document.createElement("script"); sc.src = "https://accounts.google.com/gsi/client"; sc.async = true;
    sc.onload = () => {
      google.accounts.id.initialize({ client_id: c.google_client_id, callback: (resp) => {
        idToken = resp.credential; try { sessionStorage.setItem("ym_idt", idToken); } catch (e) {}
        endSession();
        const p = JSON.parse(atob(idToken.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))); showUser({ name: p.name, picture: p.picture });
        loadConversations().then(() => sys("Signed in. Your conversations now follow you to any device."));
      } });
      google.accounts.id.renderButton($("gsiBtn"), { type: "standard", size: "medium", text: "signin_with" });
      if (!idToken) $("gsiBtn").classList.remove("hidden");
    };
    document.head.appendChild(sc);
  }).catch(() => {});
  $("signOut").onclick = (e) => { e.preventDefault(); idToken = null; try { sessionStorage.removeItem("ym_idt"); } catch (er) {} endSession(); showUser(null); loadConversations().then(() => sys("Signed out.")); };

  // ---------- past conversations: shown on load, listed in History, can be continued or deleted ----------
  const api = (path, extra = {}) => fetch(path, { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ device: deviceId, id_token: idToken || "", ...extra }) }).then((r) => r.ok ? r.json() : Promise.reject(r));
  let historyItems = [], activeConv = null, confirmingDelete = null;
  function setHistoryCount(n) { const c = $("historyCount"); c.textContent = n; c.classList.toggle("hidden", !n); }
  async function refreshHistory() {
    try { const h = await api("/api/conversations"); historyItems = h.items; activeConv = h.active; setHistoryCount(h.items.length); return h; }
    catch (e) { return null; }
  }
  async function loadConversations() {
    const h = await refreshHistory(); if (!h) return null;
    $("historyNote").textContent = `Tap a conversation to open it; talking or typing then continues it. Kept for ${h.keep_days} days` +
      (idToken ? " on your Google account." : " on this browser (sign in to see them on any device).");
    if (h.current) showConversation(h.current, `Continuing your conversation from ${ago(h.current.updated)}`);
    else showConversation(null);
    return h;
  }
  const TRASH = `<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path fill="currentColor" d="M9 3h6l1 2h4v2H4V5h4l1-2Zm-3 6h12l-1 12H7L6 9Zm4 2v8h2v-8h-2Zm4 0v8h2v-8h-2Z"/></svg>`;
  function renderHistoryList() {
    $("historyList").innerHTML = historyItems.length ? historyItems.map((it) => {
      const current = it.id === shownConv, asking = it.id === confirmingDelete;
      return `<div class="hitem ${current ? "current" : ""}" role="listitem" data-id="${esc(it.id)}">
        <button type="button" class="hopen" data-act="open" aria-label="Open: ${esc(it.title || "Conversation")}">
          <span class="row"><b>${esc(it.title || "Conversation")}</b>${current ? `<span class="tag focus">Current</span>` : `<small class="muted">${esc(ago(it.updated))}</small>`}</span>
          ${it.last ? `<small class="muted hlast">${esc(it.last)}</small>` : ""}
          <span class="hmeta">${(it.assets || []).map((id) => `<span class="chip"><span class="dot ${level(plant[id])}"></span>${esc((plant[id] || {}).name || id)}</span>`).join("")}
            ${(it.records || []).map((r) => `<span class="chip rec">${esc(r)}</span>`).join("")}
            <small class="muted">${it.turns} question${it.turns === 1 ? "" : "s"} · started ${esc(when(it.started))}</small></span>
        </button>
        <div class="hactions">${asking
          ? `<span class="confirmdel">Delete this conversation? This can't be undone.</span>
             <button type="button" class="btn danger sm" data-act="delete-yes">Delete</button><button type="button" class="btn sm" data-act="delete-no">Cancel</button>`
          : `<button type="button" class="btn sm ghost-danger" data-act="delete" aria-label="Delete this conversation">${TRASH} Delete</button>`}</div>
      </div>`; }).join("") : `<p class="muted">No conversations yet. They appear here once you have asked something.</p>`;
  }
  function closeHistory() { $("historyPanel").classList.add("hidden"); confirmingDelete = null; }
  $("historyBtn").onclick = async () => {
    if (!$("historyPanel").classList.contains("hidden")) { closeHistory(); return; }
    confirmingDelete = null; $("historyPanel").classList.remove("hidden");
    $("historyList").innerHTML = `<p class="muted">Loading…</p>`;
    await refreshHistory(); renderHistoryList();
  };
  $("historyClose").onclick = closeHistory;
  async function openConversation(id) {
    closeHistory();
    if (id === shownConv) return;
    endSession(); stopMic(); updateState();
    try { const c = await api("/api/conversations/resume", { id }); activeConv = c.id; showConversation(c, `Opened your conversation from ${when(c.started)}`); }
    catch (er) { sys("⚠ Could not open that conversation."); }
    refreshHistory();
  }
  $("historyList").onclick = async (e) => {
    const item = e.target.closest(".hitem"), btn = e.target.closest("[data-act]");
    if (!item || !btn) return;
    const id = item.dataset.id, act = btn.dataset.act;
    if (act === "open") return openConversation(id);
    if (act === "delete") { confirmingDelete = id; renderHistoryList(); return; }
    if (act === "delete-no") { confirmingDelete = null; renderHistoryList(); return; }
    if (act === "delete-yes") {
      try { await api("/api/conversations/delete", { id }); } catch (er) { return; }
      confirmingDelete = null;
      historyItems = historyItems.filter((it) => it.id !== id); setHistoryCount(historyItems.length);
      if (id === shownConv) { endSession(); stopMic(); updateState(); showConversation(null); sys("Conversation deleted. Ask anything to start a new one."); }
      renderHistoryList();
    }
  };
  async function newConversation() {
    closeHistory(); endSession(); stopMic(); updateState();
    await api("/api/memory/forget").catch(() => {});
    showConversation(null); sys("New conversation. The previous one is in History.");
    refreshHistory();
  }
  $("newChat").onclick = newConversation;
  $("historyNew").onclick = newConversation;
  fetch("/api/config").then((r) => r.json()).then((c) => { if (c.tools) renderToolChips(c.tools); }).catch(() => {});
  loadConversations();

  // ---------- audio out (24 kHz PCM16) ----------
  let outCtx = null, answerStart = 0, answerQueued = 0;
  function ensureOut() { if (!outCtx) outCtx = new (window.AudioContext || window.webkitAudioContext)(); if (outCtx.state === "suspended") outCtx.resume(); }
  function playPcm(buf) {
    ensureOut();
    const i16 = new Int16Array(buf), f32 = new Float32Array(i16.length);
    for (let i = 0; i < i16.length; i++) f32[i] = i16[i] / 32768;
    const ab = outCtx.createBuffer(1, f32.length, 24000); ab.copyToChannel(f32, 0);
    const src = outCtx.createBufferSource(); src.buffer = ab; src.connect(outCtx.destination);
    const t = Math.max(outCtx.currentTime + 0.03, playHead);
    if (!playing.length) { answerStart = t; answerQueued = 0; }
    src.start(t); playHead = t + ab.duration; answerQueued += ab.duration;
    playing.push(src); src.onended = () => { playing = playing.filter((s) => s !== src); };
  }
  function isPlaying() { return playing.length > 0; }
  function heardSeconds() { return outCtx ? Math.max(0, Math.min(answerQueued, outCtx.currentTime - answerStart)) : 0; }
  function stopPlayback() { playing.forEach((s) => { try { s.stop(); } catch (e) {} }); playing = []; playHead = 0; }

  // Cut the agent off the moment the technician talks over it. Gemini also detects this, but by then
  // the whole answer may already be queued in the browser, so the browser has to stop it itself.
  let floor = 0.01, loudSince = 0, quietSince = 0, dropAudio = false;
  function bargeIn(source) {
    if (!isPlaying() && source === "local") return;
    const heard = heardSeconds();
    stopPlayback(); dropAudio = true;
    if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "barge_in", heard_s: heard, total_s: answerQueued }));
    bubble("interrupt", "⏸ interrupted, listening"); agentBubble = null; agentTurnOpen = false;
  }
  function onLevel(rms) {
    levelVal = rms;
    const now = performance.now();
    if (!isPlaying()) { floor = 0.95 * floor + 0.05 * Math.min(rms, 0.2); loudSince = 0; noiseSample(rms, now); }
    const thr = Math.max(0.045, floor * 3);
    if (rms > thr) { lastVoiceAt = now; lastActivity = now; awaitingFirstAudio = true; quietSince = 0; if (!loudSince) loudSince = now; }
    else if (!quietSince) quietSince = now;
    if (quietSince && now - quietSince > 150) loudSince = 0;
    if (pttMode) return;  // in push-to-talk the press itself interrupts
    if (isPlaying() && loudSince && now - loudSince > 280) { loudSince = 0; bargeIn("local"); }
  }

  // ---------- audio in: 16 kHz PCM16 ----------
  // The capture context runs at 16 kHz when the browser allows it, so the browser's own resampler
  // (with a proper anti-alias filter) does the conversion. Otherwise the worklet averages blocks of
  // samples before decimating, which removes most of the aliasing that plain sample-dropping adds.
  const WORKLET = `class Cap extends AudioWorkletProcessor{constructor(){super();this.buf=[];this.ratio=sampleRate/16000;this.acc=0;this.sum=0;this.n=0}
  process(inputs){const ch=inputs[0][0];if(!ch)return true;let e=0;
  for(let i=0;i<ch.length;i++){const x=ch[i];e+=x*x;this.sum+=x;this.n++;this.acc+=1;if(this.acc>=this.ratio){this.acc-=this.ratio;let s=this.sum/this.n;this.sum=0;this.n=0;s=Math.max(-1,Math.min(1,s));this.buf.push(s<0?s*0x8000:s*0x7fff)}}
  const rms=Math.sqrt(e/ch.length);
  if(this.buf.length>=640){const out=new Int16Array(this.buf.splice(0,this.buf.length));this.port.postMessage({pcm:out.buffer,rms},[out.buffer])}else{this.port.postMessage({rms})}
  return true}}registerProcessor('cap',Cap);`;

  // ---------- background noise: measured while the agent is quiet, shown as a meter ----------
  // The noise level is the quiet part of the last 3 seconds (20th percentile of the frame levels), so
  // speech does not count as noise. When it stays loud for 5 seconds outside noisy-area mode, the page
  // suggests that mode: plant noise then cannot start or cut off a turn. "Not now" mutes it for 10 minutes.
  const NOISE_LOUD_DB = -38, NOISE_MOD_DB = -45, NOISE_TIP_AFTER_MS = 5000, NOISE_SNOOZE_MS = 10 * 60 * 1000;
  let noiseFrames = [], noiseDb = null, noiseLoudSince = 0, noiseCheckedAt = 0, noiseSnoozedUntil = 0;
  try { noiseSnoozedUntil = +sessionStorage.getItem("ym_noise_snooze") || 0; } catch (e) {}
  function noiseSample(rms, now) {
    noiseFrames.push(rms);
    if (noiseFrames.length > 375) noiseFrames.splice(0, noiseFrames.length - 375);  // ~3 s of 8 ms frames
    if (now - noiseCheckedAt < 500 || noiseFrames.length < 120) return;
    noiseCheckedAt = now;
    const sorted = noiseFrames.slice().sort((a, b) => a - b), q = sorted[Math.floor(sorted.length * 0.2)];
    noiseDb = Math.round(20 * Math.log10(Math.max(q, 1e-5)));
    noiseLoudSince = noiseDb >= NOISE_LOUD_DB ? (noiseLoudSince || now) : 0;
    showNoise();
    if (!pttMode && noiseLoudSince && now - noiseLoudSince > NOISE_TIP_AFTER_MS && Date.now() > noiseSnoozedUntil) $("noiseTip").classList.remove("hidden");
  }
  function showNoise() {
    const el = $("noise");
    if (noiseDb == null) { el.className = "noise"; $("noiseText").textContent = phone.matches ? "Noise: shown when the mic is on" : "Background noise: measured when the mic is on"; return; }
    const lv = noiseDb >= NOISE_LOUD_DB ? "loud" : noiseDb >= NOISE_MOD_DB ? "moderate" : "quiet";
    el.className = "noise " + lv;
    $("noiseText").textContent = `Background noise: ${lv} (${noiseDb} dB)` + (!micStream ? " · last measured" : lv === "loud" && pttMode ? " · noisy-area mode is on" : "");
  }
  function resetNoise() { noiseFrames = []; noiseLoudSince = 0; showNoise(); }
  showNoise();
  $("noiseTipOn").onclick = () => { $("noiseTip").classList.add("hidden"); setPtt(true); sys("Noisy-area mode on: hold the mic button while you speak."); };
  $("noiseTipLater").onclick = () => {
    $("noiseTip").classList.add("hidden"); noiseSnoozedUntil = Date.now() + NOISE_SNOOZE_MS; noiseLoudSince = 0;
    try { sessionStorage.setItem("ym_noise_snooze", String(noiseSnoozedUntil)); } catch (e) {}
  };

  let capCtx = null, sending = false, pttMode = false, pttHeld = false, sessionMode = null;
  try { pttMode = localStorage.getItem("ym_ptt") === "1"; } catch (e) {}
  $("pttMode").checked = pttMode;
  function setPtt(on) {
    pttMode = on; $("pttMode").checked = on;
    try { localStorage.setItem("ym_ptt", on ? "1" : "0"); } catch (e) {}
    if (on) $("noiseTip").classList.add("hidden");
    endSession(); stopMic(); updateState(); showNoise();
  }
  $("pttMode").onchange = () => setPtt($("pttMode").checked);

  // The microphone is held only while the technician is talking. Muting releases it (the browser's
  // recording indicator goes off); the conversation itself stays open. micGen makes a stopMic() that
  // lands while getUserMedia is still pending release that stream too, so quick taps never leave a mic open.
  let micStarting = null, micStartingGen = -1, micGen = 0, pttReleaseTimer = null;
  function startMic() {
    if (micStream) return Promise.resolve();
    if (micStarting && micStartingGen === micGen) return micStarting;  // never reuse a start that was cancelled
    const p = openMic();
    micStarting = p; micStartingGen = micGen;
    const done = () => { if (micStarting === p) micStarting = null; };
    p.then(done, done);
    return p;
  }
  async function openMic() {
    const gen = micGen;
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    if (gen !== micGen) { stream.getTracks().forEach((t) => t.stop()); throw new Error("microphone was turned off"); }
    let ctx;
    try { ctx = new AudioContext({ sampleRate: 16000 }); const t = ctx.createMediaStreamSource(stream); t.disconnect(); }
    catch (e) { try { ctx && ctx.close(); } catch (er) {} ctx = new (window.AudioContext || window.webkitAudioContext)(); }
    const url = URL.createObjectURL(new Blob([WORKLET], { type: "application/javascript" }));
    try { await ctx.audioWorklet.addModule(url); } finally { URL.revokeObjectURL(url); }
    if (gen !== micGen) { stream.getTracks().forEach((t) => t.stop()); try { ctx.close(); } catch (e) {} throw new Error("microphone was turned off"); }
    micStream = stream; capCtx = ctx;
    const srcNode = capCtx.createMediaStreamSource(micStream);
    workletNode = new AudioWorkletNode(capCtx, "cap");
    srcNode.connect(workletNode);
    workletNode.port.onmessage = (e) => {
      onLevel(e.data.rms || 0);
      const live = pttMode ? pttHeld : sending;
      if (e.data.pcm && live && ws && ws.readyState === 1) ws.send(e.data.pcm);
    };
  }
  function stopMic() {
    micGen++; clearTimeout(pttReleaseTimer); micWanted = false;
    sending = false; pttHeld = false; talkBtn.classList.remove("holding");
    micStream && micStream.getTracks().forEach((t) => t.stop()); micStream = null;
    try { capCtx && capCtx.close(); } catch (e) {} capCtx = null; workletNode = null; levelVal = 0;
    resetNoise(); talkBtn.classList.remove("ending");
  }

  // ---------- session: stays open when the mic is muted ----------
  let readyResolve = null;
  function ensureSession(greet = true) {
    const mode = pttMode ? "ptt" : "vad";
    if (ws && ws.readyState <= 1 && sessionMode === mode) return readyPromise;
    if (ws) endSession();
    sessionMode = mode; ensureOut();
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const sock = new WebSocket(`${proto}://${location.host}/ws`); sock.binaryType = "arraybuffer"; ws = sock;
    readyPromise = new Promise((res) => { readyResolve = res; });
    sock.onopen = () => sock.send(JSON.stringify({ type: "hello", device: deviceId, id_token: idToken, mode, greet }));
    sock.onmessage = onMessage;
    sock.onclose = () => {
      if (ws && ws !== sock) return;  // an older session closing late must not tear down the current one
      readyResolve && readyResolve(); ws = null; sessionMode = null;
      stopMic();  // no session, nothing to listen for
      updateState("Session ended. Tap the mic to continue; I remember where we were.");
    };
    return readyPromise;
  }
  let readyPromise = null;
  function endSession() { try { ws && ws.close(); } catch (e) {} ws = null; sessionMode = null; stopPlayback(); }

  function updateState(msg) {
    talkBtn.classList.toggle("live", !pttMode && sending);
    talkBtn.classList.toggle("muted", !pttMode && !!ws && !sending);
    if (msg) { state.textContent = msg; return; }
    if (pttMode) state.textContent = "Hold the mic button while you speak, release when done.";
    else if (sending) state.textContent = "Listening… speak naturally, interrupt any time. Tap to mute.";
    else if (ws) state.textContent = "Mic off. Tap to talk, or type below. The conversation stays open.";
    else state.textContent = "Tap to start. Speak Telugu, Hindi, Tamil, Marathi or English.";
  }

  function onMessage(e) {
    lastActivity = lastServerAt = performance.now();
    if (typeof e.data !== "string") {
      if (dropAudio) return;
      if (awaitingFirstAudio && lastVoiceAt && !agentTurnOpen) {
        const ms = Math.round(performance.now() - lastVoiceAt);
        if (ms < 15000) $("latClient").textContent = ms + " ms";
      }
      awaitingFirstAudio = false; agentTurnOpen = true; userBubble = null;
      playPcm(e.data); return;
    }
    const ev = JSON.parse(e.data);
    switch (ev.type) {
      case "ready": $("modelName").textContent = ev.model; if (ev.user) showUser(ev.user);
        if (!ev.remembered) sys("Connected to " + ev.model);
        if (ev.conversation) { shownConv = ev.conversation.id; activeConv = ev.conversation.id; }
        readyResolve && readyResolve(); updateState(); break;
      case "history":
        // Already on screen (shown on page load or picked from History): keep it, just sync the machine.
        if (ev.id !== shownConv || !convo.querySelector(".msg.user, .msg.agent")) showConversation(ev, "Earlier in this conversation", true);
        else if (ev.asset && ev.asset.id) setFocus(ev.asset.id);
        break;
      case "focus": setFocus(ev.asset.id, { divider: true, from: ev.previous, via: ev.via }); break;
      case "input_transcript":
        dropAudio = false; agentPending = true; closeHistory(); if (phone.matches && document.body.dataset.tab !== "chat") showTab("chat");
        if (!userBubble) { userBubble = bubble("user", ""); agentBubble = null; }
        if (!$("convTitle").textContent) $("convTitle").textContent = "· " + ev.text.slice(0, 70);
        userBubble.textContent += ev.text; convo.scrollTop = 1e9; break;
      case "output_transcript":
        if (dropAudio) break;
        if (!agentBubble) agentBubble = bubble("agent", "");
        agentBubble.textContent += ev.text; convo.scrollTop = 1e9; break;
      case "interrupted": agentPending = false; if (isPlaying()) bargeIn("server"); else { stopPlayback(); agentBubble = null; agentTurnOpen = false; } dropAudio = false; break;
      case "turn_complete": agentPending = false; idleTools(); agentTurnOpen = false; agentBubble = null; userBubble = null; dropAudio = false;
        if (pendingText) { const f = pendingText; pendingText = null; f(); }
        break;
      case "latency": $("latServer").textContent = ev.ms + " ms"; break;
      case "usage": $("tokens").textContent = ev.total_tokens; break;
      case "tool_call": case "tool_result": onTool(ev); break;
      case "error": sys("⚠ " + ev.message); break;
      case "reconnecting": idleTools(); stopPlayback(); agentBubble = null; userBubble = null; sys("↻ " + ev.message); break;
      case "resumed": sys("Reconnected. Conversation and pending drafts kept."); break;
      case "closed": agentPending = false; idleTools(); break;
    }
  }

  // Tap: mute / unmute (the session and its memory stay). Push-to-talk: hold to speak.
  // micWanted flips at once on each tap, so a second tap while the mic is still opening turns it off again.
  // tapSeq lets only the latest tap decide the outcome when taps overlap a slow mic start.
  let micWanted = false, pttPressed = false, tapSeq = 0;
  function muteMic() {
    // Tell Gemini the audio stream paused so it finishes the turn instead of waiting for silence.
    if (sending && ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "audio_end" }));
    stopMic(); updateState();
  }
  talkBtn.onclick = async () => {
    if (pttMode) return;
    const my = ++tapSeq;
    if (micWanted) { muteMic(); return; }
    closeHistory();
    micWanted = true; updateState("Starting the microphone…");
    try {
      await startMic(); await ensureSession();
      if (my !== tapSeq) return;  // a later tap took over
      if (!micWanted) { stopMic(); updateState(); return; }
      if (!ws) { stopMic(); updateState("Could not connect. Please try again."); return; }
      sending = true; lastActivity = performance.now(); updateState();
    } catch (err) {
      if (my !== tapSeq) return;
      if (!micWanted) { updateState(); return; }
      stopMic(); updateState("Mic error: " + err.message + ". You can still type.");
    }
  };
  // Push-to-talk keeps the mic for a few seconds after release, so quick follow-ups don't lose
  // their first syllable to mic start-up, then releases it.
  const PTT_KEEP_MS = 4000;
  function schedulePttRelease() {
    clearTimeout(pttReleaseTimer);
    pttReleaseTimer = setTimeout(() => { if (!pttHeld && !pttPressed) { stopMic(); updateState(); } }, PTT_KEEP_MS);
  }
  const pttDown = async (e) => {
    if (!pttMode) return; e.preventDefault();
    closeHistory();
    pttPressed = true; clearTimeout(pttReleaseTimer);
    try { await startMic(); await ensureSession(); }
    catch (err) { pttPressed = false; updateState("Mic error: " + err.message); return; }
    if (!pttPressed) { schedulePttRelease(); return; }  // released before the mic was ready
    pttHeld = true; talkBtn.classList.add("holding");
    if (isPlaying()) bargeIn("local");
    ws && ws.readyState === 1 && ws.send(JSON.stringify({ type: "ptt", on: true }));
    lastVoiceAt = performance.now(); state.textContent = "Speaking… release when done.";
  };
  const pttUp = () => {
    if (!pttMode) return;
    pttPressed = false;
    if (!pttHeld) return;
    pttHeld = false; talkBtn.classList.remove("holding"); lastVoiceAt = performance.now(); awaitingFirstAudio = true;
    ws && ws.readyState === 1 && ws.send(JSON.stringify({ type: "ptt", on: false })); updateState();
    schedulePttRelease();
  };
  talkBtn.addEventListener("pointerdown", pttDown);
  ["pointerup", "pointerleave", "pointercancel"].forEach((ev) => talkBtn.addEventListener(ev, pttUp));

  $("typeForm").onsubmit = async (e) => {
    e.preventDefault(); const t = $("typeInput").value.trim(); if (!t) return;
    $("typeInput").value = ""; closeHistory(); lastActivity = performance.now();
    try { await ensureSession(false); } catch (err) { updateState("Connection error: " + err.message); return; }
    if (!ws || ws.readyState !== 1) { updateState("Could not connect. Please try again."); return; }
    if (isPlaying()) bargeIn("local");
    ws.send(JSON.stringify({ type: "text", text: t })); awaitingFirstAudio = true; lastVoiceAt = performance.now(); agentPending = true;
  };
  updateState();

  // ---------- turn the mic off after 10 s with no speech ----------
  // Long enough to look at a gauge or think, short enough not to leave a mic open on the floor.
  // The clock only runs while nobody is talking: it is held while the agent speaks, while a tool runs,
  // and while an answer is on its way (up to 20 s without any message from the server).
  // The last 3 seconds are counted down on screen. The conversation itself stays open.
  const SILENCE_MS = 10000, SILENCE_WARN_MS = 3000;
  let lastActivity = 0, lastServerAt = 0, agentPending = false, silenceWarned = false;
  setInterval(() => {
    if (pttMode || !sending || !micWanted) { silenceWarned = false; return; }
    const now = performance.now();
    if (isPlaying() || document.querySelector(".tchip.busy") || (agentPending && now - lastServerAt < 20000)) lastActivity = now;
    const idle = now - lastActivity;
    if (idle >= SILENCE_MS) {
      silenceWarned = false; muteMic();
      updateState(`Mic turned off after ${SILENCE_MS / 1000} s of silence. Tap to talk again; the conversation stays open.`);
    } else if (idle >= SILENCE_MS - SILENCE_WARN_MS) {
      silenceWarned = true; talkBtn.classList.add("ending");
      updateState(`No speech heard. Mic turns off in ${Math.ceil((SILENCE_MS - idle) / 1000)}… (say something to keep it on)`);
    } else if (silenceWarned) { silenceWarned = false; talkBtn.classList.remove("ending"); updateState(); }
  }, 250);

  // Test hook (only with ?debug=1): drive the level, noise and silence logic without a microphone.
  if (/[?&]debug=1/.test(location.search)) window.__ym = {
    onLevel, fakeMic(on) { sending = on; micWanted = on; lastActivity = performance.now(); updateState(); },
    state: () => ({ sending, micWanted, pttMode, noiseDb, agentPending }) };

  // level meter
  const cv = $("level"), g = cv.getContext("2d");
  (function draw() { g.clearRect(0, 0, cv.width, cv.height); const w = Math.min(1, levelVal * 6) * cv.width;
    g.fillStyle = "#EEF2FB"; g.fillRect(0, 12, cv.width, 10); g.fillStyle = levelVal > 0.04 ? "#1E9E6A" : "#9AA3B8"; g.fillRect(0, 12, w, 10); requestAnimationFrame(draw); })();
})();
