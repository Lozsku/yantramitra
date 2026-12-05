// YantraMitra browser client: mic -> 16 kHz PCM16 over WebSocket, 24 kHz PCM16 back to the speaker.
(() => {
  const $ = (id) => document.getElementById(id);
  const talkBtn = $("talkBtn"), state = $("talkState"), convo = $("convo");
  let ws = null, micStream = null, workletNode = null;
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
      const excerpt = (t) => t.split("\n").filter((l) => l.trim() && !l.startsWith("#")).join(" ").slice(0, 180);
      const tag = (s) => [s.type, s.lang && s.lang !== "en" ? s.lang : ""].filter(Boolean).join(" · ");
      $("sources").innerHTML = r.results.map((s) => `<div class="src"><b>${esc(s.source)}</b>${esc(s.title)}${tag(s) ? ` <small>(${esc(tag(s))})</small>` : ""}<br><small>${esc(excerpt(s.text))}…</small></div>`).join("")
        || `<div class="src"><small>Nothing relevant in the plant documents.</small></div>`;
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
        endSession(); sys("Signed in. Your conversation now follows you to any device.");
        const p = JSON.parse(atob(idToken.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))); showUser({ name: p.name, picture: p.picture });
      } });
      google.accounts.id.renderButton($("gsiBtn"), { type: "standard", size: "medium", text: "signin_with" });
      if (!idToken) $("gsiBtn").classList.remove("hidden");
    };
    document.head.appendChild(sc);
  }).catch(() => {});
  $("signOut").onclick = (e) => { e.preventDefault(); idToken = null; try { sessionStorage.removeItem("ym_idt"); } catch (er) {} endSession(); showUser(null); sys("Signed out."); };
  $("newChat").onclick = async (e) => {
    e.preventDefault(); endSession();
    await fetch("/api/memory/forget", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ device: deviceId, id_token: idToken }) }).catch(() => {});
    convo.innerHTML = ""; $("confirmBox").className = "confirm hidden"; $("toolLog").innerHTML = ""; sys("New conversation. Earlier context cleared.");
  };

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
    if (!isPlaying()) { floor = 0.95 * floor + 0.05 * Math.min(rms, 0.2); loudSince = 0; }
    const thr = Math.max(0.045, floor * 3);
    if (rms > thr) { lastVoiceAt = now; awaitingFirstAudio = true; quietSince = 0; if (!loudSince) loudSince = now; }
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

  let capCtx = null, sending = false, pttMode = false, pttHeld = false, sessionMode = null;
  try { pttMode = localStorage.getItem("ym_ptt") === "1"; } catch (e) {}
  $("pttMode").checked = pttMode;
  $("pttMode").onchange = () => { pttMode = $("pttMode").checked; try { localStorage.setItem("ym_ptt", pttMode ? "1" : "0"); } catch (e) {} endSession(); stopMic(); updateState(); };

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
        readyResolve && readyResolve(); updateState(); break;
      case "history": {
        convo.innerHTML = "";
        bubble("sep", "Earlier in this shift");
        ev.lines.forEach(([r, t]) => bubble((r === "user" ? "user" : "agent") + " earlier", t));
        (ev.records || []).forEach((r) => bubble("sys", `${r.id} ${r.status}: ${r.what || ""}`));
        bubble("sep", "Now");
        if (ev.asset && ev.asset.id) { currentAsset = ev.asset.id; refreshAsset(); }
        break;
      }
      case "input_transcript":
        dropAudio = false;
        if (!userBubble) { userBubble = bubble("user", ""); agentBubble = null; }
        userBubble.textContent += ev.text; convo.scrollTop = 1e9; break;
      case "output_transcript":
        if (dropAudio) break;
        if (!agentBubble) agentBubble = bubble("agent", "");
        agentBubble.textContent += ev.text; convo.scrollTop = 1e9; break;
      case "interrupted": if (isPlaying()) bargeIn("server"); else { stopPlayback(); agentBubble = null; agentTurnOpen = false; } dropAudio = false; break;
      case "turn_complete": agentTurnOpen = false; agentBubble = null; userBubble = null; dropAudio = false;
        if (pendingText) { const f = pendingText; pendingText = null; f(); }
        break;
      case "latency": $("latServer").textContent = ev.ms + " ms"; break;
      case "usage": $("tokens").textContent = ev.total_tokens; break;
      case "tool_call": case "tool_result": onTool(ev); break;
      case "error": sys("⚠ " + ev.message); break;
      case "reconnecting": stopPlayback(); agentBubble = null; userBubble = null; sys("↻ " + ev.message); break;
      case "resumed": sys("Reconnected. Conversation and pending drafts kept."); break;
      case "closed": break;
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
    micWanted = true; updateState("Starting the microphone…");
    try {
      await startMic(); await ensureSession();
      if (my !== tapSeq) return;  // a later tap took over
      if (!micWanted) { stopMic(); updateState(); return; }
      if (!ws) { stopMic(); updateState("Could not connect. Please try again."); return; }
      sending = true; updateState();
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
    $("typeInput").value = "";
    try { await ensureSession(false); } catch (err) { updateState("Connection error: " + err.message); return; }
    if (!ws || ws.readyState !== 1) { updateState("Could not connect. Please try again."); return; }
    if (isPlaying()) bargeIn("local");
    ws.send(JSON.stringify({ type: "text", text: t })); awaitingFirstAudio = true; lastVoiceAt = performance.now();
  };
  updateState();

  // level meter
  const cv = $("level"), g = cv.getContext("2d");
  (function draw() { g.clearRect(0, 0, cv.width, cv.height); const w = Math.min(1, levelVal * 6) * cv.width;
    g.fillStyle = "#EEF2FB"; g.fillRect(0, 12, cv.width, 10); g.fillStyle = levelVal > 0.04 ? "#1E9E6A" : "#9AA3B8"; g.fillRect(0, 12, w, 10); requestAnimationFrame(draw); })();
})();
