"""Floating generation UI over the 3D Viewport, drawn entirely by the add-on.

    ( Scene builder | 3D Model | Image | Video | Asset )      ( model v ) (settings) ( credits )
    ( (reference)  prompt, typed right here                                 ( Generate ) )

Both rows share their left and right edges. Colors follow Artlist's own palette (yellow on near-black).

Above that row a panel opens for the model list, model settings, reference picker and the
asset browser. Nothing here uses Blender's dialogs: text is typed into the bar itself (with
built-in Korean composition, see textinput.py), lists and options are drawn by the add-on.

One draw handler draws everything. Invisible gizmos give hover and click for each element;
a light modal operator runs only while a panel is open or text is being typed, to read the
keyboard, the scroll wheel and clicks outside.
"""
import math
import os
import sys
import time

import bpy

from .textinput import TextField

_draw_handle = None
_keymaps = []
_groups = {}          # region pointer -> gizmo group, to read hover state while drawing
last_click = ""       # most recent element clicked (for tests and debugging)
SLOTS = 72            # click targets available to panel rows and chips

STATE = {"panel": None, "region": 0, "scroll": 0, "edit": None, "field": None, "filter": "",
         "session": False, "korean": False, "hits": {}, "tab_seen": None, "tab_slide": None}

# tab widths give every label the same padding (icon 13 + gap 8 + label + 16 on each side)
TABS = (("tab:SCENE", "Scene builder", 130, "scene"), ("tab:MODEL3D", "3D Model", 108, "cube"),
        ("tab:IMAGE", "Image", 90, "image"), ("tab:VIDEO", "Video", 86, "video"), ("tab:ASSET", "Asset", 84, "folder"))
CHIPS = (("model", 166), ("settings", 34), ("account", 150))
BAR_W, MODEL_MIN, MODEL_MAX = 880, 110, 240  # the row of tabs and chips spans exactly the bar's width
TAB_SLIDE = 0.16      # seconds the active-tab pill takes to slide to a new tab
KEYS = tuple(t[0] for t in TABS) + tuple(k for k, _ in CHIPS) + ("ref", "prompt", "ime", "discard", "action")
TIPS = {
    "tab:SCENE": "Describe a scene and let Claude build it here as editable geometry",
    "tab:MODEL3D": "Generate a textured 3D model", "tab:IMAGE": "Generate or restyle an image",
    "tab:VIDEO": "Generate a video, optionally from a start frame",
    "tab:ASSET": "Browse what you generated and place it in the scene",
    "model": "Choose the model", "settings": "Model settings, result placement and cost",
    "account": "Connect to Artlist and refresh the remaining credits",
    "discard": "Do not run the generation that is waiting for approval",
    "ref": "Choose a reference: viewport, render or an image", "prompt": "Type the prompt here",
    "ime": "Switch between Korean and English typing (Shift+Space)",
    "action": "Run (uses credits), or cancel the running request",
}
GENERATE_TABS = ("IMAGE", "VIDEO", "MODEL3D")
SCENE_MODELS = (("haiku", "Haiku - fastest"), ("sonnet", "Sonnet - balanced"), ("opus", "Opus - most capable"))


def _addon():
    return sys.modules[__package__]


def _bar_enabled(context):
    try:
        return bool(_addon()._prefs(context).show_bar) and hasattr(context.scene, "artlist")
    except Exception:
        return False


def layout(region_width, ui, pending=False, tab="IMAGE", editing=False):
    """Rectangles (x, y, w, h) of the fixed elements in region pixels, or None if the region is too narrow.

    The prompt bar and the row above it share their left and right edges: tabs sit on the left,
    chips on the right, and the model chip stretches to fill what is left between them.
    """
    if region_width < 440 * ui:
        return None
    bar_w = round(min(region_width - 32 * ui, BAR_W * ui))
    bar_h, pad = 60 * ui, 8 * ui
    x0, y0 = round((region_width - bar_w) / 2), 30 * ui
    r = {"bar": (x0, y0, bar_w, bar_h)}
    ref = bar_h - 2 * pad  # a circle, concentric with the bar's round end
    r["ref"] = (x0 + pad, y0 + pad, ref, ref)
    act_w, act_h = 132 * ui, bar_h - 2 * pad
    r["action"] = (x0 + bar_w - pad - act_w, y0 + pad, act_w, act_h)
    px = x0 + pad + ref + pad
    pw = r["action"][0] - pad - px
    if pending:  # the way out sits right next to Approve
        r["discard"] = (r["action"][0] - pad - 88 * ui, y0 + pad, 88 * ui, act_h)
        pw -= 88 * ui + pad
    if editing:  # room for the Korean / English switch
        ime_w = 38 * ui
        r["ime"] = (px + pw - ime_w, y0 + (bar_h - 26 * ui) / 2, ime_w, 26 * ui)
        pw -= ime_w + pad
    r["prompt"] = (px, y0, pw, bar_h)

    # row above the bar: a segmented control for the tabs, then stand-alone chips
    gap, inset, row_h = 8 * ui, 4 * ui, 34 * ui
    chips = [k for k, _ in CHIPS if k == "account" or tab != "ASSET"]
    widths = dict(CHIPS, model=MODEL_MIN)
    tab_ws = [t[2] for t in TABS]

    def needed():
        return sum(tab_ws) * ui + 2 * inset + sum(gap + widths[k] * ui for k in chips)
    if needed() > bar_w:
        chips.remove("account")
    if needed() > bar_w:
        tab_ws = [44] * len(TABS)  # icons only
        r["compact"] = True
    if needed() > bar_w and "model" in chips:
        chips.remove("model")
    ry = y0 + bar_h + 10 * ui
    tabs_w = sum(tab_ws) * ui + 2 * inset
    r["tabs"] = (x0, ry, tabs_w, row_h)
    tx = x0 + inset
    for t, w in zip(TABS, tab_ws):
        r[t[0]] = (tx, ry + inset, w * ui, row_h - 2 * inset)
        tx += w * ui
    x = x0 + bar_w
    for key in reversed(chips):  # right to left; the model chip is the leftmost and takes the slack
        w = widths[key] * ui
        if key == "model":
            w = min(MODEL_MAX * ui, x - (x0 + tabs_w + gap))
        r[key] = (x - w, ry, w, row_h)
        x -= w + gap
    r["row_top"] = ry + row_h
    return r


def model_label(p):
    addon = _addon()
    if p.bar_tab == "SCENE":
        return "Claude " + addon._prefs().scene_model
    gid = p.group_id()
    if not gid:
        return "Auto model"
    for groups in addon._state["models"].values():
        for g in groups:
            if g["id"] == gid:
                return g["label"]
    return "Model"


def reference_label(p):
    if p.source == "IMAGE":
        return p.source_image.name if p.source_image else "Pick image"
    if p.source == "FILE":
        return os.path.basename(p.source_file) or "Pick file"
    return {"NONE": "", "VIEWPORT": "View", "RENDER": "Render"}[p.source]


def account_label(p):
    """(text, connected) for the account chip."""
    if not p.account:
        return "Connect", False
    return p.account.split(": ", 1)[-1], True


def bar_texts(p, busy, pending):
    """(prompt line, is placeholder, status line, action label) for the current state."""
    tab = p.bar_tab
    if tab == "ASSET":
        prompt, placeholder = "Pick an asset above to place it in the scene", True
    elif p.prompt:
        prompt, placeholder = p.prompt, False
    else:
        prompt, placeholder = ("Describe the scene to build..." if tab == "SCENE"
                               else "Describe what you want to create..."), True
    if pending:
        action = "Approve"
    elif busy:
        action = "Cancel"
    else:
        action = {"SCENE": "Build", "ASSET": "Refresh"}.get(tab, "Generate")
    status = p.status
    if p.cost and not busy and not pending and tab in GENERATE_TABS:
        status = ("%s   |   Cost: %s" % (status, p.cost)) if status else "Cost: %s" % p.cost
    return prompt, placeholder, status, action


