"""Tests for the Claude bridge and the prompt bar inside Blender's Python (bpy).

Run:  python tests/test_bridge.py [--cli]     (--cli also lets the real Claude Code CLI drive Blender)
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

for _var in ("NO_PROXY", "no_proxy"):
    os.environ[_var] = ",".join(filter(None, [os.environ.get(_var, ""), "127.0.0.1,localhost"]))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import bpy  # noqa: E402
import addon_utils  # noqa: E402

import mock_artlist  # noqa: E402

WORK = tempfile.mkdtemp(prefix="artlist_bridge_test_")
results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print("%s  %s %s" % ("PASS" if cond else "FAIL", name, detail if not cond else ""))


def registered(cls):
    return cls.bl_rna.identifier == cls.__name__  # an unregistered class still reports its base type


def in_background(addon, fn, timeout=300):
    """Run fn on a thread while this (main) thread plays Blender's timer loop."""
    box = {}

    def run():
        try:
            box["value"] = fn()
        except Exception as e:
            box["error"] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    end = time.time() + timeout
    while t.is_alive() and time.time() < end:
        addon._pump()
        time.sleep(0.02)
    if t.is_alive():
        raise AssertionError("timed out")
    if "error" in box:
        raise box["error"]
    return box["value"]


class McpStdio:
    """A tiny MCP client that talks to bridge_server.py the way Claude does."""

    def __init__(self, script):
        self.proc = subprocess.Popen([sys.executable, "-I", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.id = 0

    def rpc(self, method, params=None):
        self.id += 1
        msg = {"jsonrpc": "2.0", "id": self.id, "method": method, "params": params or {}}
        self.proc.stdin.write((json.dumps(msg) + "\n").encode())
        self.proc.stdin.flush()
        return json.loads(self.proc.stdout.readline())

    def tool(self, name, args=None):
        res = self.rpc("tools/call", {"name": name, "arguments": args or {}})["result"]
        text = next((c["text"] for c in res["content"] if c["type"] == "text"), "")
        return res.get("isError", False), text


def main():
    fixtures = os.path.join(WORK, "fixtures")
    os.makedirs(fixtures)
    img = bpy.data.images.new("fixture", 64, 36)
    img.filepath_raw, img.file_format = os.path.join(fixtures, "out.png"), "PNG"
    img.save()
    bpy.ops.export_scene.gltf(filepath=os.path.join(fixtures, "out.glb"), export_format="GLB")
    mock, http_server = mock_artlist.start(fixtures)

    bpy.context.preferences.system.use_online_access = True
    addon_utils.enable("artlist_blender", default_set=True)
    import artlist_blender as addon
    from artlist_blender import bridge, overlay
    prefs = bpy.context.preferences.addons["artlist_blender"].preferences
    prefs.output_dir = os.path.join(WORK, "out")
    script = os.path.join(ROOT, "artlist_blender", "bridge_server.py")

    # ---- self-drawn UI ----
    from artlist_blender.textinput import TextField
    check("UI classes registered", registered(overlay.ARTLIST_GGT_prompt_bar) and registered(overlay.ARTLIST_GT_hit)
          and registered(overlay.ARTLIST_OT_ui_click) and registered(overlay.ARTLIST_OT_ui_session)
          and overlay._draw_handle is not None)
    r = overlay.layout(1920, 1.0)
    check("bar is centred and capped", r["bar"] == (520.0, 30.0, 880.0, 60.0), str(r["bar"]))
    row = [r[k] for k in ("tabs", "model", "settings", "account")]
    check("row above shares the bar's edges", row[0][0] == r["bar"][0] and row[-1][0] + row[-1][2] == r["bar"][0] + r["bar"][2]
          and all(a[0] + a[2] + 8 == b[0] for a, b in zip(row, row[1:])), str(row))
    check("tabs stay put on the asset tab", overlay.layout(1920, 1.0, tab="ASSET")["tabs"] == r["tabs"])
    lay = overlay.layout(1920, 1.0, pending=True)
    check("discard sits next to approve", lay["discard"][0] + lay["discard"][2] + 8 == lay["action"][0]
          and lay["tabs"] == r["tabs"] and lay["account"] == r["account"], str(lay.get("discard")))
    check("reference button is concentric with the bar", r["ref"][2] == r["ref"][3] == r["bar"][3] - 16
          and r["ref"][0] - r["bar"][0] == r["ref"][1] - r["bar"][1] == 8)
    check("bar hides in a narrow region", overlay.layout(400, 1.0) is None)
    check("layout scales with the UI", overlay.layout(3840, 2.0)["bar"] == tuple(2 * v for v in r["bar"]))
    check("five tabs", [t[1] for t in overlay.TABS] == ["Scene builder", "3D Model", "Image", "Video", "Asset"]
          and all(t[0] in r for t in overlay.TABS))

    def overlap(a, b):
        return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]
    bad = []
    for width in (1920, 1100, 900, 700, 560, 440):
        for pending in (False, True):
            for tab in ("IMAGE", "SCENE", "ASSET"):
                for editing in (False, True):
                    lay = overlay.layout(width, 1.0, pending, tab, editing)
                    keys = [k for k in overlay.KEYS if k in lay]
                    if (any(overlap(lay[a], lay[b]) for i, a in enumerate(keys) for b in keys[i + 1:])
                            or any(lay[k][0] < 0 or lay[k][0] + lay[k][2] > width for k in keys + ["tabs", "bar"])):
                        bad.append((width, pending, tab, editing))
    check("layout fits and nothing overlaps at every width", not bad, str(bad))
    check("narrow viewports use icon-only tabs", overlay.layout(560, 1.0).get("compact") and not r.get("compact"))
    check("asset tab hides model and settings chips", "model" not in overlay.layout(1920, 1.0, tab="ASSET")
          and "settings" in r and "account" in r)

    # text field with Korean composition
    f = TextField("", korean=True)
    f.insert("dkssudgktpdy")
    check("Korean typed on Latin keys composes", f.text == "안녕하세요", f.text)
    f = TextField("")
    f.insert("ㅇㅡㅣㅈㅏ ㅎㅏㄴㅏ")
    check("jamo typed one by one compose", f.text == "의자 하나", f.text)
    f = TextField("", korean=True)
    f.insert("ekfrl")
    check("final consonant moves to the next syllable", f.text == "달기", f.text)
    f.backspace()
    check("backspace undoes one step of composition", f.text == "달ㄱ", f.text)
    f = TextField("old text")
    f.insert("new")
    check("typing replaces the selected text", f.text == "new")
    f.move("HOME"); f.insert("a "); f.move("END"); f.insert("!"); f.move(-1); f.delete()
    check("caret editing", f.text == "a new", f.text)
    f.insert("line1\nline2")
    check("pasted newlines become spaces", "\n" not in f.text)

    p = bpy.context.scene.artlist
    overlay.STATE.update(edit="prompt", field=TextField(""), region=0)
    for key, uni in (("H", "h"), ("I", "i"), ("SPACE", " ")):
        overlay.handle_key(bpy.context, key, uni)
    overlay.handle_key(bpy.context, "SPACE", " ", shift=True)   # switch to Korean
    for ch in "dmlwk":
        overlay.handle_key(bpy.context, ch.upper(), ch)
    check("typing in the bar updates the prompt live", p.prompt == "hi 의자", p.prompt)
    check("Enter commits, Esc cancels", overlay.handle_key(bpy.context, "RET", "") == "COMMIT"
          and overlay.handle_key(bpy.context, "ESC", "") == "CANCEL")
    bpy.context.window_manager.clipboard = " 하나"
    if bpy.context.window_manager.clipboard == " 하나":   # no clipboard without a window; gui_check covers it then
        overlay.handle_key(bpy.context, "V", "", ctrl=True)
        check("paste from the clipboard", p.prompt == "hi 의자 하나", p.prompt)
    overlay.STATE.update(edit=None, field=None, korean=False)

    check("bar text per tab", overlay.bar_texts(p, False, None)[3] == "Generate"
          and [setattr(p, "bar_tab", "SCENE"), overlay.bar_texts(p, False, None)[3]][1] == "Build"
          and [setattr(p, "bar_tab", "ASSET"), overlay.bar_texts(p, False, None)][1][::3] == ("Pick an asset above to place it in the scene", "Refresh"))
    p.bar_tab = "VIDEO"
    check("generation tabs set the mode", p.mode == "VIDEO")
    p.bar_tab = "IMAGE"
    p.status, p.cost = "Generating... 12s", "40 credits"
    check("bar while busy", overlay.bar_texts(p, True, None)[2:] == ("Generating... 12s", "Cancel"))
    check("bar while approval is pending", overlay.bar_texts(p, False, {"x": 1})[3] == "Approve")
    p.status = ""
    check("bar shows the quoted cost when idle", overlay.bar_texts(p, False, None)[2] == "Cost: 40 credits")
    check("account chip", overlay.account_label(p) == ("Connect", False)
          and [setattr(p, "account", "Max Social: 43,000 credits"), overlay.account_label(p)][1] == ("43,000 credits", True))

    # panels
    class Region:
        width = 1400

        def as_pointer(self):
            return 7
    addon._state["models"][("image", False)] = [{"id": 10, "label": "Alpha"}, {"id": 11, "label": "Beta Pro"}]
    overlay.STATE.update(panel="model", region=7, filter="", scroll=0)
    labels = [row.get("label") for row in overlay.panel_rows(bpy.context) if row["kind"] == "row"]
    check("model panel lists models", labels[:3] == ["Auto (Artlist default)", "Alpha", "Beta Pro"], str(labels))
    overlay.STATE["filter"] = "pro"
    labels = [row.get("label") for row in overlay.panel_rows(bpy.context) if row["kind"] == "row"]
    check("model search filters the list", "Beta Pro" in labels and "Alpha" not in labels, str(labels))
    overlay.STATE["filter"] = ""
    addon._state["busy"] = True   # keep the automatic settings request from running in this test
    overlay.do_action(bpy.context, ("model", 11)) if False else setattr(p, "model_image", "G11")
    addon._state["busy"] = False
    check("model chip shows the chosen model", overlay.model_label(p) == "Beta Pro", overlay.model_label(p))
    item = p.settings.add()
    item.key, item.label, item.options_json, item.choice = "aspect_ratio", "Aspect ratio", '[["1:1", "Square"], ["16:9", "Wide"]]', "0"
    item = p.settings.add()
    item.key, item.label, item.type = "num_images", "Num images", "number"
    overlay.STATE.update(panel="settings")
    data = overlay.compose(bpy.context, Region())
    kinds = [row["kind"] for row, _ in data["rows"]]
    check("settings panel shows options as chips and values as fields", "chips" in kinds and "field" in kinds, str(kinds))
    actions = [a for _, a in data["hits"]]
    check("every chip, field and row is clickable", ("opt", 0, 1) in actions and ("edit", "setting:1") in actions
          and ("toggle", "image_as_plane") in actions and ("op", "quote") in actions, str(actions))
    check("panel sits above the tab row", data["panel"][1] >= data["r"]["row_top"])
    overlay.do_action(bpy.context, ("opt", 0, 1))
    overlay.do_action(bpy.context, ("toggle", "image_as_plane"))
    check("option chips and toggles apply", p.settings_dict() == {"aspect_ratio": "16:9"} and p.image_as_plane is False)
    overlay.STATE.update(edit="setting:1", field=TextField(""))
    overlay.handle_key(bpy.context, "TWO", "2")
    check("typed setting value is sent as a number", p.settings_dict() == {"aspect_ratio": "16:9", "num_images": 2})
    overlay.STATE.update(edit=None, field=None, panel="ref")
    overlay.do_action(bpy.context, ("source", "VIEWPORT"))
    check("reference chosen from the panel", p.source == "VIEWPORT" and overlay.STATE["panel"] is None)
    bpy.ops.artlist.pick_reference(filepath=os.path.join(fixtures, "out.png"))
    check("image file becomes the reference", p.source == "IMAGE" and p.source_image is not None)
    overlay.STATE.update(panel="asset")
    addon._state["library"] = [{"kind": "image", "id": "abc", "label": "Text to image  2026-12-01 12:19", "right": "20 credits"}]
    hist = p.history.add()
    hist.kind, hist.prompt, hist.path = "image", "a chair", os.path.join(fixtures, "out.png")
    actions = [a for _, a in overlay.compose(bpy.context, Region())["hits"]]
    check("asset panel lists this file's results and the Artlist library", ("hist", 0) in actions and ("lib", 0) in actions, str(actions))
    count = len(bpy.data.objects)
    p.image_as_plane = True
    overlay.do_action(bpy.context, ("hist", 0))
    check("placing an asset from history adds it to the scene", len(bpy.data.objects) == count + 1)
    many = [{"kind": "row", "label": str(i), "action": ("x", i), "right": "", "checked": None, "image": None, "icon": None} for i in range(30)]
    overlay.STATE["scroll"] = 99
    _, shown, hits, max_scroll = overlay.panel_layout(overlay.layout(1400, 1.0), 1.0, many)
    check("long lists scroll", len(shown) == 10 and max_scroll == 20 and overlay.STATE["scroll"] == 20 and hits[0][1] == ("x", 20))
    overlay.STATE.update(panel=None, scroll=0)
    p.history.clear(); p.settings.clear()
    addon._state["library"] = None
    addon._state["models"].clear()
    p.model_image = "AUTO"
    p.prompt, p.status, p.cost, p.account, p.source, p.image_as_plane = "", "", "", "", "NONE", True

    # ---- finding the Claude CLI when the app was not started from a terminal ----
    from artlist_blender import backend as be
    fake_home = os.path.join(WORK, "home")
    os.makedirs(os.path.join(fake_home, ".local", "bin"))
    fake = os.path.join(fake_home, ".local", "bin", "claude")
    with open(fake, "w") as f:
        f.write("#!/bin/sh\necho fake\n")
    os.chmod(fake, 0o755)
    saved = {k: os.environ.get(k) for k in ("PATH", "HOME", "SHELL")}
    real = be.find_claude("")
    os.environ.update(PATH="/usr/bin:/bin", HOME=fake_home, SHELL=saved["SHELL"] or "/bin/sh")
    be._shell_path_cache.clear()
    try:
        if real and not real.startswith(("/usr/bin", "/bin")):
            check("CLI is found through the terminal's PATH when the app's PATH lacks it", be.find_claude("") == real, be.find_claude(""))
        os.environ["SHELL"] = "/nonexistent-shell"   # no terminal PATH available: fall back to the usual folders
        be._shell_path_cache.clear()
        check("CLI is found in its usual folder when PATH lacks it", be.find_claude("") == fake, be.find_claude(""))
        check("CLI environment gets the folder on PATH", os.path.dirname(fake) in be.cli_env(fake)["PATH"].split(os.pathsep))
        check("a configured path wins", be.find_claude("/bin/sh") == "/bin/sh")
        os.remove(fake)
        try:
            be.ClaudeCliBackend("").executable()
            check("missing CLI explains what to do", False)
        except be.ArtlistError as e:
            check("missing CLI explains what to do", "which claude" in str(e), str(e))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        be._shell_path_cache.clear()

    # ---- bridge ----
    stopped, text = McpStdio(script).tool("get_scene_info")
    check("bridge tools explain when Blender side is stopped", stopped and "not running" in text, text)

    prefs.bridge_port = 0  # any free port
    try:
        bpy.ops.artlist.bridge_toggle()
    except RuntimeError:
        prefs.bridge_port = 9877
        bpy.ops.artlist.bridge_toggle()
    check("bridge starts", bridge.running() and os.path.isfile(bridge.INFO_PATH))
    check("token file is private", oct(os.stat(bridge.INFO_PATH).st_mode & 0o777) == "0o600")

    client = McpStdio(script)
    init = client.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
    tools = [t["name"] for t in client.rpc("tools/list")["result"]["tools"]]
    check("MCP handshake and tool list", init["result"]["protocolVersion"] == "2025-06-18" and tools ==
          ["get_scene_info", "get_object_info", "capture_viewport", "execute_python", "import_asset"], str(tools))

    err, text = in_background(addon, lambda: client.tool("get_scene_info"))
    info = json.loads(text)
    check("scene info lists objects", not err and {"Cube", "Camera", "Light"} <= {o["name"] for o in info["objects"]}, text[:200])

    code = "bpy.ops.mesh.primitive_uv_sphere_add(location=(1, 2, 3))\nbpy.context.active_object.name = 'BridgeSphere'\nprint('made it')\nresult = len(bpy.data.objects)"
    err, text = in_background(addon, lambda: client.tool("execute_python", {"code": code}))
    sphere = bpy.data.objects.get("BridgeSphere")
    check("python runs in Blender", not err and sphere is not None and tuple(sphere.location) == (1.0, 2.0, 3.0), text)
    check("python output returned", json.loads(text)["stdout"].strip() == "made it" and json.loads(text)["result"] == str(len(bpy.data.objects)), text)

    err, text = in_background(addon, lambda: client.tool("execute_python", {"code": "1/0"}))
    check("python errors are reported, Blender keeps running", err and "ZeroDivisionError" in text, text)

    err, text = in_background(addon, lambda: client.tool("get_object_info", {"name": "BridgeSphere"}))
    check("object info", not err and json.loads(text)["mesh"]["vertices"] > 100, text[:200])

    bpy.context.scene.cursor.location = (4.0, 0.0, 0.0)
    err, text = in_background(addon, lambda: client.tool("import_asset", {"source": mock.base + "/files/out.glb?Expires=1", "name": "chair"}))
    new = json.loads(text).get("new_objects", []) if not err else []
    check("GLB imported from a URL at the cursor", not err and new and any(
        abs(bpy.data.objects[n].location.x - 4.0) < 1e-4 for n in new), text[:300])
    check("downloaded into the output folder", not err and json.loads(text)["file"].startswith(prefs.output_dir))

    err, text = in_background(addon, lambda: client.tool("import_asset", {"source": os.path.join(fixtures, "out.png"), "name": "ref"}))
    plane = bpy.data.objects.get("ref")
    check("local image imported as a plane", not err and plane is not None and plane.type == "MESH", text[:300])

    err, text = in_background(addon, lambda: client.tool("import_asset", {"source": "/nope/missing.png"}))
    check("missing file reported", err and "not found" in text.lower(), text)

    err, text = in_background(addon, lambda: client.tool("capture_viewport"))
    check("capture failure is reported clearly", err and "3D Viewport" in text, text)

    import socket
    port = json.load(open(bridge.INFO_PATH))["port"]
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(b'{"token": "wrong", "command": "execute_python", "args": {"code": "bpy.data.objects.new(\\"Hacked\\", None)"}}\n')
        reply = json.loads(s.makefile().readline())
    check("wrong token is refused", reply == {"ok": False, "error": "Bad bridge token."} and "Hacked" not in bpy.data.objects, str(reply))

    cmd = bridge.setup_command()
    check("setup command points at the bridge script", cmd.startswith("claude mcp add --scope user blender -- ") and cmd.rstrip('"\'').endswith("bridge_server.py"), cmd)

    if "--cli" in sys.argv:  # the real Claude Code CLI builds something through the bridge
        cfg = os.path.join(WORK, "mcp.json")
        json.dump({"mcpServers": {"blender": {"command": sys.executable, "args": ["-I", script]}}}, open(cfg, "w"))
        prompt = ("Using the blender MCP tools, add a cone named ClaudeCone at location (0, 0, 5) to the open scene, "
                  "then confirm with get_object_info. Reply DONE.")
        run = lambda: subprocess.run(["claude", "-p", prompt, "--model", "haiku", "--mcp-config", cfg, "--strict-mcp-config",
                                      "--allowedTools", "mcp__blender", "ToolSearch"], stdin=subprocess.DEVNULL,
                                     capture_output=True, timeout=280, cwd=WORK)
        out = in_background(addon, run)
        cone = bpy.data.objects.get("ClaudeCone")
        check("[claude-cli] Claude built an object in Blender", cone is not None and abs(cone.location.z - 5.0) < 1e-4,
              out.stdout.decode()[-300:])

    if "--cli" in sys.argv:  # Scene builder: the add-on runs Claude, which builds through the bridge
        bpy.ops.artlist.bridge_toggle()   # scene builder starts and stops the bridge itself
        before = set(bpy.data.collections)
        p.bar_tab, p.prompt = "SCENE", "a small wooden table with four legs and a vase on top"
        prefs.scene_model = "haiku"
        bpy.ops.artlist.build_scene()
        end = time.time() + 280
        while (addon._state["busy"] or not addon._main_queue.empty()) and time.time() < end:
            addon._pump()
            time.sleep(0.02)
        new_cols = [c for c in bpy.data.collections if c not in before]
        built = [o for c in new_cols for o in c.all_objects]
        check("[claude-cli] scene builder made a new collection with objects", new_cols and len(built) >= 3
              and p.status.startswith("Scene built"), "%s | %s" % ([c.name for c in new_cols], p.status))
        check("[claude-cli] scene builder stopped the bridge it started", not bridge.running())
        bpy.ops.artlist.bridge_toggle()

    bpy.ops.artlist.bridge_toggle()
    check("bridge stops and removes its token", not bridge.running() and not os.path.exists(bridge.INFO_PATH))
    addon_utils.disable("artlist_blender", default_set=True)
    check("add-on unregisters", not hasattr(bpy.types.Scene, "artlist") and not registered(overlay.ARTLIST_GGT_prompt_bar)
          and overlay._draw_handle is None)
    http_server.shutdown()
    failed = [n for n, ok in results if not ok]
    print("\n%d passed, %d failed" % (len(results) - len(failed), len(failed)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
