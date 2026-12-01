"""Blender side of the Claude bridge: a local socket server that runs commands on the main thread.

bridge_server.py (started by Claude) connects here. The server listens on 127.0.0.1 only and
requires the token written to ~/.artlist_blender/bridge.json (readable by the current user only).
"""
import contextlib
import io
import json
import os
import secrets
import shlex
import socketserver
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request

import bpy

INFO_PATH = os.path.join(os.path.expanduser("~"), ".artlist_blender", "bridge.json")
_EXT_KIND = {".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image",
             ".mp4": "video", ".mov": "video", ".webm": "video", ".glb": "model3d", ".gltf": "model3d"}
_srv = {"server": None, "token": "", "port": 0, "allow_python": True}


def _addon():
    return sys.modules[__package__]


def running():
    return _srv["server"] is not None


def on_main(fn, timeout=300):
    """Run fn on Blender's main thread and return its result (called from a socket thread)."""
    done, box = threading.Event(), {}

    def run():
        try:
            box["result"] = fn()
        except Exception as e:
            box["error"] = "%s: %s" % (type(e).__name__, e)
        done.set()

    _addon()._on_main(run)
    if not done.wait(timeout):
        raise RuntimeError("Blender did not respond in time (it may be busy or showing a dialog).")
    if "error" in box:
        raise RuntimeError(box["error"])
    return box["result"]


def _scene():
    win = bpy.context.window or next(iter(bpy.context.window_manager.windows), None)
    return win.scene if win else bpy.context.scene or bpy.data.scenes[0]


def _vec(v):
    return [round(x, 4) for x in v]


# ---- commands (main thread) -------------------------------------------------

def cmd_get_scene_info(args):
    scene = _scene()
    view_layer = bpy.context.view_layer
    objects = [{"name": o.name, "type": o.type, "location": _vec(o.location),
                "visible": not o.hide_viewport and not o.hide_get(), "parent": o.parent.name if o.parent else None}
               for o in list(scene.objects)[:300]]
    active = view_layer.objects.active if view_layer else None
    return {
        "file": bpy.data.filepath or "(unsaved)", "scene": scene.name, "render_engine": scene.render.engine,
        "resolution": [scene.render.resolution_x, scene.render.resolution_y],
        "frame": scene.frame_current, "frame_range": [scene.frame_start, scene.frame_end],
        "camera": scene.camera.name if scene.camera else None, "cursor": _vec(scene.cursor.location),
        "active_object": active.name if active else None,
        "selected": [o.name for o in scene.objects if o.select_get()],
        "object_count": len(scene.objects), "objects": objects,
        "collections": [c.name for c in bpy.data.collections],
    }


def cmd_get_object_info(args):
    obj = bpy.data.objects.get(args.get("name", ""))
    if obj is None:
        raise RuntimeError("No object named %r." % args.get("name"))
    info = {"name": obj.name, "type": obj.type, "location": _vec(obj.location),
            "rotation_euler": _vec(obj.rotation_euler), "scale": _vec(obj.scale), "dimensions": _vec(obj.dimensions),
            "parent": obj.parent.name if obj.parent else None, "children": [c.name for c in obj.children],
            "collections": [c.name for c in obj.users_collection],
            "modifiers": [{"name": m.name, "type": m.type} for m in obj.modifiers],
            "materials": [s.material.name for s in obj.material_slots if s.material]}
    if obj.type == "MESH":
        info["mesh"] = {"vertices": len(obj.data.vertices), "edges": len(obj.data.edges),
                        "polygons": len(obj.data.polygons)}
    return info


def cmd_execute_python(args):
    if not _srv["allow_python"]:
        raise RuntimeError("Python execution is turned off in the add-on preferences.")
    namespace = {"bpy": bpy, "__name__": "__artlist_bridge__"}
    out = io.StringIO()
    override = _addon()._view3d_override()
    with contextlib.redirect_stdout(out):
        code = compile(args.get("code", ""), "<claude>", "exec")
        if override:
            with bpy.context.temp_override(**override):
                exec(code, namespace)
        else:
            exec(code, namespace)
    try:
        bpy.ops.ed.undo_push(message="Claude: Python")
    except Exception:
        pass
    result = namespace.get("result")
    return {"stdout": out.getvalue()[-8000:], "result": None if result is None else repr(result)[:4000]}