def text_width(text, size):
    """Width of `text` in pixels (an estimate when no font system is available, as in tests)."""
    try:
        import blf
        blf.size(0, size)
        return blf.dimensions(0, text)[0]
    except Exception:
        return len(text) * size * 0.55


# ---- panel content ----------------------------------------------------------

def panel_rows(context):
    """Rows of the open panel. Each row is a dict; `action` makes it clickable."""
    addon = _addon()
    p = context.scene.artlist
    busy = addon._state["busy"]
    panel = STATE["panel"]
    rows = []

    def title(text):
        rows.append({"kind": "title", "text": text})

    def row(label, action, right="", checked=None, image=None, icon=None):
        rows.append({"kind": "row", "label": label, "action": action, "right": right,
                     "checked": checked, "image": image, "icon": icon})

    def note(text):
        rows.append({"kind": "note", "text": text})

    if panel == "model":
        if p.bar_tab == "SCENE":
            title("Scene builder model")
            current = addon._prefs(context).scene_model
            for name, label in SCENE_MODELS:
                row(label, ("scene_model", name), checked=current == name)
            note("Scene builder uses Claude Code on this computer, not Artlist credits.")
            return rows
        kind = addon.MODE_KIND[p.mode]
        groups = addon._state["models"].get((kind, p.source != "NONE"))
        title("Model")
        rows.append({"kind": "field", "label": "Search", "edit": "filter", "text": STATE["filter"],
                     "placeholder": "type to filter"})
        gid = p.group_id()
        row("Auto (Artlist default)", ("model", 0), checked=gid == 0)
        if groups is None:
            if busy:
                note("Loading models from Artlist...")
            else:
                row("Load the model list from Artlist", ("op", "refresh_models"), icon="refresh")
        else:
            needle = STATE["filter"].strip().lower()
            for g in groups:
                if needle in g["label"].lower():
                    row(g["label"], ("model", g["id"]), checked=gid == g["id"])
            row("Reload the model list", ("op", "refresh_models"), icon="refresh")
    elif panel == "settings":
        if p.bar_tab == "SCENE":
            title("Scene builder")
            note("Claude builds an editable blockout from primitives in a new collection.")
            note("Existing objects are left alone. Needs the Claude Code CLI.")
            return rows
        title("Settings - " + model_label(p))
        for i, s in enumerate(p.settings):
            if s.options_json:
                import json
                options = json.loads(s.options_json)
                current = int(s.choice) if s.choice.isdigit() else 0
                rows.append({"kind": "chips", "label": s.label,
                             "chips": [(str(label), ("opt", i, j), j == current) for j, (_v, label) in enumerate(options)]})
            else:
                rows.append({"kind": "field", "label": s.label, "edit": "setting:%d" % i, "text": s.value,
                             "placeholder": "default"})
        if not len(p.settings):
            if not p.group_id():
                note("Auto uses Artlist's default settings. Pick a model to change them.")
            elif busy:
                note("Loading settings...")
            else:
                row("Load this model's settings", ("op", "load_settings"), icon="refresh")
        title("Result")
        if p.mode == "IMAGE":
            row("Add as a plane at the 3D cursor", ("toggle", "image_as_plane"), checked=p.image_as_plane)
            row("Apply to the active object", ("toggle", "image_to_active"), checked=p.image_to_active)
        elif p.mode == "VIDEO":
            row("Add to the Sequencer", ("toggle", "video_to_sequencer"), checked=p.video_to_sequencer)
            row("Add as a plane at the 3D cursor", ("toggle", "video_as_plane"), checked=p.video_as_plane)
        else:
            note("The model is placed at the 3D cursor.")
        row("Check cost", ("op", "quote"), right=p.cost, icon="info")
    elif panel == "ref":
        title("Reference")
        for source, label in (("NONE", "No reference (text only)"), ("VIEWPORT", "Viewport as it looks now"),
                              ("RENDER", "Render from the scene camera")):
            row(label, ("source", source), checked=p.source == source)
        row("Image file...", ("op", "pick_reference"), icon="folder")
        for image in [i for i in bpy.data.images if i.type == "IMAGE" and i.size[0] and not i.name.startswith(".")][:12]:
            row(image.name, ("refimg", image.name), checked=p.source == "IMAGE" and p.source_image == image,
                image=image.name)
    elif panel == "asset":
        title("This file")
        if not len(p.history):
            note("Nothing generated in this file yet.")
        for i in range(len(p.history) - 1, max(-1, len(p.history) - 9), -1):
            item = p.history[i]
            row(item.prompt or os.path.basename(item.path), ("hist", i),
                right={"image": "Image", "video": "Video", "model3d": "3D"}.get(item.kind, ""), icon="import")
        title("Artlist library")
        library = addon._state.get("library")
        if library is None:
            if busy:
                note("Loading your Artlist generations...")
            else:
                row("Load my Artlist generations", ("op", "fetch_library"), icon="refresh")
        else:
            if not library:
                note("No generations found on Artlist.")
            for i, item in enumerate(library):
                row(item["label"], ("lib", i), right=item["right"], image=item.get("image"), icon="import")
            row("Refresh", ("op", "fetch_library"), icon="refresh")
    return rows


def panel_layout(r, ui, rows):
    """Place the panel above the row. Returns (panel rect, [(row, rect)], [(rect, action)], max scroll)."""
    x, w = r["bar"][0], r["bar"][2]
    pad, visible_max = 8 * ui, 10
    heights = {"title": 28 * ui, "row": 34 * ui, "note": 26 * ui, "field": 36 * ui}
    placed = []
    for row in rows:
        if row["kind"] == "chips":  # wrap chips into lines
            lines, line, used = [], [], 0.0
            room = w - 2 * pad - 150 * ui
            for chip in row["chips"]:
                cw = text_width(chip[0], 11 * ui) + 20 * ui
                if line and used + cw > room:
                    lines.append(line)
                    line, used = [], 0.0
                line.append((chip, cw))
                used += cw + 6 * ui
            lines.append(line)
            row = dict(row, lines=lines)
            placed.append((row, 6 * ui + len(lines) * 30 * ui))
        else:
            placed.append((row, heights[row["kind"]]))
    max_scroll = max(0, len(placed) - visible_max)
    STATE["scroll"] = max(0, min(STATE["scroll"], max_scroll))
    shown = placed[STATE["scroll"]:STATE["scroll"] + visible_max]
    height = sum(h for _, h in shown) + 2 * pad
    panel = (x, r["row_top"] + 10 * ui, w, height)
    out, hits = [], []
    y = panel[1] + height - pad
    for row, h in shown:
        y -= h
        rect = (x + pad, y, w - 2 * pad, h)
        out.append((row, rect))
        if row["kind"] == "row" and row.get("action"):
            hits.append((rect, row["action"]))
        elif row["kind"] == "field":
            hits.append(((rect[0] + 150 * ui, y + 4 * ui, rect[2] - 150 * ui, h - 8 * ui), ("edit", row["edit"])))
        elif row["kind"] == "chips":
            cy = y + h - 3 * ui
            for line in row["lines"]:
                cy -= 30 * ui
                cx = rect[0] + 150 * ui
                for (text, action, active), cw in line:
                    crect = (cx, cy + 3 * ui, cw, 24 * ui)
                    hits.append((crect, action))
                    cx += cw + 6 * ui
    return panel, out, hits, max_scroll


def compose(context, region):
    """Everything needed to draw and hit-test the UI in one region."""
    addon = _addon()
    p = context.scene.artlist
    ui = context.preferences.system.ui_scale
    here = STATE["region"] == region.as_pointer()
    editing = STATE["edit"] == "prompt" and here
    r = layout(region.width, ui, bool(addon._state["pending"]), p.bar_tab, editing)
    if r is None:
        return None
    out = {"r": r, "ui": ui, "panel": None, "rows": [], "hits": [], "max_scroll": 0}
    if STATE["panel"] and here:
        rows = panel_rows(context)
        out["panel"], out["rows"], out["hits"], out["max_scroll"] = panel_layout(r, ui, rows)
    return out


