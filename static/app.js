// YantraMitra browser client: mic -> 16 kHz PCM16 over WebSocket, 24 kHz PCM16 back to the speaker.
(() => {
  const $ = (id) => document.getElementById(id);
  const talkBtn = $("talkBtn"), state = $("talkState"), convo = $("convo");
  let ws = null, ctx = null, micStream = null, workletNode = null, live = false;
  let playHead = 0, playing = [], agentTurnOpen = false, userBubble = null, agentBubble = null;
  let lastVoiceAt = 0, awaitingFirstAudio = false, levelVal = 0, pendingText = null;

  // ---------- asset card ----------
  const LABELS = { vibration_mm_s: "Vibration mm/s", de_bearing_temp_c: "DE bearing °C", nde_bearing_temp_c: "NDE bearing °C",
    motor_current_a: "Motor current A", pressure_bar: "Pressure bar", oil_temp_c: "Oil °C" };
  let currentAsset = "KL2-IDF-01";
  async function refreshAsset() {
    try {
      const r = await fetch(`/api/plant/${currentAsset}`); const a = await r.json();
      $("assetName").textContent = a.name;
      const alarmTags = new Set(a.active_alarms.map((x) => x.tag));
      $("assetMetrics").innerHTML = Object.entries(a.values).map(([k, v]) =>
        `<div class="metric ${alarmTags.has(k) ? "alarm" : ""}"><small>${LABELS[k] || k}</small><b>${v}</b></div>`).join("");
      const al = $("assetAlarm");
      if (a.active_alarms.length) { al.className = "pill bad"; al.textContent = a.active_alarms.map((x) => `${LABELS[x.tag] || x.tag} ${x.level}`).join(", "); }
      else { al.className = "pill ok"; al.textContent = "normal"; }
    } catch (e) {}
  }
  refreshAsset(); setInterval(refreshAsset, 5000);

  // ---------- conversation UI ----------
  function bubble(cls, text) { const d = document.createElement("div"); d.className = "msg " + cls; d.textContent = text; convo.appendChild(d); convo.scrollTop = 1e9; return d; }
  function sys(text) { bubble("sys", text); }
  function toolLog(name, info, ms, ok = true) {
    const d = document.createElement("div"); d.className = "tl" + (ok ? "" : " err");
    d.innerHTML = `<span class="n">${name}</span>${ms != null ? `<span class="ms">${ms} ms</span>` : ""}<div>${info}</div>`;
    $("toolLog").prepend(d);
  }
  function esc(s) { return String(s).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c])); }

  function onTool(ev) {
    if (ev.type === "tool_call") { toolLog(ev.name, esc(JSON.stringify(ev.args)), null); return; }
    const r = ev.result || {}, ok = !r.error;
    toolLog(ev.name + (ok ? " ✓" : " ✗"), esc(ok ? summarize(ev.name, r) : r.error), r._ms, ok);
    if (ev.name === "search_knowledge" && r.results) {
      $("sources").innerHTML = r.results.map((s) => `<div class="src"><b>${esc(s.source)}</b>${esc(s.title)}<br><small>${esc(s.text.slice(0, 180))}…</small></div>`).join("");
    }
    if (ev.name === "get_work_order_history" && r.work_orders) {
      $("sources").insertAdjacentHTML("afterbegin", r.work_orders.slice(0, 2).map((w) => `<div class="src"><b>${w.id}</b>${esc(w.problem)} → ${esc(w.action)}</div>`).join(""));
    }
    if (ev.name === "get_asset_status" && r.asset_id) { currentAsset = r.asset_id; refreshAsset(); }
    const box = $("confirmBox");
    if ((ev.name === "propose_work_order" || ev.name === "propose_permit") && r.draft_id) {
      box.className = "confirm"; box.innerHTML = `<b>Waiting for your "yes"</b><div>${esc(r.read_back)}</div><small class="muted">Draft ${r.draft_id}: nothing has been written yet.</small>`;
    }
    if (ev.name === "confirm_action") {
      if (r.status === "DONE") { const rec = r.record; box.className = "confirm done"; box.innerHTML = `<b>${rec.id} ${rec.status}</b><div>${esc(rec.action || rec.work || "")}</div><small>${r.verified ? "Verified by reading it back from the maintenance API" : ""}${rec.reserved ? ` · reserved ${rec.reserved.qty} × ${rec.reserved.part_no} (${rec.reserved.store})` : ""}</small>`; }
      else if (r.error) { box.className = "confirm"; box.innerHTML = `<b>Blocked</b><div>${esc(r.error)}</div>`; }
    }
    if (ev.name === "cancel_action") box.className = "confirm hidden";
  }
  function summarize(name, r) {
    if (name === "get_asset_status") return `${r.name}: ` + Object.entries(r.values).map(([k, v]) => `${k}=${v}`).join(", ") + (r.active_alarms.length ? ` · ${r.active_alarms.length} alarm(s)` : "");
    if (name === "search_knowledge") return (r.results || []).map((x) => x.source).join(", ");
    if (name === "check_spare_stock") return `${r.part_no}: ${r.free} free in ${r.store}`;
    if (name.startsWith("propose")) return `draft ${r.draft_id}`;
    if (name === "confirm_action") return r.record ? `${r.record.id} · verified=${r.verified}` : JSON.stringify(r);
    return JSON.stringify(r).slice(0, 140);
  }

  // ---------- audio out (24 kHz PCM16) ----------
  function playPcm(buf) {
    if (!ctx) return;
    const i16 = new Int16Array(buf), f32 = new Float32Array(i16.length);
    for (let i = 0; i < i16.length; i++) f32[i] = i16[i] / 32768;
    const ab = ctx.createBuffer(1, f32.length, 24000); ab.copyToChannel(f32, 0);
    const src = ctx.createBufferSource(); src.buffer = ab; src.connect(ctx.destination);
    const t = Math.max(ctx.currentTime + 0.03, playHead); src.start(t); playHead = t + ab.duration;
    playing.push(src); src.onended = () => { playing = playing.filter((s) => s !== src); };
  }
  function stopPlayback() { playing.forEach((s) => { try { s.stop(); } catch (e) {} }); playing = []; playHead = 0; }

  // ---------- audio in ----------
  const WORKLET = `class Cap extends AudioWorkletProcessor{constructor(){super();this.buf=[];this.ratio=sampleRate/16000;this.acc=0}
  process(inputs){const ch=inputs[0][0];if(!ch)return true;let sum=0;
  for(let i=0;i<ch.length;i++){sum+=ch[i]*ch[i];this.acc+=1;if(this.acc>=this.ratio){this.acc-=this.ratio;const s=Math.max(-1,Math.min(1,ch[i]));this.buf.push(s<0?s*0x8000:s*0x7fff)}}
  if(this.buf.length>=640){const out=new Int16Array(this.buf.splice(0,this.buf.length));this.port.postMessage({pcm:out.buffer,rms:Math.sqrt(sum/ch.length)},[out.buffer])}else{this.port.postMessage({rms:Math.sqrt(sum/ch.length)})}
  return true}}registerProcessor('cap',Cap);`;

  function openSocket() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws`); ws.binaryType = "arraybuffer";
    ws.onmessage = onMessage;
    ws.onclose = () => { if (live) stop("Session ended. Tap to talk again."); };
    return new Promise((res) => { ws.onopen = res; });
  }
  async function start(withMic = true) {
    ctx = new (window.AudioContext || window.webkitAudioContext)();
    live = true; state.textContent = "Connecting…";
    if (withMic) {
      micStream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      await ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([WORKLET], { type: "application/javascript" })));
      const srcNode = ctx.createMediaStreamSource(micStream);
      workletNode = new AudioWorkletNode(ctx, "cap");
      srcNode.connect(workletNode);
      workletNode.port.onmessage = (e) => {
        levelVal = e.data.rms || 0;
        if (levelVal > 0.04) { lastVoiceAt = performance.now(); awaitingFirstAudio = true; }
        if (e.data.pcm && ws && ws.readyState === 1) ws.send(e.data.pcm);
      };
      talkBtn.classList.add("live");
    }
    await openSocket();
  }
  function stop(msg) {
    live = false; talkBtn.classList.remove("live");
    try { ws && ws.close(); } catch (e) {}
    micStream && micStream.getTracks().forEach((t) => t.stop()); micStream = null;
    stopPlayback(); try { ctx && ctx.close(); } catch (e) {}
    ws = null; ctx = null; state.textContent = msg || "Stopped. Tap to talk again.";
  }

  function onMessage(e) {
    if (typeof e.data !== "string") {
      if (awaitingFirstAudio && lastVoiceAt && !agentTurnOpen) {
        const ms = Math.round(performance.now() - lastVoiceAt);
        if (ms < 15000) $("latClient").textContent = ms + " ms";
      }
      awaitingFirstAudio = false; agentTurnOpen = true; userBubble = null;
      playPcm(e.data); return;
    }
    const ev = JSON.parse(e.data);
    switch (ev.type) {
      case "ready": state.textContent = micStream ? "Listening… speak naturally, interrupt any time." : "Connected (typing mode). Tap the mic to talk."; $("modelName").textContent = ev.model; sys("Connected to " + ev.model); break;
      case "input_transcript":
        if (!userBubble) { userBubble = bubble("user", ""); agentBubble = null; }
        userBubble.textContent += ev.text; convo.scrollTop = 1e9; break;
      case "output_transcript":
        if (!agentBubble) agentBubble = bubble("agent", "");
        agentBubble.textContent += ev.text; convo.scrollTop = 1e9; break;
      case "interrupted": stopPlayback(); bubble("interrupt", "⏸ interrupted, listening"); agentBubble = null; agentTurnOpen = false; break;
      case "turn_complete": agentTurnOpen = false; agentBubble = null; userBubble = null;
        if (pendingText) { const f = pendingText; pendingText = null; f(); }
        break;
      case "latency": $("latServer").textContent = ev.ms + " ms"; break;
      case "usage": $("tokens").textContent = ev.total_tokens; break;
      case "tool_call": case "tool_result": onTool(ev); break;
      case "error": sys("⚠ " + ev.message); break;
      case "reconnecting": stopPlayback(); agentBubble = null; userBubble = null; sys("↻ " + ev.message); break;
      case "resumed": sys("Reconnected. Conversation and pending drafts kept."); break;
      case "closed": sys("Session closed."); break;
    }
  }

  talkBtn.onclick = () => {
    if (live && micStream) return stop();
    if (live && !micStream) stop();  // switch from typing mode to voice
    start(true).catch((err) => { state.textContent = "Mic error: " + err.message + ". You can still type."; live = false; });
  };
  $("typeForm").onsubmit = (e) => {
    e.preventDefault(); const t = $("typeInput").value.trim(); if (!t) return;
    const send = () => { ws.send(JSON.stringify({ type: "text", text: t })); $("typeInput").value = ""; awaitingFirstAudio = true; lastVoiceAt = performance.now(); };
    if (!ws || ws.readyState !== 1) {
      // Typing works without a microphone: open a session and send once the agent is ready.
      pendingText = send;
      start(false).catch((err) => { state.textContent = "Connection error: " + err.message; live = false; });
      return;
    }
    send();
  };

  // level meter
  const cv = $("level"), g = cv.getContext("2d");
  (function draw() { g.clearRect(0, 0, cv.width, cv.height); const w = Math.min(1, levelVal * 6) * cv.width;
    g.fillStyle = "#EEF2FB"; g.fillRect(0, 12, cv.width, 10); g.fillStyle = levelVal > 0.04 ? "#1E9E6A" : "#9AA3B8"; g.fillRect(0, 12, w, 10); requestAnimationFrame(draw); })();
})();