def cmd_capture_viewport(args):
    addon = _addon()
    override = addon._view3d_override()
    if not override:
        raise RuntimeError("No 3D Viewport is open in Blender.")
    max_size = max(64, min(int(args.get("max_size") or 1024), 4096))
    path = os.path.join(tempfile.gettempdir(), "artlist_bridge_view_%d.png" % int(time.time() * 1000))
    with bpy.context.temp_override(**override):
        try:
            bpy.ops.render.opengl(view_context=True)
            addon._save_render_result(override["window"].scene, path)
        except Exception as first:
            try:
                bpy.ops.screen.screenshot_area(filepath=path)
            except Exception:
                raise RuntimeError("Could not capture the 3D Viewport: %s" % str(first).strip())
    image = bpy.data.images.load(path)
    try:
        w, h = image.size
        if max(w, h) > max_size:
            f = max_size / max(w, h)
            w, h = max(1, int(w * f)), max(1, int(h * f))
            image.scale(w, h)
            image.filepath_raw, image.file_format = path, "PNG"
            image.save()
    finally:
        bpy.data.images.remove(image)
    return {"path": path, "width": w, "height": h}


def _import_on_main(path, kind, args):
    addon = _addon()
    scene = _scene()
    active = bpy.context.view_layer.objects.active if bpy.context.view_layer else None
    job = {"kind": kind, "prompt": args.get("name") or os.path.basename(path), "generation_id": "",
           "stem": args.get("name") or os.path.splitext(os.path.basename(path))[0],
           "image_as_plane": bool(args.get("as_plane", kind == "image" and not args.get("to_active_object"))),
           "image_to_active": bool(args.get("to_active_object", False)),
           "video_to_sequencer": bool(args.get("to_sequencer", True)),
           "video_as_plane": bool(args.get("as_plane", False)),
           "active_object": active.name if active else ""}
    before = set(bpy.data.objects)
    addon.import_results(scene, job, [path])
    addon._redraw()
    return {"file": path, "kind": kind, "new_objects": [o.name for o in bpy.data.objects if o not in before]}


def import_asset(args):
    """Runs on the socket thread: download first, then import on the main thread."""
    source = str(args.get("source") or "")
    is_url = source.startswith(("http://", "https://"))
    ext = os.path.splitext(urllib.parse.urlsplit(source).path if is_url else source)[1].lower()
    kind = args.get("kind") or _EXT_KIND.get(ext)
    if kind not in ("image", "video", "model3d"):
        raise RuntimeError("Could not tell what kind of file this is; pass kind = image, video or model3d.")
    if is_url:
        addon = _addon()
        out_dir = on_main(lambda: addon._output_dir(addon._prefs()))
        os.makedirs(out_dir, exist_ok=True)
        if _EXT_KIND.get(ext) != kind:
            ext = {"image": ".png", "video": ".mp4", "model3d": ".glb"}[kind]
        path = os.path.join(out_dir, "claude_%s_%s%s" % (kind, time.strftime("%Y%m%d_%H%M%S"), ext))
        req = urllib.request.Request(source, headers={"User-Agent": "artlist-blender/0.2"})
        with urllib.request.urlopen(req, timeout=600) as r, open(path, "wb") as f:
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                f.write(chunk)
    else:
        path = os.path.abspath(os.path.expanduser(source))
        if not os.path.isfile(path):
            raise RuntimeError("File not found: %s" % path)
    return on_main(lambda: _import_on_main(path, kind, args))


