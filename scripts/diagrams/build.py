import sys
from exlib import Scene, Seq

OUT = "out/"  # copy results to docs/diagrams/


def architecture():
    s = Scene(11)
    s.text(40, 0, "YantraMitra architecture", fs=30)
    # people
    s.box(30, 130, 220, 100, "Supervisor", fill="yellow", sub="/board in the\ncontrol room")
    s.box(30, 380, 220, 120, "Technician", fill="yellow", sub="browser on a phone\nmic 16 kHz, speaker 24 kHz", sub_fs=14)
    # Cloud Run frame
    s.box(310, 60, 660, 580, "Cloud Run service: yantramitra  (asia-south1)", fill="#f8f9fa", stroke="teal", style="dashed",
          title_top=True, fs=20, sw=2)
    s.box(340, 260, 210, 80, "Text agent", fill="white", sub="/api/chat (typed)")
    s.box(340, 390, 210, 100, "Voice bridge", fill="blue", sub="/ws WebSocket\nlive.py")
    s.box(340, 540, 210, 76, "Usage guard", fill="red", sub="limits + kill switch")
    s.box(600, 390, 160, 100, "ToolBox", fill="violet", sub="tools + confirm\ngate")
    s.box(600, 120, 200, 100, "Maintenance\nREST API", fill="green", sub="/api/cmms", fs=19)
    s.box(790, 300, 160, 74, "Plant readings", fill="white", sub="plant.py", fs=18)
    s.box(790, 420, 160, 90, "Knowledge\nsearch", fill="white", sub="knowledge.py", fs=18)
    # Firestore and Vertex
    s.box(1030, 100, 240, 100, "Firestore", fill="green", sub="work orders, spares,\npermits", shape="ellipse")
    s.box(1010, 250, 290, 390, "Vertex AI", fill="#f3f0ff", stroke="violet", style="dashed", title_top=True)
    s.box(1040, 300, 230, 80, "Gemini Flash", fill="violet", sub="gemini-3.8-flash", fs=19)
    s.box(1040, 410, 230, 80, "Embeddings", fill="violet", sub="gemini-embedding-001", fs=19)
    s.box(1040, 530, 230, 90, "Gemini Live API", fill="violet", sub="gemini-3.8-live\nnative audio", fs=19)
    # arrows
    s.arrow([(252, 440), (338, 440)], "audio +\nevents", both=True, label_at=(295, 455))
    s.arrow([(252, 170), (598, 170)], "poll every 3 s, approve permits", both=True)
    s.arrow([(552, 440), (598, 440)])
    s.arrow([(445, 538), (445, 492)])
    s.arrow([(762, 420), (788, 345)])
    s.arrow([(762, 460), (788, 465)])
    s.arrow([(680, 388), (680, 222)], "HTTP + API key", label_at=(770, 236))
    s.arrow([(802, 160), (1028, 150)], "read / write", both=True)
    s.arrow([(552, 282), (1000, 282), (1000, 340), (1038, 340)])
    s.arrow([(445, 342), (445, 360), (640, 360), (640, 388)], "")
    s.arrow([(952, 465), (1038, 450)], "", style="dashed")
    s.arrow([(552, 475), (570, 475), (570, 575), (1038, 575)], "live audio stream + tool calls", both=True, label_at=(800, 545))
    s.save(OUT + "architecture.excalidraw")


def voice_turn():
    s = Scene(12)
    q = Seq(s, ["Technician", "Browser", "live.py", "Gemini Live", "ToolBox", "Maintenance\nAPI"], gap=205,
            fills=["yellow", "white", "blue", "violet", "violet", "green"])
    q.phase("1. Ask a question", "blue")
    q.msg(0, 1, "taps mic, speaks Telugu")
    q.msg(1, 2, "16 kHz audio frames")
    q.msg(2, 3, "send_realtime_input")
    q.msg(3, 2, "tool call: get_asset_status")
    q.msg(2, 4, "run tool")
    q.msg(4, 2, "6.6 mm/s, 77 C, 1 alarm")
    q.msg(2, 3, "tool response")
    q.msg(3, 1, "spoken answer + transcript + sources")
    q.phase("2. Ask for an action: nothing is written yet", "orange")
    q.msg(0, 1, "\"Work order bana do\"")
    q.msg(3, 2, "propose_work_order")
    q.msg(2, 4, "store draft D-8b4668")
    q.msg(3, 1, "reads the work order back, asks for yes")
    q.phase("3. Spoken yes: execute and verify", "green")
    q.msg(0, 1, "\"Haan, kar do\"")
    q.msg(2, 2, "new technician turn counted")
    q.msg(3, 2, "confirm_action(D-8b4668)")
    q.msg(4, 5, "POST /work-orders")
    q.msg(5, 4, "WO-51878 created")
    q.msg(4, 5, "GET /work-orders/WO-51878")
    q.msg(5, 4, "status OPEN: verified")
    q.msg(3, 1, "\"WO-51878 create chesanu\"")
    q.finish()
    s.save(OUT + "voice_turn.excalidraw")


