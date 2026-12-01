"""Visual, click and typing test in a real Blender window (not background mode), driven with xdotool.

Run:  xvfb-run -a -s "-screen 0 1600x900x24" blender --factory-startup --python tests/gui_check.py -- <out dir>
Writes screenshots and results.json to the output directory.
"""
import json
import os
import subprocess
import sys

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
OUT = sys.argv[sys.argv.index("--") + 1]
os.makedirs(OUT, exist_ok=True)
res = {"blender": bpy.app.version_string}


def view3d():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == "VIEW_3D")
    region = next(r for r in area.regions if r.type == "WINDOW")
    return {"window": win, "area": area, "region": region}


def props():
    return bpy.context.window_manager.windows[0].scene.artlist


def mods():
    import artlist_blender as addon
    from artlist_blender import overlay
    return addon, overlay


def shot(name):
    subprocess.run(["import", "-window", "root", os.path.join(OUT, name)], timeout=60)


def xdo(*args):
    subprocess.Popen(["xdotool"] + [str(a) for a in args])


def data():
    with bpy.context.temp_override(**view3d()):
        return mods()[1].compose(bpy.context, view3d()["region"])


def xy(rect):
    v = view3d()
    return int(v["region"].x + rect[0] + rect[2] / 2), int(v["window"].height - (v["region"].y + rect[1] + rect[3] / 2))


def click(key):
    xdo("mousemove", *xy(data()["r"][key]), "sleep", 0.3, "click", 1)


def click_action(action):
    rect = next(rect for rect, a in data()["hits"] if a == action)
    xdo("mousemove", *xy(rect), "sleep", 0.3, "click", 1)


def s_enable():
    import addon_utils
    addon_utils.enable("artlist_blender", default_set=True)
    addon, overlay = mods()
    bpy.context.preferences.addons["artlist_blender"].preferences.backend = "DIRECT"  # no real requests in this test
    p = props()
    p.account = "Max Social: 43,000 credits"
    for with_ref in (False, True):
        addon._state["models"][("image", with_ref)] = [{"id": 10 + i, "label": name} for i, name in enumerate(
            ["Artlist Original 1.0", "Flux 2.0 Pro", "Nano Banana 2", "Seedream 5.0", "GPT Image 1.5"] + ["Model %d" % n for n in range(6, 31)])]
    addon._state["library"] = [{"kind": "image", "id": "x1", "label": "Text to image  2026-12-01 12:19", "right": "20 credits"},
                               {"kind": "model3d", "id": "x2", "label": "Text to 3d  2026-12-01 11:02", "right": "300 credits"}]
    item = p.history.add()
    item.kind, item.prompt, item.path = "image", "an old wooden chair, studio lighting", "/nope.png"
    v = view3d()
    xdo("mousemove", v["region"].x + 150, 250, "sleep", 0.3, "click", 1)  # dismiss the splash screen


def s_tab_scene():
    shot("1_idle.png")
    res["draw_alive"] = mods()[1]._draw_handle is not None
    click("tab:SCENE")


def s_tab_asset():
    res["tab_scene"] = props().bar_tab
    shot("2_scene_tab.png")
    click("tab:ASSET")


def s_asset_panel():
    res["tab_asset"] = [props().bar_tab, mods()[1].STATE["panel"]]
    shot("3_asset_panel.png")
    click("tab:IMAGE")


def s_click_prompt():
    res["tab_image"] = [props().bar_tab, props().mode, mods()[1].STATE["panel"]]
    click("prompt")


def s_type():
    res["editing"] = mods()[1].STATE["edit"]
    xdo("type", "--delay", 40, "a chair ")


def s_korean():
    res["typed"] = props().prompt
    xdo("key", "shift+space", "sleep", 0.3, "type", "--delay", 40, "dmlwk")


def s_paste():
    res["typed_korean"] = props().prompt
    shot("4_typing.png")
    bpy.context.window_manager.clipboard = " 하나"
    xdo("key", "ctrl+v")


def s_end_edit():
    res["pasted"] = props().prompt
    xdo("key", "Escape")


def s_model():
    res["edit_after_escape"] = mods()[1].STATE["edit"]
    click("model")


def s_model_scroll():
    overlay = mods()[1]
    res["model_panel"] = overlay.STATE["panel"]
    shot("5_model_panel.png")
    d = data()
    xdo("mousemove", *xy(d["panel"]), "sleep", 0.2, "click", 5, "sleep", 0.1, "click", 5, "sleep", 0.1, "click", 5)


def s_model_pick():
    res["scroll_after_wheel"] = mods()[1].STATE["scroll"]
    mods()[1].STATE["scroll"] = 0
    mods()[0]._redraw()


def s_model_pick2():
    click_action(("model", 11))


def s_settings():
    overlay = mods()[1]
    p = props()
    res["picked_model"] = [p.model_image, overlay.model_label(p), overlay.STATE["panel"]]
    for key, label, options in (("aspect_ratio", "Aspect ratio", [["1:1", "1:1"], ["16:9", "16:9"], ["9:16", "9:16"], ["4:3", "4:3"]]),
                                ("resolution", "Resolution", [["1K", "1K"], ["2K", "2K"], ["4K", "4K"]])):
        item = p.settings.add()
        item.key, item.label, item.options_json, item.choice = key, label, json.dumps(options), "0"
    item = p.settings.add()
    item.key, item.label, item.type = "num_images", "Num images", "number"
    p.status = ""
    mods()[0]._redraw()


def s_settings_click():
    shot("6_settings_panel.png")
    click_action(("opt", 0, 1))


def s_outside():
    res["option_chip"] = props().settings_dict()
    v = view3d()
    xdo("mousemove", v["region"].x + 200, 200, "sleep", 0.3, "click", 1)


def s_ref():
    res["closed_by_outside_click"] = [mods()[1].STATE["panel"], mods()[1].STATE["session"]]
    click("ref")


def s_ref_pick():
    shot("7_reference_panel.png")
    click_action(("source", "VIEWPORT"))


def s_busy():
    addon = mods()[0]
    res["reference"] = [props().source, mods()[1].STATE["panel"]]
    addon._state["busy"] = True
    props().status = "Generating... 12s (40 credits)"
    addon._redraw()


def s_finish():
    shot("8_busy.png")
    mods()[0]._state["busy"] = False
    with open(os.path.join(OUT, "results.json"), "w") as f:
        json.dump(res, f, indent=1, ensure_ascii=False)
    bpy.ops.wm.quit_blender()


STEPS = [(2.0, s_enable), (2.0, s_tab_scene), (1.5, s_tab_asset), (1.5, s_asset_panel), (1.5, s_click_prompt),
         (1.5, s_type), (1.5, s_korean), (1.8, s_paste), (1.2, s_end_edit), (1.2, s_model), (1.5, s_model_scroll),
         (1.5, s_model_pick), (0.8, s_model_pick2), (2.0, s_settings), (1.0, s_settings_click), (1.5, s_outside),
         (1.5, s_ref), (1.5, s_ref_pick), (1.5, s_busy), (1.0, s_finish)]


def run_next():
    if not STEPS:
        return None
    _delay, fn = STEPS.pop(0)
    try:
        fn()
    except Exception as e:
        import traceback
        res.setdefault("errors", []).append("%s: %r | %s" % (fn.__name__, e, traceback.format_exc()[-300:]))
        STEPS.clear()
        s_finish()
        return None
    return STEPS[0][0] if STEPS else None


bpy.app.timers.register(run_next, first_interval=STEPS[0][0])