_MAIN_COMMANDS = {"get_scene_info": cmd_get_scene_info, "get_object_info": cmd_get_object_info,
                  "execute_python": cmd_execute_python, "capture_viewport": cmd_capture_viewport}


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            msg = json.loads(self.rfile.readline().decode("utf-8"))
            if not secrets.compare_digest(str(msg.get("token", "")), _srv["token"]):
                raise RuntimeError("Bad bridge token.")
            command, args = msg.get("command"), msg.get("args") or {}
            if command == "import_asset":
                result = import_asset(args)
            elif command in _MAIN_COMMANDS:
                fn = _MAIN_COMMANDS[command]
                result = on_main(lambda: fn(args))
            else:
                raise RuntimeError("Unknown command: %s" % command)
            reply = {"ok": True, "result": result}
        except Exception as e:
            reply = {"ok": False, "error": str(e) or type(e).__name__}
        try:
            self.wfile.write((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
        except OSError:
            pass


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def start(port, allow_python=True):
    if running():
        return
    server = _Server(("127.0.0.1", int(port)), _Handler)  # raises OSError if the port is taken
    token = secrets.token_urlsafe(32)
    os.makedirs(os.path.dirname(INFO_PATH), exist_ok=True)
    fd = os.open(INFO_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"port": server.server_address[1], "token": token, "pid": os.getpid()}, f)
    _srv.update(server=server, token=token, port=server.server_address[1], allow_python=bool(allow_python))
    threading.Thread(target=server.serve_forever, daemon=True).start()


def stop():
    server = _srv["server"]
    if server is None:
        return
    _srv.update(server=None, token="", port=0)
    server.shutdown()
    server.server_close()
    try:
        os.remove(INFO_PATH)
    except OSError:
        pass


def setup_command(as_json=False):
    """What the user gives Claude Code (a shell command) or Claude Desktop (a config entry)."""
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bridge_server.py")
    python = sys.executable
    if as_json:
        return json.dumps({"mcpServers": {"blender": {"command": python, "args": [script]}}}, indent=2)
    quote = (lambda s: '"%s"' % s) if os.name == "nt" else shlex.quote
    return "claude mcp add --scope user blender -- %s %s" % (quote(python), quote(script))


# ---- UI ---------------------------------------------------------------------

class ARTLIST_OT_bridge_toggle(bpy.types.Operator):
    bl_idname = "artlist.bridge_toggle"
    bl_label = "Start / Stop Bridge"
    bl_description = "Let Claude on this computer see and edit the open scene through a local connection"

    def execute(self, context):
        if running():
            stop()
            return {"FINISHED"}
        prefs = _addon()._prefs(context)
        try:
            start(prefs.bridge_port, prefs.bridge_allow_python)
        except OSError as e:
            self.report({"ERROR"}, "Could not start the bridge on port %d: %s" % (prefs.bridge_port, e))
            return {"CANCELLED"}
        return {"FINISHED"}


class ARTLIST_OT_bridge_copy(bpy.types.Operator):
    bl_idname = "artlist.bridge_copy"
    bl_label = "Copy Setup"
    bl_description = "Copy what Claude needs to connect to this Blender"
    as_json: bpy.props.BoolProperty()

    def execute(self, context):
        context.window_manager.clipboard = setup_command(self.as_json)
        self.report({"INFO"}, "Copied. " + ("Paste it into Claude Desktop's MCP config." if self.as_json
                                            else "Run it once in a terminal."))
        return {"FINISHED"}


class ARTLIST_PT_bridge(bpy.types.Panel):
    bl_idname = "ARTLIST_PT_bridge"
    bl_label = "Claude Bridge"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Artlist"
    bl_parent_id = "ARTLIST_PT_main"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        col = self.layout.column()
        if running():
            col.label(text="Running on 127.0.0.1:%d" % _srv["port"], icon="CHECKMARK")
            col.operator("artlist.bridge_toggle", text="Stop", icon="PAUSE")
        else:
            col.label(text="Stopped", icon="DOT")
            col.operator("artlist.bridge_toggle", text="Start", icon="PLAY")
        row = col.row(align=True)
        row.operator("artlist.bridge_copy", text="Copy Claude Code command").as_json = False
        row.operator("artlist.bridge_copy", text="", icon="COPYDOWN").as_json = True


_classes = (ARTLIST_OT_bridge_toggle, ARTLIST_OT_bridge_copy, ARTLIST_PT_bridge)


def _autostart():
    try:
        prefs = _addon()._prefs()
        if prefs.bridge_autostart and not running():
            start(prefs.bridge_port, prefs.bridge_allow_python)
    except Exception as e:
        print("[Artlist] bridge autostart failed:", repr(e))
    return None


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.app.timers.register(_autostart, first_interval=1.0)


def unregister():
    stop()
    if bpy.app.timers.is_registered(_autostart):
        bpy.app.timers.unregister(_autostart)
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