# ---- drawing (built-in shaders only, so it works on every GPU backend) -------

def _draw_batch(shader_name, kind, attrs, color=None, line_width=None):
    import gpu
    from gpu_extras.batch import batch_for_shader
    shader = gpu.shader.from_builtin(shader_name)
    batch = batch_for_shader(shader, kind, attrs)
    gpu.state.blend_set("ALPHA")  # text drawing switches blending off again, so set it per shape
    shader.bind()
    if color is not None:
        shader.uniform_float("color", color)
    if line_width is not None:
        shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        shader.uniform_float("lineWidth", line_width)
    batch.draw(shader)


def _shade(points, top, bottom):
    """Per-point colors for a vertical gradient from `top` to `bottom`."""
    if bottom is None:
        return [top] * len(points)
    ys = [p[1] for p in points]
    lo, span = min(ys), (max(ys) - min(ys)) or 1.0
    return [tuple(bottom[i] + (top[i] - bottom[i]) * ((y - lo) / span) for i in range(4)) for y in ys]


def _poly(points, color, bottom=None):
    """A filled convex polygon, optionally with a vertical gradient."""
    if bottom is None:
        _draw_batch("UNIFORM_COLOR", "TRI_FAN", {"pos": points}, color)
    else:
        _draw_batch("SMOOTH_COLOR", "TRI_FAN", {"pos": points, "color": _shade(points, color, bottom)})


def _strip(a, b, colors_a, colors_b):
    """A closed band between two outlines with the same point count."""
    pos, col = [], []
    for i in list(range(len(a))) + [0]:
        pos += [a[i], b[i]]
        col += [colors_a[i], colors_b[i]]
    _draw_batch("SMOOTH_COLOR", "TRI_STRIP", {"pos": pos, "color": col})


def _line(points, width, color, closed=False):
    """An anti-aliased polyline."""
    pts = list(points) + ([points[0]] if closed else [])
    _draw_batch("POLYLINE_UNIFORM_COLOR", "LINE_STRIP", {"pos": pts}, color, width)


def _corners(rect, radius):
    x, y, w, h = rect
    return ((x + w - radius, y + h - radius, 0), (x + radius, y + h - radius, 90),
            (x + radius, y + radius, 180), (x + w - radius, y + radius, 270))


def _outline(rect, radius, grow=0.0):
    """Points around a rounded rectangle; `grow` offsets the outline outward (negative: inward)."""
    radius = max(0.0, min(radius, rect[2] / 2, rect[3] / 2))
    arc = max(0.0, radius + grow)
    pts = []
    for cx, cy, start in _corners(rect, radius):
        for i in range(9):
            a = math.radians(start + i * 11.25)
            pts.append((cx + arc * math.cos(a), cy + arc * math.sin(a)))
    return pts


def _circle(cx, cy, radius, start=0.0, sweep=360.0, steps=24):
    return [(cx + radius * math.cos(math.radians(start + sweep * i / steps)),
             cy + radius * math.sin(math.radians(start + sweep * i / steps))) for i in range(steps + 1)]


def _over(top, bottom):
    a = top[3] + bottom[3] * (1 - top[3])
    if a <= 0:
        return (0.0, 0.0, 0.0, 0.0)
    return tuple((top[i] * top[3] + bottom[i] * bottom[3] * (1 - top[3])) / a for i in range(3)) + (a,)


def _clear(color):
    return tuple(color[:3]) + (0.0,)


def _rrect(rect, radius, color, line=None, line_width=0.0, bottom=None, line_bottom=None):
    """Rounded rectangle with a soft edge. `bottom` / `line_bottom` turn fill / border into vertical gradients."""
    outer = _outline(rect, radius)
    fills = _shade(outer, color, bottom)
    edges = fills
    if line is not None and line_width > 0:
        lines = _shade(outer, line, line_bottom)
        edges = [_over(l, f) if f[3] > 0 else l for l, f in zip(lines, fills)]
        inner = _outline(rect, radius, -line_width)
        _strip(outer, inner, edges, edges)
        if color[3] > 0:
            _poly(inner, color, bottom)
    elif color[3] > 0:
        _poly(outer, color, bottom)
    _strip(outer, _outline(rect, radius, 1.0), edges, [_clear(e) for e in edges])


def _glow(rect, radius, color, spread, offset_y=0.0, fill=True):
    """A soft halo (or, in black and shifted down, a drop shadow) around a rounded rectangle.

    The falloff is eased over a few rings, so the edge fades out instead of ending in a visible line.
    """
    shifted = (rect[0], rect[1] + offset_y, rect[2], rect[3])
    ring = _outline(shifted, radius)
    if fill:
        _poly(ring, color)
    shade = color
    for t in (0.2, 0.42, 0.68, 1.0):
        nxt = _outline(shifted, radius, spread * t)
        fade = tuple(color[:3]) + (color[3] * (1.0 - t) ** 2,)
        _strip(ring, nxt, [shade] * len(ring), [fade] * len(ring))
        ring, shade = nxt, fade


def _shadow(rect, radius, ui, lift=1.0):
    """Elevation: a wide soft shadow below plus a tight one that anchors the shape."""
    _glow(rect, radius, (0, 0, 0, 0.20), 22 * ui * lift, -7 * ui * lift)
    _glow(rect, radius, (0, 0, 0, 0.22), 4 * ui, -1 * ui)


def _corner_mask(rect, radius, color):
    """Cover the four corners outside a rounded rectangle, to round off something drawn square."""
    x, y, w, h = rect
    square = ((x + w, y + h), (x, y + h), (x, y), (x + w, y))
    for (px, py), (cx, cy, start) in zip(square, _corners(rect, radius)):
        _poly([(px, py)] + _circle(cx, cy, radius, start, 90, 14), color)


def _spark(cx, cy, r, color):
    """Two four-pointed sparkles with curved, concave sides."""
    for ox, oy, rr in ((-r * 0.14, -r * 0.1, r), (r * 0.82, r * 0.74, r * 0.4)):
        pts = [(cx + ox, cy + oy)]
        for i in range(33):
            a = math.radians(i * 11.25)
            c, n = math.cos(a), math.sin(a)
            pts.append((cx + ox + rr * math.copysign(abs(c) ** 3.4, c), cy + oy + rr * math.copysign(abs(n) ** 3.4, n)))
        _poly(pts, color)


def _grid(cx, cy, s, ui):
    """Snap an icon to the pixel grid so that its straight strokes stay sharp. Returns (cx, cy, s, line width)."""
    lw = max(1.0, round(1.5 * ui))
    half = 0.5 if int(lw) % 2 else 0.0  # odd widths are sharp when centred on a pixel, even ones between two
    return math.floor(cx) + half, math.floor(cy) + half, max(1.0, math.floor(s + 0.5)), lw