def confirm_flow():
    s = Scene(13)
    s.text(30, -40, "Confirm, Execute, Verify: enforced in code", fs=28)
    s.box(30, 120, 220, 100, "Technician asks\nfor an action", fill="yellow")
    s.box(320, 120, 220, 100, "Drafted", fill="orange", sub="propose_*: read-back\nspoken, nothing written")
    s.box(640, 120, 220, 100, "Executing", fill="blue", sub="POST to the\nmaintenance API")
    s.box(960, 120, 220, 100, "Verifying", fill="blue", sub="GET the record back")
    s.box(960, 330, 220, 90, "Done", fill="green", sub="agent says the WO number")
    s.box(320, 330, 220, 90, "Cancelled", fill="grey", sub="\"no\" or cancel_action")
    s.box(640, 330, 220, 90, "Refused", fill="red", sub="e.g. 409 out of stock,\nagent says so")
    s.arrow([(252, 170), (318, 170)])
    s.arrow([(542, 160), (638, 160)], "yes, in a new\ntechnician turn", label_at=(610, 66))
    s.arrow([(862, 170), (958, 170)], "created")
    s.arrow([(1070, 222), (1070, 328)], "status OPEN", label_at=(1140, 262))
    s.arrow([(430, 222), (430, 328)])
    s.arrow([(750, 222), (750, 328)])
    # self loop: blocked
    s.arrow([(380, 118), (380, 70), (480, 70), (480, 118)], "same-turn confirm: BLOCKED, ask and wait",
            stroke="red", label_at=(300, 38), label_color="#e03131")
    s.box(30, 470, 1150, 70, "", fill="#f8f9fa", stroke="grey", style="dashed", sw=1)
    s.text(50, 486, "Permits stop at PENDING_APPROVAL: only a supervisor can approve them on the board, never the agent.", fs=18)
    s.save(OUT + "confirm_execute_verify.excalidraw")


def retrieval():
    s = Scene(14)
    s.text(30, 0, "Knowledge search", fs=28)
    s.box(30, 130, 240, 110, "Query from Gemini", fill="violet", sub="\"vibration impeller\nkiln ID fan\"")
    s.box(340, 60, 270, 110, "Keyword score", fill="white", sub="tokens + plant synonyms\n(vib, kampan: vibration)")
    s.box(340, 210, 270, 110, "Embedding score", fill="white", sub="gemini-embedding-001\nmultilingual")
    s.box(680, 130, 230, 110, "Combine", fill="blue", sub="+ boost if the asset\nmatches")
    s.box(980, 120, 270, 130, "Top 3 passages", fill="green", sub="with IDs to cite:\nMAN-IDF-01 §6.3,\nWO-48213, SOP-LOTO-03")
    s.arrow([(272, 170), (338, 115)])
    s.arrow([(272, 200), (338, 265)])
    s.arrow([(612, 115), (678, 170)])
    s.arrow([(612, 265), (678, 200)])
    s.arrow([(912, 185), (978, 185)])
    s.text(340, 340, "Sources: 8 manual sections, SOPs and shift logs + every past work order", fs=16, color="#495057")
    s.save(OUT + "knowledge_search.excalidraw")


