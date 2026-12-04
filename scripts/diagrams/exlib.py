"""Tiny builder for Excalidraw scenes (schema compatible with @excalidraw/utils 0.1.x)."""
import json
import random

INK = "#1e1e1e"
FILL = {"blue": "#a5d8ff", "green": "#b2f2bb", "yellow": "#ffec99", "red": "#ffc9c9", "violet": "#d0bfff",
        "grey": "#e9ecef", "teal": "#96f2d7", "orange": "#ffd8a8", "white": "#ffffff", "none": "transparent"}
STROKE = {"blue": "#1971c2", "green": "#2f9e44", "red": "#e03131", "violet": "#6741d9", "orange": "#e8590c",
          "teal": "#0c8599", "grey": "#868e96", "ink": INK}
CHAR_W = 0.56   # Virgil average glyph width / font size
LINE_H = 1.25


def text_size(t, fs):
    lines = t.split("\n")
    return max(len(l) for l in lines) * fs * CHAR_W, len(lines) * fs * LINE_H


class Scene:
    def __init__(self, seed=1):
        self.els = []
        self.rnd = random.Random(seed)
        self.n = 0

    def _base(self, typ, x, y, w, h, stroke=INK, fill="none", fill_style="solid", sw=2, style="solid", rough=1, sharp=False):
        self.n += 1
        e = {"id": f"e{self.n}", "type": typ, "x": x, "y": y, "width": w, "height": h, "angle": 0,
             "strokeColor": STROKE.get(stroke, stroke), "backgroundColor": FILL.get(fill, fill), "fillStyle": fill_style,
             "strokeWidth": sw, "strokeStyle": style, "roughness": rough, "opacity": 100, "groupIds": [],
             "strokeSharpness": "sharp" if sharp else "round", "seed": self.rnd.randint(1, 2**31 - 1), "version": 1,
             "versionNonce": self.rnd.randint(1, 2**31 - 1), "isDeleted": False, "boundElements": None,
             "updated": 1, "link": None, "locked": False}
        self.els.append(e)
        return e

    def text(self, x, y, t, fs=20, align="left", color=INK, w=None):
        """x,y is the top-left for left align, the top-centre for center align."""
        tw, th = text_size(t, fs)
        if w:
            tw = w
        left = x - tw / 2 if align == "center" else (x - tw if align == "right" else x)
        e = self._base("text", left, y, tw, th, stroke=color)
        e.update({"text": t, "originalText": t, "fontSize": fs, "fontFamily": 1, "textAlign": align,
                  "verticalAlign": "top", "baseline": int(fs * 0.9 + (t.count("\n")) * fs * LINE_H), "containerId": None})
        return e

    def box(self, x, y, w, h, label="", fill="white", stroke="ink", fs=20, shape="rectangle", style="solid",
            sub=None, sub_fs=16, fill_style="solid", sw=2, title_top=False):
        self._base(shape, x, y, w, h, stroke=stroke, fill=fill, fill_style=fill_style, style=style, sw=sw, sharp=title_top)
        if title_top:
            self.text(x + 20, y + 14, label, fs=fs, color=STROKE.get(stroke, stroke))
            return (x, y, w, h)
        lh = text_size(label, fs)[1] if label else 0
        sh = text_size(sub, sub_fs)[1] + 4 if sub else 0
        ty = y + (h - lh - sh) / 2
        if label:
            self.text(x + w / 2, ty, label, fs=fs, align="center")
        if sub:
            self.text(x + w / 2, ty + lh + 4, sub, fs=sub_fs, align="center", color="#495057")
        return (x, y, w, h)

    def arrow(self, pts, label=None, fs=17, stroke="ink", style="solid", both=False, label_at=None, head="arrow", sw=2,
              label_color="#495057", label_bg=True):
        x0, y0 = pts[0]
        rel = [[px - x0, py - y0] for px, py in pts]
        xs, ys = [p[0] for p in rel], [p[1] for p in rel]
        e = self._base("arrow", x0, y0, max(xs) - min(xs), max(ys) - min(ys), stroke=stroke, style=style, sw=sw, sharp=len(pts) > 2)
        e.update({"points": rel, "lastCommittedPoint": None, "startBinding": None, "endBinding": None,
                  "startArrowhead": "arrow" if both else None, "endArrowhead": head})
        if label:
            if label_at:
                lx, ly = label_at
            else:
                (ax, ay), (bx, by) = pts[len(pts) // 2 - 1], pts[len(pts) // 2]
                lx, ly = (ax + bx) / 2, (ay + by) / 2 - fs * LINE_H - 4
            tw, th = text_size(label, fs)
            if label_bg:
                self._base("rectangle", lx - tw / 2 - 5, ly - 2, tw + 10, th + 4, stroke="#ffffff", fill="#ffffff", rough=0, sw=1)
            self.text(lx, ly, label, fs=fs, align="center", color=label_color)
        return e

    def line(self, pts, stroke="grey", style="dashed", sw=1):
        x0, y0 = pts[0]
        rel = [[px - x0, py - y0] for px, py in pts]
        xs, ys = [p[0] for p in rel], [p[1] for p in rel]
        e = self._base("line", x0, y0, max(xs) - min(xs), max(ys) - min(ys), stroke=stroke, style=style, sw=sw)
        e.update({"points": rel, "lastCommittedPoint": None, "startBinding": None, "endBinding": None,
                  "startArrowhead": None, "endArrowhead": None})
        return e

    def save(self, path):
        with open(path, "w") as f:
            json.dump({"type": "excalidraw", "version": 2, "source": "https://excalidraw.com",
                       "elements": self.els, "appState": {"viewBackgroundColor": "#ffffff", "gridSize": None},
                       "files": {}}, f, indent=1, ensure_ascii=False)


class Seq:
    """Sequence diagram helper."""

    def __init__(self, sc, names, x0=40, gap=200, y0=20, bw=170, fills=None):
        self.sc, self.names = sc, names
        self.xs = [x0 + bw / 2 + i * gap for i in range(len(names))]
        self.y = y0 + 110
        self.y0, self.bw = y0, bw
        for i, n in enumerate(names):
            sc.box(self.xs[i] - bw / 2, y0, bw, 70, n, fill=(fills or ["white"] * len(names))[i], fs=18)

    def msg(self, a, b, label, style="solid", fail=False, step=58):
        xa, xb = self.xs[a], self.xs[b]
        self.y += step
        if a == b:
            tw, th = text_size(label, 16)
            self.sc._base("rectangle", xa - tw / 2 - 12, self.y - th / 2 - 6, tw + 24, th + 12, stroke="grey", fill="#fff9db", sw=1)
            self.sc.text(xa, self.y - th / 2, label, fs=16, align="center")
            return
        self.sc.arrow([(xa + (8 if xb > xa else -8), self.y), (xb - (8 if xb > xa else -8), self.y)], label=label,
                      style="dashed" if fail else style, stroke="red" if fail else "ink", label_color="#e03131" if fail else "#495057")

    def phase(self, label, color="blue"):
        self.y += 46
        x1, x2 = self.xs[0] - self.bw / 2, self.xs[-1] + self.bw / 2
        self.sc._base("rectangle", x1, self.y - 18, x2 - x1, 34, stroke=color, fill={"blue": "#e7f5ff", "green": "#ebfbee", "orange": "#fff4e6", "violet": "#f3f0ff", "red": "#fff5f5"}[color], rough=0, sw=1)
        self.sc.text(x1 + 12, self.y - 13, label, fs=17, color=STROKE[color])
        self.y += 2

    def finish(self):
        end = self.y + 40
        for x in self.xs:
            self.sc.line([(x, self.y0 + 70), (x, end)], stroke="grey", style="dashed")
            # draw lifelines under everything: move them to the front of the list
        lines = [e for e in self.sc.els if e["type"] == "line"]
        others = [e for e in self.sc.els if e["type"] != "line"]
        self.sc.els = lines + others