def _icon(name, cx, cy, s, color, ui):
    """Small line icons drawn in a box of half-size `s` around (cx, cy)."""
    cx, cy, s, lw = _grid(cx, cy, s, ui)

    def at(pts):
        return [(cx + round(x * s), cy + round(y * s)) for x, y in pts]
    if name == "image":
        v = round(s * 0.8)
        _line(_outline((cx - s, cy - v, 2 * s, 2 * v), 0.3 * s), lw, color, True)
        _line([(cx + x * s, cy + y * s) for x, y in ((-0.72, -0.42), (-0.25, 0.08), (0.08, -0.22), (0.38, 0.05), (0.76, -0.38))], lw, color)
        _poly(_circle(cx + 0.42 * s, cy + 0.36 * s, 0.16 * s, steps=12), color)
    elif name == "video":
        v = round(s * 0.8)
        _line(_outline((cx - s, cy - v, 2 * s, 2 * v), 0.35 * s), lw, color, True)
        _poly([(cx + x * s, cy + y * s) for x, y in ((-0.28, -0.42), (0.5, 0.0), (-0.28, 0.42))], color)
    elif name == "cube":
        hexagon = [(cx + s * math.cos(math.radians(90 + 60 * i)), cy + s * math.sin(math.radians(90 + 60 * i))) for i in range(6)]
        _line(hexagon, lw, color, True)
        _line([hexagon[1], (cx, cy), hexagon[5]], lw, color)
        _line([(cx, cy), hexagon[3]], lw, color)
    elif name == "clock":
        _line(_circle(cx, cy, s * 0.95), lw, color)
        _line(at([(0, 0.52), (0, 0), (0.38, -0.22)]), lw, color)
    elif name == "chevron":
        _line([(cx - 0.7 * s, cy + 0.35 * s), (cx, cy - 0.35 * s), (cx + 0.7 * s, cy + 0.35 * s)], lw, color)
    elif name == "plus":
        _line(at([(-1, 0), (1, 0)]), lw, color)
        _line(at([(0, -1), (0, 1)]), lw, color)
    elif name == "spinner":
        _line(_circle(cx, cy, s, -(time.time() * 300) % 360, 270, 20), 2.0 * ui, color)


def _fit(text, size, max_width):
    import blf
    blf.size(0, size)
    if blf.dimensions(0, text)[0] <= max_width:
        return text
    while len(text) > 1 and blf.dimensions(0, text + "...")[0] > max_width:
        text = text[:-1]
    return text.rstrip() + "..."


def _text(text, x, cy, size, color, max_width=None, align="LEFT"):
    """Draw one line vertically centred on cy; x is the left edge, centre or right edge per `align`."""
    import blf
    if max_width is not None:
        text = _fit(text, size, max_width)
    blf.size(0, size)
    width = blf.dimensions(0, text)[0]
    if align == "CENTER":
        x -= width / 2
    elif align == "RIGHT":
        x -= width
    blf.color(0, *color)
    blf.position(0, round(x), round(cy - size * 0.36), 0)
    blf.draw(0, text)
    return width


def _thumbnail(image, rect):
    import gpu
    from gpu_extras.batch import batch_for_shader
    w, h = image.size
    if not w or not h:
        return False
    u, v = (0.5 - h / (2 * w), 0.0) if w >= h else (0.0, 0.5 - w / (2 * h))  # centre crop to a square
    x, y, rw, rh = rect
    shader = gpu.shader.from_builtin("IMAGE")
    batch = batch_for_shader(shader, "TRI_FAN", {
        "pos": [(x, y), (x + rw, y), (x + rw, y + rh), (x, y + rh)],
        "texCoord": [(u, v), (1 - u, v), (1 - u, 1 - v), (u, 1 - v)]})
    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_sampler("image", gpu.texture.from_image(image))
    batch.draw(shader)
    return True


def _hover(region):
    group = _groups.get(region.as_pointer())
    if group is None:
        return None
    try:
        for key, gz in group.hits.items():
            if gz.is_highlight:
                return key
    except ReferenceError:
        _groups.pop(region.as_pointer(), None)
    return None


# Artlist's own palette: yellow #FFDA2A on near-black #171717, white text with grey steps #C7C7C7 and #898989
WHITE = (1.0, 1.0, 1.0)
PANEL = (0.09, 0.09, 0.09, 0.96)
INK = (0.09, 0.09, 0.09, 1.0)       # text and icons on the accent color
WARN = (1.0, 0.50, 0.36, 1.0)
OK = (0.42, 0.86, 0.56, 1.0)


def _icon_ext(name, cx, cy, s, color, ui):
    if name not in ("scene", "folder", "sliders", "check", "refresh", "import", "info"):
        return _icon(name, cx, cy, s, color, ui)
    cx, cy, s, lw = _grid(cx, cy, s, ui)

    def at(pts):
        return [(cx + round(x * s), cy + round(y * s)) for x, y in pts]

    def free(pts):  # diagonal strokes keep their exact shape
        return [(cx + x * s, cy + y * s) for x, y in pts]
    if name == "scene":
        _line(at([(-0.95, -0.7), (-0.95, 0.15), (-0.1, 0.15), (-0.1, -0.7)]), lw, color, True)
        _line(at([(0.1, -0.7), (0.1, 0.75), (0.95, 0.75), (0.95, -0.7)]), lw, color, True)
    elif name == "folder":
        _line(at([(-1, -0.7), (1, -0.7), (1, 0.42), (0.05, 0.42), (-0.2, 0.75), (-1, 0.75)]), lw, color, True)
    elif name == "sliders":
        for y, kx in ((0.45, 0.35), (-0.45, -0.35)):
            _line(at([(-1, y), (1, y)]), lw, color)
            _poly(_circle(cx + kx * s, cy + round(y * s), 0.32 * s, steps=14), color)
    elif name == "check":
        _line(free([(-0.75, 0.0), (-0.2, -0.55), (0.8, 0.6)]), 1.8 * ui, color)
    elif name == "refresh":
        _line(_circle(cx, cy, s * 0.85, 60, 290, 18), lw, color)
        _poly(free([(0.2, 1.0), (0.95, 0.75), (0.35, 0.3)]), color)
    elif name == "import":
        _line(at([(0, 0.85), (0, -0.2)]), lw, color)
        _line(free([(-0.45, 0.2), (0, -0.25), (0.45, 0.2)]), lw, color)
        _line(at([(-0.85, -0.3), (-0.85, -0.8), (0.85, -0.8), (0.85, -0.3)]), lw, color)
    elif name == "info":
        _line(_circle(cx, cy, s * 0.95), lw, color)
        _line(at([(0, -0.5), (0, 0.1)]), lw, color)
        _poly(_circle(cx, cy + 0.48 * s, 0.12 * s, steps=8), color)


def _field_text(rect, text, placeholder, edit_key, size, ui, accent, pad):
    """Text inside a field; with caret, selection and composition underline while it is being edited."""
    x, y, w, h = rect
    cy, room = y + h / 2, w - 2 * pad
    field = STATE["field"] if STATE["edit"] == edit_key else None
    if field is None:
        if text:
            _text(text, x + pad, cy, size, WHITE + (1.0,), room)
        else:
            _text(placeholder, x + pad, cy, size, WHITE + (0.4,), room)
        return
    text, caret, start = field.text, field.caret, 0
    while start < caret and text_width(text[start:caret], size) > room:
        start += 1
    shown = text[start:]
    while shown and text_width(shown, size) > room:
        shown = shown[:-1]
    if field.all_selected and shown:
        _rrect((x + pad - 2 * ui, cy - size * 0.72, text_width(shown, size) + 4 * ui, size * 1.44), 3 * ui, accent[:3] + (0.35,))
    if shown:
        _text(shown, x + pad, cy, size, WHITE + (1.0,))
    elif not text:
        _text(placeholder, x + pad, cy, size, WHITE + (0.3,), room)
    cx = x + pad + text_width(text[start:caret], size)
    if field.composing and caret > start:
        w0 = text_width(text[start:caret - 1], size)
        _poly([(x + pad + w0, cy - size * 0.62), (cx, cy - size * 0.62), (cx, cy - size * 0.62 + 1.5 * ui),
               (x + pad + w0, cy - size * 0.62 + 1.5 * ui)], accent)
    if field.composing or int(time.time() * 2) % 2 == 0:
        _poly([(cx, cy - size * 0.7), (cx + 1.5 * ui, cy - size * 0.7), (cx + 1.5 * ui, cy + size * 0.7), (cx, cy + size * 0.7)], accent)


def _row_thumb(name, rect, ui):
    image = bpy.data.images.get(name)
    if image is None:
        return False
    try:
        if _thumbnail(image, rect):
            _corner_mask(rect, 6 * ui, PANEL[:3] + (1.0,))
            return True
    except Exception:
        pass
    return False