def asset_lookup():
    s = Scene(15)
    s.text(30, 0, "Finding the machine in noisy speech", fs=28)
    s.box(110, 70, 340, 80, "Spoken machine name", fill="yellow", sub="\"Ramul Bhaag House fan\"")
    ds = [("Exact asset ID?", "RM2-BHF-01"), ("Alias in the text?", "\"raw mill fan\""), ("Fuzzy match?", "letters only,\nratio >= 0.6")]
    ys = [190, 380, 570]
    s.arrow([(280, 152), (280, 188)])
    for i, (t, sub) in enumerate(ds):
        y = ys[i]
        s.box(110, y, 340, 150, t, shape="diamond", fill="blue", sub=sub, fs=19)
        if i < 2:
            s.arrow([(280, y + 152), (280, ys[i + 1] - 2)], "no", label_at=(310, y + 158))
    s.box(680, 380, 280, 150, "Asset found", fill="green", sub="readings, history,\nwork orders for\nthe right machine")
    s.arrow([(452, 265), (610, 265), (610, 430), (678, 430)], "yes", label_at=(510, 238))
    s.arrow([(452, 455), (678, 455)], "yes", label_at=(510, 428))
    s.arrow([(452, 645), (610, 645), (610, 480), (678, 480)], "yes", label_at=(510, 618))
    s.arrow([(280, 722), (280, 778)], "no", label_at=(310, 734))
    s.box(110, 780, 340, 110, "Ask the technician", fill="orange", sub="tool returns the known machines\nand a hint: ask, never guess", sub_fs=14)
    s.save(OUT + "asset_lookup.excalidraw")


def reconnect():
    s = Scene(16)
    q = Seq(s, ["Browser", "live.py", "Gemini\nsession 1", "Gemini\nsession 2"], gap=250, fills=["white", "blue", "violet", "violet"])
    q.phase("Conversation in progress", "blue")
    q.msg(0, 1, "audio, typed text")
    q.msg(1, 2, "audio, tool responses")
    q.msg(2, 1, "error 1006: abnormal closure", fail=True)
    q.phase("Automatic recovery", "orange")
    q.msg(1, 0, "\"reconnecting\"")
    q.msg(1, 3, "connect, same config")
    q.msg(1, 3, "last 12 lines + open drafts")
    q.msg(1, 0, "\"resumed\"")
    q.phase("Conversation continues", "green")
    q.msg(0, 1, "\"Permit pampinchu\"")
    q.msg(1, 3, "continues with full context")
    q.finish()
    s.save(OUT + "reconnect.excalidraw")


def deployment():
    s = Scene(17)
    s.text(30, 0, "Deployment on Google Cloud", fs=28)
    s.box(20, 60, 1200, 520, "Project yantramitra-516713", fill="#f8f9fa", stroke="teal", style="dashed", title_top=True)
    s.box(60, 130, 280, 90, "Cloud Build", fill="white", sub="gcloud run deploy --source")
    s.box(420, 120, 340, 150, "Cloud Run: yantramitra", fill="blue", sub="asia-south1, min 0, max 1\nconcurrency 20, timeout 3600 s\nsession affinity", fs=19)
    s.box(840, 120, 330, 90, "Service account", fill="white", sub="aiplatform.user, datastore.user")
    s.box(840, 260, 330, 90, "Firestore Native", fill="green", sub="asia-south1", shape="ellipse")
    s.box(60, 380, 240, 100, "Budget", fill="red", sub="INR 5,000, gross cost\nalerts 50, 90, 100%")
    s.box(370, 380, 220, 100, "Pub/Sub", fill="white", sub="budget-alerts")
    s.box(660, 380, 270, 100, "Cloud Function", fill="red", sub="stop-billing\n(gen2)")
    s.box(1300, 160, 250, 130, "Vertex AI", fill="violet", sub="Gemini Live (us)\nFlash (us-central1)\nEmbeddings")
    s.arrow([(342, 175), (418, 175)], "image")
    s.arrow([(762, 165), (838, 165)], "runs as")
    s.arrow([(762, 250), (838, 300)], "data")
    s.arrow([(1172, 165), (1298, 205)], "calls")
    s.arrow([(302, 430), (368, 430)])
    s.arrow([(592, 430), (658, 430)])
    s.arrow([(932, 430), (1000, 430), (1000, 600), (60, 600), (60, 585)], "at 100%: unlink billing, all paid services stop", stroke="red",
            label_at=(530, 610), label_color="#e03131")
    s.save(OUT + "deployment.excalidraw")


def kill_switch():
    s = Scene(18)
    s.text(30, 0, "Budget kill switch", fs=28)
    s.box(30, 90, 230, 100, "Billing reports\ncost", fill="white")
    s.box(320, 60, 260, 160, "cost >= budget?", shape="diamond", fill="blue", fs=19)
    s.box(330, 290, 240, 80, "Alert email only", fill="grey")
    s.box(650, 90, 240, 100, "stop-billing\nfunction", fill="red")
    s.box(960, 90, 260, 100, "Unlink billing\nfrom the project", fill="red")
    s.box(1290, 90, 270, 100, "Paid services stop.\nNothing more is\ncharged.", fill="green", fs=18)
    s.arrow([(262, 140), (318, 140)])
    s.arrow([(450, 222), (450, 288)], "no", label_at=(480, 240))
    s.arrow([(582, 140), (648, 140)], "yes")
    s.arrow([(892, 140), (958, 140)])
    s.arrow([(1222, 140), (1288, 140)])
    s.save(OUT + "kill_switch.excalidraw")


