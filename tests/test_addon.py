"""End-to-end test of the add-on inside Blender's Python (bpy), against the local mock.

Run:  python tests/test_addon.py [--cli]      (--cli also drives the real Claude Code CLI)
"""
import json
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.request

for _var in ("NO_PROXY", "no_proxy"):  # reach the local mock directly, keep any existing exclusions
    os.environ[_var] = ",".join(filter(None, [os.environ.get(_var, ""), "127.0.0.1,localhost"]))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import bpy  # noqa: E402
import addon_utils  # noqa: E402  (available once bpy is loaded)

import mock_artlist  # noqa: E402

WORK = tempfile.mkdtemp(prefix="artlist_test_")
FIX = os.path.join(WORK, "fixtures")
os.makedirs(FIX)
results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond)))
    print("%s  %s %s" % ("PASS" if cond else "FAIL", name, detail if not cond else ""))


def make_fixtures():
    scene = bpy.context.scene
    img = bpy.data.images.new("fixture", 64, 36)
    img.pixels = [0.2, 0.5, 0.8, 1.0] * (64 * 36)
    img.filepath_raw = os.path.join(FIX, "out.png")
    img.file_format = "PNG"
    img.save()
    bpy.ops.export_scene.gltf(filepath=os.path.join(FIX, "out.glb"), export_format="GLB")
    try:  # a tiny real video, if this Blender build has FFmpeg
        r = scene.render
        r.resolution_x, r.resolution_y, r.resolution_percentage = 64, 36, 100
        scene.frame_start, scene.frame_end = 1, 3
        scene.render.engine = "CYCLES"
        scene.cycles.samples = 1
        if hasattr(r.image_settings, "media_type"):
            r.image_settings.media_type = "VIDEO"
        r.image_settings.file_format = "FFMPEG"
        r.ffmpeg.format = "MPEG4"
        r.ffmpeg.codec = "H264"
        r.filepath = os.path.join(FIX, "out.mp4")
        bpy.ops.render.render(animation=True)
        if hasattr(r.image_settings, "media_type"):
            r.image_settings.media_type = "IMAGE"
        r.image_settings.file_format = "PNG"
    except Exception as e:
        print("video fixture unavailable:", e)
    found = [f for f in os.listdir(FIX) if f.endswith(".mp4")]
    if found and found[0] != "out.mp4":
        os.rename(os.path.join(FIX, found[0]), os.path.join(FIX, "out.mp4"))
    return os.path.isfile(os.path.join(FIX, "out.mp4"))


def pump(addon, timeout=240):
    """Stand in for Blender's timer loop until the running job finishes."""
    end = time.time() + timeout
    time.sleep(0.05)
    while time.time() < end:
        addon._pump()
        if not addon._state["busy"] and addon._main_queue.empty():
            return
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def run_flow(addon, mock, label, has_video):
    p = bpy.context.scene.artlist
    ops = bpy.ops.artlist

    ops.connect(); pump(addon)
    check(label + " connect shows credits", p.account == "Test Plan: 1,234 credits", p.account + " | " + p.status)

    p.mode, p.source = "IMAGE", "NONE"
    ops.refresh_models(); pump(addon)
    items = [i.identifier for i in p.bl_rna.properties["model_image"].enum_items] or \
        [t[0] for t in addon._model_items_for("IMAGE")(p, bpy.context)]
    check(label + " text-only model list", items == ["AUTO", "G10", "G11"], str(items))
    p.source = "FILE"
    items = [t[0] for t in addon._model_items_for("IMAGE")(p, bpy.context)]
    check(label + " reference model list drops text-only models", items == ["AUTO", "G10"], str(items))
    names = [t[1] for t in addon._model_items_for("IMAGE")(p, bpy.context)]
    check(label + " model labels are group names", names[1] == "Alpha", str(names))

    p.model_image = "G10"
    ops.load_settings(); pump(addon)
    keys = [s.key for s in p.settings]
    check(label + " settings exclude media/prompt", keys == ["aspect_ratio", "num_images"], str(keys))
    check(label + " default option selected", p.settings_dict() == {"aspect_ratio": "16:9"}, str(p.settings_dict()))
    p.settings[1].value = "2"
    check(label + " typed setting values", p.settings_dict() == {"aspect_ratio": "16:9", "num_images": 2})

    # image-to-image from a file: upload -> generate -> wait (SSE) -> download -> plane
    p.source_file, p.prompt = os.path.join(FIX, "out.png"), "make it night"
    p.image_as_plane, p.image_to_active = True, True
    cube = bpy.data.objects.get("Cube")
    bpy.context.view_layer.objects.active = cube
    before = set(bpy.data.objects)
    mock.calls.clear()
    ops.quote(); pump(addon)
    check(label + " quote", p.cost == "12 credits", p.cost + " | " + p.status)
    ops.generate(); pump(addon)
    gen = [a for n, a in mock.calls if n == "generate_image"]
    check(label + " generate args", gen and gen[-1].get("modelGroupId") == 10 and gen[-1]["settings"] == {"aspect_ratio": "16:9", "num_images": 2}
          and gen[-1]["input"]["assetId"].startswith("asset-") and "confirmCost" not in gen[-1], str(gen))
    check(label + " reference bytes uploaded", any(len(b) > 50 for b in mock.uploads.values()))
    new = [o for o in bpy.data.objects if o not in before]
    check(label + " image plane added", len(new) == 1 and new[0].type == "MESH" and p.status.startswith("Done"), p.status)
    if new:
        tex = [n for n in new[0].data.materials[0].node_tree.nodes if n.type == "TEX_IMAGE"]
        check(label + " plane textured with result", tex and tex[0].image and tuple(tex[0].image.size) == (64, 36))
        check(label + " plane keeps aspect", abs(new[0].dimensions.y / new[0].dimensions.x - 36 / 64) < 1e-4)
    if cube:
        check(label + " applied to active object", any(
            n.type == "TEX_IMAGE" for m in cube.data.materials if m for n in m.node_tree.nodes))
    check(label + " history recorded", len(p.history) == 1 and os.path.isfile(p.history[0].path))

    # cost confirmation gate
    p.source, p.prompt, p.image_to_active = "NONE", "expensive castle", False
    mock.calls.clear()
    count = len(bpy.data.objects)
    ops.generate(); pump(addon)
    check(label + " high cost stops for approval", addon._state["pending"] is not None and "500" in p.status
          and len(bpy.data.objects) == count, p.status)
    ops.confirm_cost(); pump(addon)
    gen = [a for n, a in mock.calls if n == "generate_image"]
    check(label + " approval resends with confirmCost", len(gen) == 2 and gen[1].get("confirmCost") is True
          and len(bpy.data.objects) == count + 1, p.status)

    # reference rendered from the scene camera
    p.source, p.prompt = "RENDER", "stylize"
    mock.uploads.clear()
    ops.generate(); pump(addon)
    check(label + " render used as reference", any(b[:4] == b"\x89PNG" for b in mock.uploads.values()), p.status)

    # text-to-3D: GLB imported at the cursor
    p.mode, p.source, p.prompt = "MODEL3D", "NONE", "a chair"
    bpy.context.scene.cursor.location = (5.0, 0.0, 0.0)
    before = set(bpy.data.objects)
    ops.generate(); pump(addon)
    new = [o for o in bpy.data.objects if o not in before]
    check(label + " GLB imported", any(o.type == "MESH" for o in new), p.status)
    roots = [o for o in new if o.parent is None]
    check(label + " placed at 3D cursor", roots and all(abs(o.location.x - 5.0) < 6.0 for o in roots) and
          any(abs(o.location.x - 5.0) < 1e-4 for o in roots), str([tuple(o.location) for o in roots]))
    bpy.context.scene.cursor.location = (0.0, 0.0, 0.0)

    # image-to-video: strip in the Sequencer
    if has_video:
        p.mode, p.source, p.prompt = "VIDEO", "FILE", "slow push in"
        p.video_to_sequencer, p.video_as_plane = True, False
        ops.generate(); pump(addon)
        ed = bpy.context.scene.sequence_editor
        strips = list(getattr(ed, "strips", None) or ed.sequences) if ed else []
        check(label + " video strip added", len(strips) >= 1 and strips[-1].type == "MOVIE", p.status)