def _draw_panel(data, hover, accent):
    ui, panel = data["ui"], data["panel"]
    _shadow(panel, 16 * ui, ui, 1.2)
    _rrect(panel, 16 * ui, PANEL, WHITE + (0.18,), 1.0, line_bottom=WHITE + (0.05,))
    slot = 0
    ink_dark = INK
    for row, rect in data["rows"]:
        x, y, w, h = rect
        cy = y + h / 2
        kind = row["kind"]
        if kind == "title":
            _text(row["text"].upper(), x + 8 * ui, cy - 3 * ui, 9.5 * ui, WHITE + (0.42,), w - 16 * ui)
        elif kind == "note":
            _text(row["text"], x + 8 * ui, cy, 11 * ui, WHITE + (0.5,), w - 16 * ui)
        elif kind == "row":
            lit = hover == "slot:%d" % slot
            slot += 1
            if lit:
                _rrect((x, y + 1 * ui, w, h - 2 * ui), 9 * ui, WHITE + (0.08,))
            left = x + 10 * ui
            if row["image"] and _row_thumb(row["image"], (left, cy - 13 * ui, 26 * ui, 26 * ui), ui):
                left += 36 * ui
            elif row["checked"] is not None:
                if row["checked"]:
                    _icon_ext("check", left + 6 * ui, cy, 5.5 * ui, accent, ui)
                left += 24 * ui
            elif row["icon"]:
                _icon_ext(row["icon"], left + 6 * ui, cy, 6 * ui, WHITE + (0.7,), ui)
                left += 24 * ui
            right = x + w - 10 * ui
            if row["right"]:
                right -= _text(row["right"], right, cy, 11 * ui, WHITE + (0.5,), 200 * ui, "RIGHT") + 10 * ui
            _text(row["label"], left, cy, 12.5 * ui, WHITE + (1.0 if lit or row["checked"] else 0.84,), right - left)
        elif kind == "field":
            _text(row["label"], x + 8 * ui, cy, 12 * ui, WHITE + (0.7,), 136 * ui)
            frect = (x + 150 * ui, y + 4 * ui, w - 150 * ui, h - 8 * ui)
            editing = STATE["edit"] == row["edit"]
            lit = hover == "slot:%d" % slot
            slot += 1
            _rrect(frect, 8 * ui, WHITE + (0.10 if editing or lit else 0.06,), accent if editing else WHITE + (0.16,), 1.0)
            _field_text(frect, row["text"], row["placeholder"], row["edit"], 12 * ui, ui, accent, 10 * ui)
        elif kind == "chips":
            _text(row["label"], x + 8 * ui, y + h - 18 * ui, 12 * ui, WHITE + (0.7,), 136 * ui)
            top = y + h - 3 * ui
            for line in row["lines"]:
                top -= 30 * ui
                cx = x + 150 * ui
                for (text, _action, active), cw in line:
                    crect = (cx, top + 3 * ui, cw, 24 * ui)
                    lit = hover == "slot:%d" % slot
                    slot += 1
                    if active:
                        _rrect(crect, 12 * ui, accent)
                    else:
                        _rrect(crect, 12 * ui, WHITE + (0.14 if lit else 0.06,), WHITE + (0.14,), 1.0)
                    _text(text, cx + cw / 2, top + 15 * ui, 11 * ui, ink_dark if active else WHITE + (0.88,), None, "CENTER")
                    cx += cw + 6 * ui
    if data["max_scroll"]:
        x, y, w, h = panel
        track = h - 32 * ui
        knob = max(24 * ui, track * 10 / (10 + data["max_scroll"]))
        ky = y + 16 * ui + (track - knob) * (1 - STATE["scroll"] / data["max_scroll"])
        _rrect((x + w - 7 * ui, ky, 3 * ui, knob), 1.5 * ui, WHITE + (0.28,))


def _split_amount(text):
    """("42,940", " credits") when the label starts with a number, so the number can stand out."""
    head, _, tail = text.partition(" ")
    if tail and head.replace(",", "").replace(".", "").isdigit():
        return head, " " + tail
    return text, ""


def _draw_chip(key, rect, label, hover, ui, icon=None, dot=None, chevron=False, active=False, amount=False):
    x, y, w, h = rect
    lit = hover == key or active
    _shadow(rect, h / 2, ui, 0.6)
    _rrect(rect, h / 2, _over(WHITE + (0.09 if lit else 0.0,), PANEL), WHITE + (0.24 if lit else 0.16,), 1.0,
           line_bottom=WHITE + (0.08 if lit else 0.05,))
    ink = WHITE + (1.0 if lit else 0.78,)
    if icon and not label:
        _icon_ext(icon, x + w / 2, y + h / 2, 6.5 * ui, ink, ui)
        return
    left = x + 14 * ui
    if dot:
        _poly(_circle(left + 3 * ui, y + h / 2, 5.5 * ui, steps=16), tuple(dot[:3]) + (dot[3] * 0.18,))
        _poly(_circle(left + 3 * ui, y + h / 2, 3 * ui, steps=16), dot)
        left += 14 * ui
    right = x + w - (28 * ui if chevron else 14 * ui)
    head, tail = _split_amount(label) if amount else (label, "")
    if tail and text_width(label, 12 * ui) <= right - left:
        left += _text(head, left, y + h / 2, 12 * ui, WHITE + (1.0 if lit else 0.92,))
        _text(tail, left, y + h / 2, 12 * ui, WHITE + (0.72 if lit else 0.52,))
    else:
        _text(label, left, y + h / 2, 12 * ui, ink, right - left)
    if chevron:
        _icon("chevron", x + w - 17 * ui, y + h / 2 - (1 * ui if active else 0), 4 * ui, WHITE + (1.0 if lit else 0.6,), ui)


def _slide_tick():
    """Redraw at frame rate while the active-tab pill slides, then stop."""
    slide = STATE["tab_slide"]
    if slide is None:
        return None
    if time.time() - slide[1] > TAB_SLIDE + 0.3:  # nothing drew the last frame (bar hidden): give up
        STATE["tab_slide"] = None
    try:
        _addon()._redraw()
    except Exception:
        STATE["tab_slide"] = None
    return 1 / 60 if STATE["tab_slide"] else None


def _tab_pill(context, r, tab_key):
    """Rectangle of the active-tab pill; it slides for a moment after the tab changes."""
    target = r[tab_key]
    if STATE["tab_seen"] != tab_key:
        if STATE["tab_seen"] in r:
            STATE["tab_slide"] = (STATE["tab_seen"], time.time())
        STATE["tab_seen"] = tab_key
    slide = STATE["tab_slide"]
    if slide is None:
        return target
    t = (time.time() - slide[1]) / TAB_SLIDE
    if t >= 1.0 or slide[0] not in r:
        STATE["tab_slide"] = None
        return target
    if not bpy.app.timers.is_registered(_slide_tick):  # redraws until the slide ends
        bpy.app.timers.register(_slide_tick, first_interval=0.0)
    ease = 1.0 - (1.0 - max(0.0, t)) ** 3
    return tuple(a + (b - a) * ease for a, b in zip(r[slide[0]], target))