def eval_pipeline():
    s = Scene(19)
    s.text(30, 0, "How the voice test runs", fs=28)
    row1 = [("testset.json", "9 utterances\n5 languages", "white"), ("Cloud TTS", "te, hi, ta, mr,\nen-IN voices", "white"),
            ("Mix with noise", "clean, 5 dB, 0 dB\nnoise before + after", "orange"), ("Stream in real time", "40 ms frames\nfresh Live session", "blue")]
    row2 = [("Gemini Live", "same config, prompt\nand tools as the app", "violet"), ("Record", "heard, tool calls,\nlatency, interruption", "white"),
            ("Judge", "right tool +\nright machine", "yellow"), ("report.md", "results.json", "green")]
    s.box(630, 55, 250, 70, "Plant noise", fill="orange", sub="synthetic or a recording", fs=18)
    s.arrow([(755, 127), (755, 158)])
    x = 30
    for i, (t, sub, f) in enumerate(row1):
        s.box(x, 160, 250, 120, t, fill=f, sub=sub)
        if i:
            s.arrow([(x - 48, 220), (x - 2, 220)])
        x += 300
    s.arrow([(1055, 282), (1055, 320), (155, 320), (155, 358)])
    x = 30
    for i, (t, sub, f) in enumerate(row2):
        s.box(x, 360, 250, 120, t, fill=f, sub=sub)
        if i:
            s.arrow([(x - 48, 420), (x - 2, 420)])
        x += 300
    s.save(OUT + "eval_pipeline.excalidraw")


def bars(name, title, groups, series, ymax, ylabel):
    """Hand-drawn grouped bar chart. series: [(label, fill, values)]"""
    s = Scene(20)
    s.text(30, 0, title, fs=26)
    H, bw, gap = 300, 70, 70
    ox, oy = 110, 70 + H
    n = len(series)
    width = len(groups) * (n * bw + gap) + gap
    s.line([(ox, oy), (ox + width, oy)], stroke="ink", style="solid", sw=2)
    s.line([(ox, oy), (ox, oy - H - 10)], stroke="ink", style="solid", sw=2)
    for v in range(0, ymax + 1, 3 if ymax == 9 else 1):
        yy = oy - H * v / ymax
        s.line([(ox - 8, yy), (ox, yy)], stroke="ink", style="solid", sw=2)
        s.text(ox - 14, yy - 10, str(v), fs=16, align="right")
    for gi, g in enumerate(groups):
        gx = ox + gap + gi * (n * bw + gap)
        for si, (lab, fill, vals) in enumerate(series):
            v = vals[gi]
            h = H * v / ymax
            s._base("rectangle", gx + si * bw, oy - h, bw - 8, h, fill=fill, fill_style="solid", stroke="ink")
            s.text(gx + si * bw + (bw - 8) / 2, oy - h - 28, str(v), fs=20, align="center")
        s.text(gx + (n * bw - 8) / 2, oy + 12, g, fs=18, align="center")
    if n > 1:
        lx = ox + width + 30
        for si, (lab, fill, _) in enumerate(series):
            s._base("rectangle", lx, 90 + si * 40, 26, 26, fill=fill, fill_style="solid", stroke="ink")
            s.text(lx + 38, 92 + si * 40, lab, fs=18)
    s.save(OUT + name + ".excalidraw")


def charts():
    bars("eval_by_noise", "Voice test: runs passed (of 9) by noise level", ["Clean", "5 dB SNR", "0 dB SNR"],
         [("After fix", "blue", [9, 8, 9])], 9, "runs passed")
    bars("eval_before_after", "Before and after the machine-name fix (runs passed of 9)", ["Clean", "5 dB SNR", "0 dB SNR"],
         [("Before", "grey", [7, 9, 7]), ("After", "green", [9, 8, 9])], 9, "runs passed")


if __name__ == "__main__":
    import os
    os.makedirs(OUT, exist_ok=True)
    todo = sys.argv[1:] or ["architecture", "voice_turn", "confirm_flow", "retrieval", "asset_lookup", "reconnect",
                            "deployment", "kill_switch", "eval_pipeline", "charts"]
    for t in todo:
        globals()[t]()
    print("built", todo)