def main():
    has_video = make_fixtures()
    mock, server = mock_artlist.start(FIX)
    bpy.context.preferences.system.use_online_access = True
    addon_utils.enable("artlist_blender", default_set=True)
    import artlist_blender as addon
    check("add-on registers", hasattr(bpy.types.Scene, "artlist") and hasattr(bpy.ops.artlist, "generate"))
    prefs = bpy.context.preferences.addons["artlist_blender"].preferences
    prefs.output_dir = os.path.join(WORK, "out")
    bpy.context.scene.render.engine = "CYCLES"
    bpy.context.scene.cycles.samples = 1
    bpy.context.scene.cycles.device = "CPU"
    bpy.context.scene.render.resolution_x, bpy.context.scene.render.resolution_y = 64, 36

    # --- direct backend: OAuth (PKCE + loopback) then MCP ---
    prefs.backend, prefs.mcp_url = "DIRECT", mock.base + "/mcp"
    prefs.client_id, prefs.redirect_port = "test-client", free_port()
    addon._oauth(prefs).logout()

    def fake_browser(url):
        def visit():
            try:
                urllib.request.urlopen(url).read()
            except Exception:
                pass  # the "browser" landed on an error page
        threading.Thread(target=visit, daemon=True).start()
    addon.webbrowser.open = fake_browser
    run_flow(addon, mock, "[direct]", has_video)
    check("[direct] expired token was refreshed", "tok2" in mock.tokens and "tok1" not in mock.tokens)

    prefs.client_id = "someone-else"
    addon._oauth(prefs).logout()
    # Artlist shows an error page and never redirects back, so the user cancels the wait.
    bpy.ops.artlist.connect()
    time.sleep(1.0)
    check("[direct] rejected client keeps waiting, cancellable", addon._state["busy"])
    bpy.ops.artlist.cancel(); pump(addon)
    check("[direct] cancelled sign-in reports it", "cancelled" in bpy.context.scene.artlist.status,
          bpy.context.scene.artlist.status)

    # --- Claude Code bridge: the real CLI relays calls to the mock ---
    if "--cli" in sys.argv:
        cfg = os.path.join(WORK, "mcp.json")
        with open(cfg, "w") as f:
            json.dump({"mcpServers": {"artlist": {"type": "http", "url": mock.base + "/mcp",
                                                  "headers": {"Authorization": "Bearer static-test"}}}}, f)
        prefs.backend, prefs.cli_server = "CLAUDE_CLI", "artlist"
        prefs.cli_extra = "--mcp-config %s --strict-mcp-config" % cfg
        for o in [o for o in bpy.data.objects if o.name.startswith("artlist_")]:
            bpy.data.objects.remove(o)
        bpy.context.scene.artlist.history.clear()
        bpy.context.scene.artlist.account = ""
        addon._state["models"].clear()
        run_flow(addon, mock, "[claude-cli]", has_video)

    addon_utils.disable("artlist_blender", default_set=True)
    check("add-on unregisters", not hasattr(bpy.types.Scene, "artlist"))
    server.shutdown()
    failed = [n for n, ok in results if not ok]
    print("\n%d passed, %d failed" % (len(results) - len(failed), len(failed)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