def _draw_ui(context):
    import gpu
    addon = _addon()
    p = context.scene.artlist
    data = compose(context, context.region)
    if data is None:
        return
    r, ui = data["r"], data["ui"]
    busy, pending = addon._state["busy"], addon._state["pending"]
    hover = _hover(context.region)
    tab = p.bar_tab
    here = STATE["region"] == context.region.as_pointer()
    accent = tuple(addon._prefs(context).accent) + (1.0,)
    accent_hi = tuple(c + (1.0 - c) * 0.16 for c in accent[:3]) + (1.0,)
    accent_lo = tuple(c * 0.93 for c in accent[:3]) + (1.0,)

    if data["panel"]:
        _draw_panel(data, hover, accent)

    # tabs
    x, y, w, h = r["tabs"]
    _shadow(r["tabs"], h / 2, ui, 0.6)
    _rrect(r["tabs"], h / 2, PANEL, WHITE + (0.16,), 1.0, line_bottom=WHITE + (0.05,))
    pill = _tab_pill(context, r, "tab:" + tab)
    _rrect(pill, pill[3] / 2, WHITE + (0.15,), WHITE + (0.26,), 1.0, bottom=WHITE + (0.11,), line_bottom=WHITE + (0.05,))
    for key, label, _w, icon in TABS:
        tx, ty, tw, th = r[key]
        active = key == "tab:" + tab
        if hover == key and not active:
            _rrect(r[key], th / 2, WHITE + (0.07,))
        ink = WHITE + (1.0 if active else 0.9 if hover == key else 0.62,)
        if r.get("compact"):
            _icon_ext(icon, tx + tw / 2, ty + th / 2, 6.5 * ui, accent if active else ink, ui)
        else:
            start = round(tx + (tw - (text_width(label, 12 * ui) + 21 * ui)) / 2)
            _icon_ext(icon, start + 6.5 * ui, ty + th / 2, 6.5 * ui, accent if active else ink, ui)
            _text(label, start + 21 * ui, ty + th / 2, 12 * ui, ink)

    # chips
    panel_here = STATE["panel"] if here else None
    if "model" in r:
        _draw_chip("model", r["model"], model_label(p), hover, ui, chevron=True, active=panel_here == "model")
    if "settings" in r:
        _draw_chip("settings", r["settings"], "", hover, ui, icon="sliders", active=panel_here == "settings")
    if "account" in r:
        text, connected = account_label(p)
        _draw_chip("account", r["account"], text, hover, ui, dot=OK if connected else WHITE + (0.35,), amount=True)

    # bar
    x, y, w, h = r["bar"]
    editing = STATE["edit"] == "prompt" and here
    _shadow(r["bar"], h / 2, ui)
    if editing:  # focus ring
        _glow(r["bar"], h / 2, accent[:3] + (0.20,), 7 * ui, fill=False)
    _rrect(r["bar"], h / 2, PANEL, accent[:3] + (0.80,) if editing else WHITE + (0.20,), 1.0,
           line_bottom=accent[:3] + (0.40,) if editing else WHITE + (0.05,))

    x, y, w, h = r["ref"]
    radius = h / 2
    if tab in GENERATE_TABS:
        lit = hover == "ref" or panel_here == "ref"
        shown = False
        if p.source == "IMAGE" and p.source_image is not None:
            try:
                shown = _thumbnail(p.source_image, r["ref"])
                if shown:
                    _corner_mask(r["ref"], radius, PANEL[:3] + (1.0,))
            except Exception:
                shown = False
        if shown:
            _rrect(r["ref"], radius, (0, 0, 0, 0), accent if lit else WHITE + (0.55,), 1.5 * ui)
        else:
            label = reference_label(p)
            if label:  # a reference is set: tint the button
                _rrect(r["ref"], radius, accent[:3] + (0.20 if lit else 0.13,), accent[:3] + (0.75 if lit else 0.5,), 1.0)
                _icon("image", x + w / 2, y + h / 2 + 5 * ui, 6.5 * ui, accent, ui)
                _text(label, x + w / 2, y + 12.5 * ui, 8.5 * ui, WHITE + (0.92,), w - 12 * ui, "CENTER")
            else:
                _rrect(r["ref"], radius, WHITE + (0.13 if lit else 0.07,), WHITE + (0.30 if lit else 0.16,), 1.0,
                       line_bottom=WHITE + (0.12 if lit else 0.06,))
                _icon("plus", x + w / 2, y + h / 2, 6.5 * ui, WHITE + (1.0 if lit else 0.78,), ui)
    else:
        _rrect(r["ref"], radius, WHITE + (0.05,))  # not a button here: just the tab's mark
        _icon_ext("scene" if tab == "SCENE" else "folder", x + w / 2, y + h / 2, 7.5 * ui, accent, ui)

    prompt, placeholder, status, action = bar_texts(p, busy, pending)
    x, y, w, h = r["prompt"]
    if editing:
        _field_text((x, y, w, h), p.prompt, prompt, "prompt", 15 * ui, ui, accent, 10 * ui)
        ix, iy, iw, ih = r["ime"]
        korean = STATE["field"].korean if STATE["field"] else STATE["korean"]
        _rrect(r["ime"], ih / 2, accent[:3] + (0.22,) if korean else WHITE + (0.08,),
               accent if korean else WHITE + (0.2,), 1.0)
        _text("한" if korean else "EN", ix + iw / 2, iy + ih / 2, 11 * ui, WHITE + (0.95,), None, "CENTER")
    else:
        if hover == "prompt" and tab != "ASSET":
            _rrect((x, y + 8 * ui, w, h - 16 * ui), (h - 16 * ui) / 2, WHITE + (0.05,))
        hint_w = 0.0
        if placeholder and not status and tab != "ASSET":  # keyboard shortcut hint
            kx = x + w - 8 * ui
            for cap in ("A", "Alt", "Ctrl"):
                cw = round(text_width(cap, 10 * ui) + 12 * ui)
                _rrect((kx - cw, y + h / 2 - 10 * ui, cw, 20 * ui), 6 * ui, WHITE + (0.05,), WHITE + (0.16,), 1.0,
                       line_bottom=WHITE + (0.08,))
                _text(cap, kx - cw / 2, y + h / 2, 10 * ui, WHITE + (0.46,), None, "CENTER")
                kx -= cw + 4 * ui
            hint_w = x + w - kx
        cy = y + h / 2 + (8 * ui if status else 0)
        _text(prompt, x + 10 * ui, cy, 15 * ui, WHITE + (0.42 if placeholder else 1.0,), w - 20 * ui - hint_w)
        if status:
            warn = bool(pending) or status.startswith("Error")
            sx, sy, end = x + 10 * ui, y + h / 2 - 11 * ui, x + w - 10 * ui
            if busy or warn:
                tone = WARN if warn else accent
                _poly(_circle(sx + 3 * ui, sy, 5.5 * ui, steps=16), tone[:3] + (0.18,))
                _poly(_circle(sx + 3 * ui, sy, 3 * ui, steps=16), tone)
                sx += 13 * ui
            head, sep, cost = status.partition("   |   ")  # the cost stays neutral next to a warning
            sx += _text(head, sx, sy, 10.5 * ui, WARN if warn else WHITE + (0.55,), end - sx)
            if sep and end - sx > 60 * ui:
                sx += 9 * ui
                _poly(_circle(sx, sy, 1.2 * ui, steps=8), WHITE + (0.35,))
                _text(cost, sx + 9 * ui, sy, 10.5 * ui, WHITE + (0.55,), end - sx - 9 * ui)

    if "discard" in r:  # secondary action while a generation waits for approval
        x, y, w, h = r["discard"]
        lit = hover == "discard"
        _rrect(r["discard"], h / 2, WHITE + (0.13 if lit else 0.07,), WHITE + (0.30 if lit else 0.16,), 1.0,
               line_bottom=WHITE + (0.12 if lit else 0.06,))
        _text("Discard", x + w / 2, y + h / 2, 13 * ui, WHITE + (1.0 if lit else 0.82,), None, "CENTER")

    x, y, w, h = r["action"]
    lit = hover == "action"
    start = round(x + (w - (text_width(action, 13 * ui) + 24 * ui)) / 2)
    if busy and not pending:
        _rrect(r["action"], h / 2, WHITE + (0.16 if lit else 0.10,), WHITE + (0.22,), 1.0, line_bottom=WHITE + (0.06,))
        _icon("spinner", start + 7 * ui, y + h / 2, 7 * ui, accent, ui)
        _text(action, start + 24 * ui, y + h / 2, 13 * ui, WHITE + (0.95,))
    else:
        _glow(r["action"], h / 2, accent[:3] + (0.24 if lit else 0.08,), (12 if lit else 7) * ui, -2 * ui)
        _rrect(r["action"], h / 2, accent_hi if lit else accent, WHITE + (0.45,), 1.0,
               bottom=accent if lit else accent_lo, line_bottom=WHITE + (0.0,))
        ink = INK
        if tab == "ASSET":
            _icon_ext("refresh", start + 7 * ui, y + h / 2, 6.5 * ui, ink, ui)
        else:
            _spark(start + 7 * ui, y + h / 2, 7 * ui, ink)
        _text(action, start + 24 * ui, y + h / 2, 13 * ui, ink)
    gpu.state.blend_set("NONE")


def _draw():
    global _draw_handle
    context = bpy.context
    try:
        if _bar_enabled(context) and context.region is not None:
            _draw_ui(context)
    except Exception as e:  # never spam the console on every redraw
        import traceback
        print("[Artlist] UI drawing disabled:", repr(e))
        traceback.print_exc()
        if _draw_handle is not None:
            bpy.types.SpaceView3D.draw_handler_remove(_draw_handle, "WINDOW")
            _draw_handle = None


# ---- interaction ------------------------------------------------------------

def close_panel():
    STATE.update(panel=None, scroll=0, filter="")


def end_edit():
    STATE.update(edit=None, field=None)


def sync_field(context):
    """Write the text being typed to where it belongs."""
    field, key = STATE["field"], STATE["edit"]
    if field is None or key is None:
        return
    p = context.scene.artlist
    if key == "prompt":
        p.prompt = field.text
    elif key == "filter":
        STATE["filter"] = field.text
        STATE["scroll"] = 0
    elif key.startswith("setting:"):
        index = int(key.split(":")[1])
        if index < len(p.settings):
            p.settings[index].value = field.text
            p.cost = ""


def begin_edit(context, key):
    p = context.scene.artlist
    end_edit()
    if key == "prompt":
        text = p.prompt
    elif key == "filter":
        text = STATE["filter"]
    else:
        index = int(key.split(":")[1])
        text = p.settings[index].value if index < len(p.settings) else ""
    field = TextField(text, korean=STATE["korean"])
    if key == "filter":
        field.all_selected = False
    STATE.update(edit=key, field=field, region=context.region.as_pointer())
    start_session(context)


def open_panel(context, name):
    end_edit()
    same = STATE["panel"] == name and STATE["region"] == context.region.as_pointer()
    close_panel()
    if not same:
        STATE.update(panel=name, region=context.region.as_pointer())
        start_session(context)


def start_session(context):
    if not STATE["session"]:
        bpy.ops.artlist.ui_session("INVOKE_DEFAULT")


def run_action(context):
    """What the big button does in the current state."""
    addon, p = _addon(), context.scene.artlist
    if addon._state["pending"] and not addon._state["busy"]:
        return bpy.ops.artlist.confirm_cost()
    if addon._state["busy"]:
        return bpy.ops.artlist.cancel()
    if p.bar_tab == "ASSET":
        if STATE["panel"] != "asset":
            open_panel(context, "asset")
        return bpy.ops.artlist.fetch_library()
    if not p.prompt.strip() and not (p.bar_tab == "MODEL3D" and p.source != "NONE"):
        begin_edit(context, "prompt")
        return {"FINISHED"}
    end_edit()
    close_panel()
    if p.bar_tab == "SCENE":
        return bpy.ops.artlist.build_scene()
    return bpy.ops.artlist.generate()


def do_action(context, action):
    """Run a panel row / chip action."""
    addon, p = _addon(), context.scene.artlist
    busy = addon._state["busy"]
    kind = action[0]
    if kind == "model":
        end_edit()
        setattr(p, p.model_prop(), "G%d" % action[1] if action[1] else "AUTO")
        close_panel()
        if action[1]:
            STATE.update(panel="settings", region=context.region.as_pointer())
            if not busy:
                bpy.ops.artlist.load_settings()
    elif kind == "scene_model":
        addon._prefs(context).scene_model = action[1]
        close_panel()
    elif kind == "opt":
        p.settings[action[1]].choice = str(action[2])
        p.cost = ""
    elif kind == "toggle":
        setattr(p, action[1], not getattr(p, action[1]))
    elif kind == "source":
        p.source = action[1]
        close_panel()
    elif kind == "refimg":
        p.source_image = bpy.data.images.get(action[1])
        p.source = "IMAGE"
        close_panel()
    elif kind == "edit":
        begin_edit(context, action[1])
    elif kind == "hist":
        bpy.ops.artlist.reimport(index=action[1])
    elif kind == "lib":
        item = (addon._state.get("library") or [])[action[1]]
        bpy.ops.artlist.import_generation(generation_id=item["id"], kind=item["kind"])
    elif kind == "op":
        if action[1] == "pick_reference":
            close_panel()
            bpy.ops.artlist.pick_reference("INVOKE_DEFAULT")
        elif not busy:
            getattr(bpy.ops.artlist, action[1])()


class ARTLIST_GT_hit(bpy.types.Gizmo):
    """An invisible rectangle that reports hover and click."""
    bl_idname = "ARTLIST_GT_hit"
    __slots__ = ("rect",)

    def setup(self):
        self.rect = None

    def draw(self, context):
        pass

    def test_select(self, context, location):
        rect = getattr(self, "rect", None)
        if rect is None:
            return -1
        x, y = location
        return 0 if rect[0] <= x <= rect[0] + rect[2] and rect[1] <= y <= rect[1] + rect[3] else -1


class ARTLIST_GGT_prompt_bar(bpy.types.GizmoGroup):
    bl_idname = "ARTLIST_GGT_prompt_bar"
    bl_label = "Artlist UI"
    bl_space_type = "VIEW_3D"
    bl_region_type = "WINDOW"
    bl_options = {"PERSISTENT"}

    @classmethod
    def poll(cls, context):
        return _bar_enabled(context)

    def setup(self, context):
        self.hits = {}
        # panel slots first: they sit on top of everything else
        for key in ["slot:%d" % i for i in range(SLOTS)] + list(KEYS):
            gz = self.gizmos.new(ARTLIST_GT_hit.bl_idname)
            gz.target_set_operator("artlist.ui_click").target = key
            self.hits[key] = gz

    def draw_prepare(self, context):
        region = context.region
        _groups[region.as_pointer()] = self
        data = compose(context, region)
        rects = dict(data["r"]) if data else {}
        tab = context.scene.artlist.bar_tab
        if tab not in GENERATE_TABS:
            rects.pop("ref", None)
        if tab == "ASSET" or (STATE["edit"] == "prompt" and STATE["region"] == region.as_pointer()):
            rects.pop("prompt", None)
        actions = []
        for i, (rect, action) in enumerate((data["hits"] if data else [])[:SLOTS]):
            rects["slot:%d" % i] = rect
            actions.append(action)
        STATE["hits"][region.as_pointer()] = actions
        for key, gz in self.hits.items():
            rect = rects.get(key)
            gz.rect = rect if isinstance(rect, tuple) else None
            gz.hide = gz.rect is None


class ARTLIST_OT_ui_click(bpy.types.Operator):
    bl_idname = "artlist.ui_click"
    bl_label = "Artlist"
    bl_options = {"INTERNAL"}
    target: bpy.props.StringProperty()

    @classmethod
    def description(cls, context, properties):
        return TIPS.get(properties.target, "")

    def invoke(self, context, event):
        global last_click
        addon, p, t = _addon(), context.scene.artlist, self.target
        last_click = t
        if context.region is None:
            return {"CANCELLED"}
        if t.startswith("slot:"):
            actions = STATE["hits"].get(context.region.as_pointer(), [])
            index = int(t[5:])
            if index < len(actions):
                do_action(context, actions[index])
        elif t.startswith("tab:"):
            end_edit()
            close_panel()
            p.bar_tab = t[4:]
            if p.bar_tab == "ASSET":
                open_panel(context, "asset")
        elif t in ("model", "settings", "ref"):
            open_panel(context, t)
            if (t == "model" and STATE["panel"] == "model" and p.bar_tab in GENERATE_TABS and not addon._state["busy"]
                    and addon._state["models"].get((addon.MODE_KIND[p.mode], p.source != "NONE")) is None):
                bpy.ops.artlist.refresh_models()
        elif t == "prompt":
            if p.bar_tab != "ASSET":
                close_panel()
                begin_edit(context, "prompt")
        elif t == "ime":
            STATE["korean"] = not STATE["korean"]
            if STATE["field"]:
                STATE["field"].korean = STATE["korean"]
                STATE["field"].composing = False
        elif t == "account":
            bpy.ops.artlist.connect()
        elif t == "discard":
            bpy.ops.artlist.discard_pending()
        elif t == "action":
            run_action(context)
        addon._redraw()
        return {"FINISHED"}


_POINTER = {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE", "TRACKPADZOOM", "MOUSEROTATE", "MOUSESMARTZOOM", "PEN", "ERASER",
            "NONE", "EVT_TWEAK_L", "EVT_TWEAK_M", "EVT_TWEAK_R"}
_BUTTONS = {"LEFTMOUSE", "RIGHTMOUSE", "MIDDLEMOUSE", "BUTTON4MOUSE", "BUTTON5MOUSE"}
_WHEEL = {"WHEELUPMOUSE": -1, "WHEELDOWNMOUSE": 1}


def _inside(rect, x, y):
    return rect is not None and rect[0] <= x <= rect[0] + rect[2] and rect[1] <= y <= rect[1] + rect[3]


def handle_key(context, event_type, unicode, ctrl=False, shift=False):
    """Apply one key press to the field being edited. Returns 'COMMIT', 'CANCEL' or None."""
    field = STATE["field"]
    if event_type in ("RET", "NUMPAD_ENTER"):
        return "COMMIT"
    if event_type == "ESC":
        return "CANCEL"
    if event_type == "BACK_SPACE":
        field.backspace()
    elif event_type == "DEL":
        field.delete()
    elif event_type == "LEFT_ARROW":
        field.move(-1)
    elif event_type == "RIGHT_ARROW":
        field.move(1)
    elif event_type in ("HOME", "UP_ARROW"):
        field.move("HOME")
    elif event_type in ("END", "DOWN_ARROW"):
        field.move("END")
    elif ctrl and event_type == "V":
        field.insert(context.window_manager.clipboard)
        field.composing = False
    elif ctrl and event_type == "A":
        field.select_all()
    elif ctrl and event_type in ("C", "X"):
        context.window_manager.clipboard = field.text
        if event_type == "X":
            field.select_all()
            field.backspace()
    elif shift and event_type == "SPACE":
        STATE["korean"] = not STATE["korean"]
        field.korean = STATE["korean"]
        field.composing = False
    elif unicode and not ctrl:
        field.insert(unicode)
    sync_field(context)
    return None


class ARTLIST_OT_ui_session(bpy.types.Operator):
    """Reads the keyboard, the wheel and outside clicks while a panel is open or text is being typed."""
    bl_idname = "artlist.ui_session"
    bl_label = "Artlist UI Session"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        if STATE["session"] or context.region is None:
            return {"CANCELLED"}
        STATE["session"] = True
        self.area, self.region, self.pan = context.area, context.region, 0.0
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def _finish(self):
        STATE["session"] = False
        end_edit()
        close_panel()
        _addon()._redraw()
        return {"FINISHED", "PASS_THROUGH"}

    def modal(self, context, event):
        try:
            return self._modal(context, event)
        except Exception as e:
            print("[Artlist] UI session ended:", repr(e))
            return self._finish()

    def _modal(self, context, event):
        addon = _addon()
        if not (STATE["panel"] or STATE["edit"]) or not _bar_enabled(context):
            return self._finish()
        t, v = event.type, event.value
        if t in _POINTER or t.startswith(("TIMER", "NDOF", "WINDOW")):
            return {"PASS_THROUGH"}
        region = self.region
        mx, my = event.mouse_x - region.x, event.mouse_y - region.y
        if t in _WHEEL or t == "TRACKPADPAN":
            data = compose(context, region)
            if not (data and _inside(data["panel"], mx, my)):
                return {"PASS_THROUGH"}
            if t == "TRACKPADPAN":
                self.pan += event.mouse_y - event.mouse_prev_y
                step = int(self.pan / 18)
                self.pan -= step * 18
            else:
                step = _WHEEL[t]
            STATE["scroll"] += step
            addon._redraw()
            return {"RUNNING_MODAL"}
        if t in _BUTTONS:
            if v == "PRESS":
                data = compose(context, region)
                rects = [data["panel"]] + [data["r"][k] for k in ("bar", "tabs") + tuple(k for k, _ in CHIPS)
                                            if k in data["r"]] if data else []
                if not any(_inside(rect, mx, my) for rect in rects):
                    return self._finish()
            return {"PASS_THROUGH"}
        # keyboard
        if STATE["edit"]:
            if v == "PRESS":
                result = handle_key(context, t, event.unicode, event.ctrl or event.oskey, event.shift)
                if result:
                    key = STATE["edit"]
                    end_edit()
                    if result == "COMMIT" and key == "prompt":
                        with context.temp_override(area=self.area, region=region):
                            run_action(context)
                addon._redraw()
            return {"RUNNING_MODAL"}
        if t == "ESC" and v == "PRESS":
            close_panel()
            addon._redraw()
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}


class ARTLIST_OT_pick_reference(bpy.types.Operator):
    bl_idname = "artlist.pick_reference"
    bl_label = "Use Image as Reference"
    bl_description = "Pick an image file to use as the reference"
    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_image: bpy.props.BoolProperty(default=True, options={"HIDDEN"})
    filter_folder: bpy.props.BoolProperty(default=True, options={"HIDDEN"})

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        try:
            image = bpy.data.images.load(self.filepath, check_existing=True)
        except RuntimeError:
            self.report({"ERROR"}, "Could not open that image.")
            return {"CANCELLED"}
        p = context.scene.artlist
        p.source_image, p.source = image, "IMAGE"
        _addon()._redraw()
        return {"FINISHED"}


def _animate():
    """Keep the spinner and the text caret moving; idle otherwise."""
    try:
        if _draw_handle is not None:
            if _addon()._state["busy"]:
                _addon()._redraw()
                return 0.08
            if STATE["edit"]:
                _addon()._redraw()
                return 0.25
    except Exception:
        pass
    return 0.5


_classes = (ARTLIST_OT_ui_click, ARTLIST_OT_ui_session, ARTLIST_OT_pick_reference, ARTLIST_GT_hit, ARTLIST_GGT_prompt_bar)


def register():
    global _draw_handle
    for cls in _classes:
        bpy.utils.register_class(cls)
    _draw_handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (), "WINDOW", "POST_PIXEL")
    bpy.app.timers.register(_animate, first_interval=0.5, persistent=True)
    keyconfig = bpy.context.window_manager.keyconfigs.addon
    if keyconfig:  # None when Blender runs without a UI
        km = keyconfig.keymaps.new(name="3D View", space_type="VIEW_3D")
        kmi = km.keymap_items.new("artlist.ui_click", "A", "PRESS", ctrl=True, alt=True)
        kmi.properties.target = "prompt"
        _keymaps.append((km, kmi))


def unregister():
    global _draw_handle
    for km, kmi in _keymaps:
        km.keymap_items.remove(kmi)
    _keymaps.clear()
    if _draw_handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_draw_handle, "WINDOW")
        _draw_handle = None
    for timer in (_animate, _slide_tick):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
    _groups.clear()
    STATE.update(panel=None, edit=None, field=None, session=False, hits={}, tab_seen=None, tab_slide=None)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
