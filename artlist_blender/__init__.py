"""Artlist for Blender (unofficial, personal use).

Generate images, video and 3D models with your own Artlist account from the 3D Viewport
sidebar, using the viewport or a render as the reference, and bring the results back
into the open scene.
"""
import json
import os
import queue
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser

import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatVectorProperty, IntProperty,
                       PointerProperty, StringProperty)

from . import bridge, mcp, overlay
from .api import Artlist, group_models
from .backend import ArtlistError, ClaudeCliBackend, DirectBackend, cli_env

bl_info = {
    "name": "Artlist for Blender (unofficial)",
    "author": "Personal use",
    "version": (0, 5, 1),
    "blender": (4, 2, 0),
    "location": "3D Viewport > Sidebar > Artlist",
    "description": "Generate images, video and 3D models with your Artlist account",
    "category": "3D View",
}

MODE_KIND = {"IMAGE": "image", "VIDEO": "video", "MODEL3D": "model3d"}

_state = {"busy": False, "cancel": None, "pending": None, "models": {}, "direct": None, "direct_key": None,
          "library": None, "proc": None}
_main_queue = queue.Queue()
_enum_refs = {}  # Blender needs Python to keep dynamic enum strings alive


# ----------------------------------------------------------------------------
# Main-thread plumbing
# ----------------------------------------------------------------------------

def _on_main(fn):
    _main_queue.put(fn)


def _pump():
    while True:
        try:
            fn = _main_queue.get_nowait()
        except queue.Empty:
            break
        try:
            fn()
        except Exception as e:  # keep the timer alive
            print("[Artlist] UI update failed:", repr(e))
    return 0.25


def _redraw():
    wm = bpy.context.window_manager
    for win in (wm.windows if wm else []):
        for area in win.screen.areas:
            if area.type in {"VIEW_3D", "IMAGE_EDITOR", "SEQUENCE_EDITOR"}:
                area.tag_redraw()


def _props(scene_name):
    scene = bpy.data.scenes.get(scene_name)
    return scene.artlist if scene else None


def _set_status(scene_name, text):
    def apply():
        p = _props(scene_name)
        if p:
            p.status = text
        _redraw()
    _on_main(apply)


def _spawn(scene, label, work, done=None):
    """Run work(cancel_event) on a thread; done(result) and status updates happen on the main thread."""
    if _state["busy"]:
        return False
    name = scene.name
    cancel = threading.Event()
    _state.update(busy=True, cancel=cancel)
    scene.artlist.status = label

    def run():
        try:
            result = work(cancel)
        except ArtlistError as e:
            outcome, result = "Error: %s" % e, None
        except Exception as e:
            outcome, result = "Error: %r" % (e,), None
        else:
            outcome = None

        def finish():
            _state.update(busy=False, cancel=None)
            p = _props(name)
            if outcome is None and done:
                try:
                    text = done(result)
                except Exception as e:
                    text = "Error: %r" % (e,)
            else:
                text = outcome or ""
            if p and text is not None:
                p.status = text
            _redraw()
        _on_main(finish)

    threading.Thread(target=run, daemon=True).start()
    return True


# ----------------------------------------------------------------------------
# Preferences and backend
# ----------------------------------------------------------------------------

class ArtlistPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    backend: EnumProperty(
        name="Connection",
        items=[("CLAUDE_CLI", "Claude Code bridge", "Use the Claude Code CLI on this computer as the Artlist MCP client"),
               ("DIRECT", "Direct sign-in", "Sign in to Artlist in the browser (needs an OAuth client ID that Artlist accepts)")],
        default="CLAUDE_CLI")
    claude_path: StringProperty(name="Claude CLI", subtype="FILE_PATH",
                                description="Path to the claude executable. Empty = find it on PATH")
    cli_server: StringProperty(name="MCP server name", default="artlist",
                               description="Name of the Artlist server in 'claude mcp list'")
    cli_model: StringProperty(name="Relay model", default="haiku",
                              description="Claude model used only to relay tool calls")
    cli_extra: StringProperty(name="Extra CLI arguments", default="")
    mcp_url: StringProperty(name="MCP endpoint", default="https://mcp.artlist.io/mcp")
    client_id: StringProperty(name="OAuth client ID",
                              description="A client ID issued by Artlist, or the HTTPS URL of your client metadata document")
    client_secret: StringProperty(name="Client secret", subtype="PASSWORD",
                                  description="Only if Artlist issued one with the client ID")
    redirect_port: IntProperty(name="Redirect port", default=8765, min=1024, max=65535,
                               description="Sign-in returns to http://127.0.0.1:<port>/callback")
    output_dir: StringProperty(name="Output folder", subtype="DIR_PATH",
                               description="Where results are saved. Empty = an 'artlist' folder next to the .blend file")
    show_bar: BoolProperty(name="Prompt bar in the viewport", default=True,
                           description="Show the floating Artlist bar at the bottom of 3D Viewports")
    accent: FloatVectorProperty(name="Accent color", subtype="COLOR_GAMMA", size=3, min=0.0, max=1.0,
                                default=(1.0, 0.855, 0.165),  # Artlist yellow, #FFDA2A
                                description="Highlight color of the bar: the Generate button, the active tab and selections")
    scene_model: StringProperty(name="Scene builder model", default="sonnet",
                                description="Claude model that builds scenes (haiku, sonnet, opus or a model ID)")
    bridge_port: IntProperty(name="Bridge port", default=9877, min=1024, max=65535)
    bridge_allow_python: BoolProperty(name="Let Claude run Python in Blender", default=True,
                                      description="Needed for Claude to build or edit the scene. Takes effect when the bridge starts")
    bridge_autostart: BoolProperty(name="Start bridge with Blender", default=False)

    def draw(self, context):
        col = self.layout.column()
        col.use_property_split = True
        col.prop(self, "backend")
        if self.backend == "CLAUDE_CLI":
            col.prop(self, "claude_path")
            row = col.row(align=True)
            row.prop(self, "cli_server")
            row.operator("artlist.detect_server", text="", icon="VIEWZOOM")
            col.prop(self, "cli_model")
            col.prop(self, "cli_extra")
        else:
            col.prop(self, "mcp_url")
            col.prop(self, "client_id")
            col.prop(self, "client_secret")
            col.prop(self, "redirect_port")
            col.label(text="Redirect URI to register: http://127.0.0.1:%d/callback" % self.redirect_port)
        col.separator()
        col.prop(self, "output_dir")
        col.prop(self, "show_bar")
        col.prop(self, "accent")
        col.prop(self, "scene_model")
        col.separator()
        col.label(text="Claude Bridge")
        col.prop(self, "bridge_port")
        col.prop(self, "bridge_allow_python")
        col.prop(self, "bridge_autostart")


def _prefs(context=None):
    return (context or bpy.context).preferences.addons[__package__].preferences


def _config_dir():
    try:
        if __package__.startswith("bl_ext."):
            return bpy.utils.extension_path_user(__package__, create=True)
    except Exception:
        pass
    return bpy.utils.user_resource("CONFIG", path="artlist_blender", create=True)


def _oauth(prefs):
    store = mcp.TokenStore(os.path.join(_config_dir(), "tokens.json"))
    return mcp.OAuth(prefs.mcp_url, prefs.client_id.strip(), store,
                     client_secret=prefs.client_secret, redirect_port=prefs.redirect_port)


def _backend(prefs):
    """Build the backend on the main thread (preferences must not be read from workers)."""
    if not getattr(bpy.app, "online_access", True):
        raise ArtlistError("Online access is disabled. Enable Preferences > System > Network > Allow Online Access.")
    if prefs.backend == "CLAUDE_CLI":
        return ClaudeCliBackend(bpy.path.abspath(prefs.claude_path) if prefs.claude_path else "",
                                prefs.cli_server, prefs.cli_model, shlex.split(prefs.cli_extra))
    key = (prefs.mcp_url, prefs.client_id, prefs.client_secret, prefs.redirect_port)
    if _state["direct_key"] != key:
        _state["direct"] = DirectBackend(prefs.mcp_url, _oauth(prefs))
        _state["direct_key"] = key
    return _state["direct"]


def _output_dir(prefs):
    if prefs.output_dir:
        return bpy.path.abspath(prefs.output_dir)
    if bpy.data.filepath:
        return os.path.join(os.path.dirname(bpy.data.filepath), "artlist")
    return os.path.join(tempfile.gettempdir(), "artlist_blender")


# ----------------------------------------------------------------------------
# Properties
# ----------------------------------------------------------------------------

def _keep(key, items):
    _enum_refs[key] = items
    return items


def _setting_items(self, context):
    try:
        options = json.loads(self.options_json or "[]")
    except ValueError:
        options = []
    return _keep("setting:" + self.options_json,
                 [(str(i), str(label), "") for i, (_value, label) in enumerate(options)] or [("0", "-", "")])


class ArtlistSetting(bpy.types.PropertyGroup):
    key: StringProperty()
    label: StringProperty()
    type: StringProperty()
    options_json: StringProperty()  # [[value, label], ...]
    value: StringProperty(name="Value")
    choice: EnumProperty(name="Value", items=_setting_items)

    def resolved(self):
        """(has_value, value) as it should be sent to Artlist."""
        if self.options_json:
            options = json.loads(self.options_json)
            idx = int(self.choice) if self.choice.isdigit() else 0
            return (True, options[idx][0]) if idx < len(options) else (False, None)
        text = self.value.strip()
        if not text:
            return False, None
        if self.type != "free_text":
            try:
                return True, json.loads(text)
            except ValueError:
                pass
        return True, text


class ArtlistHistoryItem(bpy.types.PropertyGroup):
    kind: StringProperty()
    prompt: StringProperty()
    path: StringProperty()
    generation_id: StringProperty()


def _model_items_for(mode):
    def items(self, context):
        groups = _state["models"].get((MODE_KIND[mode], self.source != "NONE"), [])
        return _keep("models:%s:%s" % (mode, self.source != "NONE"),
                     [("AUTO", "Auto (Artlist default)", "Let Artlist pick the model", 0)] +
                     [("G%d" % g["id"], g["label"], "", g["id"]) for g in groups])
    return items


def _clear_settings(self, context):
    self.settings.clear()
    self.cost = ""
    if self.bar_tab in MODE_KIND and self.bar_tab != self.mode:
        self.bar_tab = self.mode
    _redraw()


def _redraw_bar(self, context):
    _redraw()


def _on_tab(self, context):
    if self.bar_tab in MODE_KIND and self.mode != self.bar_tab:
        self.mode = self.bar_tab
    _redraw()


class ArtlistProps(bpy.types.PropertyGroup):
    mode: EnumProperty(name="Mode", update=_clear_settings, items=[
        ("IMAGE", "Image", "Generate or restyle an image", "IMAGE_DATA", 0),
        ("VIDEO", "Video", "Generate a video, optionally from a start frame", "FILE_MOVIE", 1),
        ("MODEL3D", "3D", "Generate a textured 3D model", "MESH_MONKEY", 2)])
    bar_tab: EnumProperty(name="Tab", update=_on_tab, default="IMAGE", items=[
        ("SCENE", "Scene builder", "Build a scene from a description"), ("MODEL3D", "3D Model", ""),
        ("IMAGE", "Image", ""), ("VIDEO", "Video", ""), ("ASSET", "Asset", "Browse and place generated assets")])
    prompt: StringProperty(name="Prompt", description="What to generate", update=_redraw_bar)
    source: EnumProperty(name="Reference", update=_clear_settings, items=[
        ("NONE", "None (text only)", "Generate from the prompt alone"),
        ("VIEWPORT", "Viewport", "Capture the 3D Viewport as it looks now"),
        ("RENDER", "Render", "Render the current frame with the scene camera"),
        ("IMAGE", "Image", "Use an image already loaded in Blender"),
        ("FILE", "File", "Use an image file from disk")])
    source_image: PointerProperty(name="Image", type=bpy.types.Image, update=_redraw_bar)
    source_file: StringProperty(name="File", subtype="FILE_PATH")
    model_image: EnumProperty(name="Model", items=_model_items_for("IMAGE"), update=_clear_settings)
    model_video: EnumProperty(name="Model", items=_model_items_for("VIDEO"), update=_clear_settings)
    model_3d: EnumProperty(name="Model", items=_model_items_for("MODEL3D"), update=_clear_settings)
    settings: CollectionProperty(type=ArtlistSetting)
    image_as_plane: BoolProperty(name="Add as plane", default=True,
                                 description="Add the result as a textured plane at the 3D cursor")
    image_to_active: BoolProperty(name="Apply to active object", default=False,
                                  description="Use the result as the Base Color texture of the active object")
    video_to_sequencer: BoolProperty(name="Add to Sequencer", default=True)
    video_as_plane: BoolProperty(name="Add as plane", default=False,
                                 description="Add the video as a textured plane at the 3D cursor")
    status: StringProperty(name="Status")
    account: StringProperty(name="Account")
    cost: StringProperty(name="Cost")
    history: CollectionProperty(type=ArtlistHistoryItem)

    def model_prop(self):
        return {"IMAGE": "model_image", "VIDEO": "model_video", "MODEL3D": "model_3d"}[self.mode]

    def group_id(self):
        ident = getattr(self, self.model_prop())  # '' when the saved model is not in the current list
        return int(ident[1:]) if ident.startswith("G") else 0

    def settings_dict(self):
        out = {}
        for s in self.settings:
            has, value = s.resolved()
            if has:
                out[s.key] = value
        return out


# ----------------------------------------------------------------------------
# Scene input / output
# ----------------------------------------------------------------------------

def _save_render_result(scene, path):
    result = bpy.data.images.get("Render Result")
    if result is None:
        raise ArtlistError("Blender produced no render result.")
    _save_image_png(scene, result, path)


def _save_image_png(scene, image, path):
    settings = scene.render.image_settings
    saved = {a: getattr(settings, a) for a in ("media_type", "file_format", "color_mode") if hasattr(settings, a)}
    try:
        if "media_type" in saved:
            settings.media_type = "IMAGE"
        settings.file_format = "PNG"
        settings.color_mode = "RGB"
        image.save_render(path, scene=scene)
    finally:
        for a, v in saved.items():
            try:
                setattr(settings, a, v)
            except Exception:
                pass
    if not os.path.isfile(path):
        raise ArtlistError("Could not save the reference image.")


def capture_reference(context, p):
    """Write the chosen reference to a PNG (main thread) and return its path, or None."""
    if p.source == "NONE":
        return None
    scene = context.scene
    path = os.path.join(tempfile.gettempdir(), "artlist_blender_ref_%d.png" % int(time.time() * 1000))
    if p.source == "VIEWPORT":
        if context.area is None or context.area.type != "VIEW_3D":
            raise ArtlistError("Run this from a 3D Viewport to capture it.")
        bpy.ops.render.opengl(view_context=True)
        _save_render_result(scene, path)
    elif p.source == "RENDER":
        if scene.camera is None:
            raise ArtlistError("The scene has no camera to render from.")
        bpy.ops.render.render()
        _save_render_result(scene, path)
    elif p.source == "IMAGE":
        if p.source_image is None:
            raise ArtlistError("Pick a reference image.")
        _save_image_png(scene, p.source_image, path)
    else:
        src = bpy.path.abspath(p.source_file)
        if not os.path.isfile(src):
            raise ArtlistError("Reference file not found.")
        return src
    return path


def _image_material(name, image):
    mat = bpy.data.materials.new(name)
    if mat.node_tree is None:
        mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        nodes.clear()
        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        out = nodes.new("ShaderNodeOutputMaterial")
        out.location = (300, 0)
        links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.location = (bsdf.location.x - 320, bsdf.location.y)
    links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    emission = bsdf.inputs.get("Emission Color") or bsdf.inputs.get("Emission")
    if emission is not None:  # readable without lights
        links.new(tex.outputs["Color"], emission)
        if "Emission Strength" in bsdf.inputs:
            bsdf.inputs["Emission Strength"].default_value = 1.0
    if image.source == "MOVIE":
        tex.image_user.frame_duration = max(1, image.frame_duration)
        tex.image_user.use_auto_refresh = True
    return mat


def add_image_plane(scene, image, name):
    w, h = image.size[0] or 1, image.size[1] or 1
    hx, hy = (1.0, h / w) if w >= h else (w / h, 1.0)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(-hx, -hy, 0), (hx, -hy, 0), (hx, hy, 0), (-hx, hy, 0)], [], [(0, 1, 2, 3)])
    uv = mesh.uv_layers.new(name="UVMap")
    for loop, co in zip(uv.data, ((0, 0), (1, 0), (1, 1), (0, 1))):
        loop.uv = co
    mesh.materials.append(_image_material(name, image))
    obj = bpy.data.objects.new(name, mesh)
    obj.location = scene.cursor.location
    scene.collection.objects.link(obj)
    return obj


def apply_image_to_object(obj, image):
    if obj is None or not hasattr(obj.data, "materials"):
        return False
    mat = obj.active_material
    if mat is None:
        obj.data.materials.append(_image_material(image.name, image))
        return True
    if mat.node_tree is None:
        mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return False
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.location = (bsdf.location.x - 320, bsdf.location.y)
    links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    return True


def add_to_sequencer(scene, path, name):
    if scene.sequence_editor is None:
        scene.sequence_editor_create()
    editor = scene.sequence_editor
    strips = getattr(editor, "strips", None)
    if strips is None:
        strips = editor.sequences
    channel = max([s.channel for s in strips] or [0]) + 1
    return strips.new_movie(name=name, filepath=path, channel=channel, frame_start=scene.frame_current)


def _view3d_override():
    wm = bpy.context.window_manager
    for win in (wm.windows if wm else []):
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                region = next((r for r in area.regions if r.type == "WINDOW"), None)
                if region:
                    return {"window": win, "area": area, "region": region}
    return {}


def import_glb(scene, path):
    before = set(bpy.data.objects)
    override = _view3d_override()
    if override:
        with bpy.context.temp_override(**override):
            bpy.ops.import_scene.gltf(filepath=path)
    else:
        bpy.ops.import_scene.gltf(filepath=path)
    new = [o for o in bpy.data.objects if o not in before]
    for obj in new:
        if obj.parent is None or obj.parent not in new:
            obj.location = obj.location + scene.cursor.location
    return new


def import_results(scene, job, paths):
    """Bring downloaded files into the scene (main thread). Returns a status line."""
    p = scene.artlist
    kind, stem = job["kind"], job["stem"]
    placed = 0
    for path in paths:
        if kind == "model3d":
            placed += len(import_glb(scene, path))
        elif kind == "image":
            image = bpy.data.images.load(path)
            if job["image_as_plane"]:
                add_image_plane(scene, image, stem)
            if job["image_to_active"]:
                apply_image_to_object(bpy.data.objects.get(job["active_object"]), image)
            for win in bpy.context.window_manager.windows:
                for area in win.screen.areas:
                    if area.type == "IMAGE_EDITOR":
                        area.spaces.active.image = image
        else:
            if job["video_to_sequencer"]:
                add_to_sequencer(scene, path, stem)
            if job["video_as_plane"]:
                add_image_plane(scene, bpy.data.images.load(path), stem)
        item = p.history.add()
        item.kind, item.prompt, item.path, item.generation_id = kind, job["prompt"], path, job.get("generation_id", "")
    while len(p.history) > 30:
        p.history.remove(0)
    what = {"image": "image", "video": "video", "model3d": "3D model"}[kind]
    return "Done: %d %s%s saved to %s" % (len(paths), what, "s" if len(paths) != 1 else "", os.path.dirname(paths[0]))


def _describe_cost(result):
    for key in ("cost", "price", "credits"):
        value = result.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return "%s credits" % format(value, ",")
    msg = result.get("message")
    return msg[:160] if isinstance(msg, str) and msg else "see Artlist for the price"


# ----------------------------------------------------------------------------
# Operators
# ----------------------------------------------------------------------------

class _Op(bpy.types.Operator):
    bl_options = {"REGISTER"}

    def fail(self, error):
        self.report({"ERROR"}, str(error))
        return {"CANCELLED"}

    def start(self, context, label, work, done=None):
        if not _spawn(context.scene, label, work, done):
            return self.fail("Artlist is busy with another request.")
        return {"FINISHED"}


def _account_text(bal):
    if bal.get("creditsLeft") is not None:
        return "%s: %s credits" % (bal.get("planName") or "Artlist", format(int(bal["creditsLeft"]), ","))
    if bal.get("freeGenerationsRemaining") is not None:
        return "%s free generations left" % bal["freeGenerationsRemaining"]
    return "Connected"


class ARTLIST_OT_connect(_Op):
    bl_idname = "artlist.connect"
    bl_label = "Connect"
    bl_description = "Connect to Artlist and show the remaining credits"

    def execute(self, context):
        prefs = _prefs(context)
        try:
            backend = _backend(prefs)
        except ArtlistError as e:
            return self.fail(e)
        direct = prefs.backend == "DIRECT"
        name = context.scene.name

        def work(cancel):
            if direct and not backend.oauth.signed_in():
                _set_status(name, "Waiting for sign-in in the browser... (Cancel if the page shows an error)")
                try:
                    backend.oauth.login(webbrowser.open, cancel=cancel)
                except mcp.McpError as e:
                    raise ArtlistError(str(e))
            return Artlist(backend).balance()

        def done(bal):
            _props(name).account = _account_text(bal)
            return ""  # the account chip already shows the result

        return self.start(context, "Connecting...", work, done)


class ARTLIST_OT_logout(_Op):
    bl_idname = "artlist.logout"
    bl_label = "Sign Out"
    bl_description = "Forget the stored Artlist sign-in (direct connection only)"

    def execute(self, context):
        _oauth(_prefs(context)).logout()
        _state.update(direct=None, direct_key=None)
        context.scene.artlist.account = ""
        context.scene.artlist.status = "Signed out."
        return {"FINISHED"}


class ARTLIST_OT_detect_server(_Op):
    bl_idname = "artlist.detect_server"
    bl_label = "Detect Artlist Server"
    bl_description = "Look for the Artlist server in 'claude mcp list'"

    def execute(self, context):
        prefs = _prefs(context)
        try:
            found = ClaudeCliBackend(prefs.claude_path).detect_server()
        except ArtlistError as e:
            return self.fail(e)
        if not found:
            return self.fail("No Artlist server in 'claude mcp list'. Add it first (see README).")
        prefs.cli_server = found
        self.report({"INFO"}, "Found: %s" % found)
        return {"FINISHED"}


class ARTLIST_OT_refresh_models(_Op):
    bl_idname = "artlist.refresh_models"
    bl_label = "Refresh Models"
    bl_description = "Load the model list for this mode from Artlist"

    def execute(self, context):
        try:
            backend = _backend(_prefs(context))
        except ArtlistError as e:
            return self.fail(e)
        kind = MODE_KIND[context.scene.artlist.mode]

        def done(models):
            _state["models"][(kind, True)] = group_models(models, True)
            _state["models"][(kind, False)] = group_models(models, False)
            return "Loaded %d models." % len({m.get("modelGroupId") for m in models})

        return self.start(context, "Loading models...", lambda cancel: Artlist(backend).models(kind), done)


class ARTLIST_OT_load_settings(_Op):
    bl_idname = "artlist.load_settings"
    bl_label = "Load Model Settings"
    bl_description = "Load the selected model's options (aspect ratio, resolution, duration...)"

    def execute(self, context):
        p = context.scene.artlist
        group = p.group_id()
        if not group:
            return self.fail("Pick a specific model first (Auto uses Artlist's defaults).")
        try:
            backend = _backend(_prefs(context))
        except ArtlistError as e:
            return self.fail(e)
        name = context.scene.name

        def done(settings):
            p = _props(name)
            p.settings.clear()
            for s in settings:
                item = p.settings.add()
                item.key = s.get("key") or ""
                item.label = (s.get("label") or item.key).replace("_", " ").capitalize()
                item.type = s.get("type") or ""
                options = s.get("options") or []
                if options:
                    item.options_json = json.dumps([[o.get("value"), str(o.get("label", o.get("value")))] for o in options])
                    default = next((i for i, o in enumerate(options) if o.get("isDefault")), 0)
                    item.choice = str(default)
                elif s.get("default") is not None:
                    item.value = s["default"] if isinstance(s["default"], str) else json.dumps(s["default"])
            return "Loaded %d settings." % len(settings)

        return self.start(context, "Loading settings...", lambda cancel: Artlist(backend).settings(group), done)


def _collect_job(context):
    """Snapshot everything a generation needs from the UI (main thread)."""
    p = context.scene.artlist
    kind = MODE_KIND[p.mode]
    prompt = p.prompt.strip()
    if not prompt and not (kind == "model3d" and p.source != "NONE"):
        raise ArtlistError("Write a prompt first.")
    active = context.active_object
    return {
        "kind": kind, "prompt": prompt, "group": p.group_id(), "settings": p.settings_dict(),
        "ref_path": capture_reference(context, p), "asset_id": None,
        "image_as_plane": p.image_as_plane, "image_to_active": p.image_to_active,
        "video_to_sequencer": p.video_to_sequencer, "video_as_plane": p.video_as_plane,
        "active_object": active.name if active else "",
        "stem": "artlist_%s_%s" % (kind, time.strftime("%Y%m%d_%H%M%S")),
        "out_dir": _output_dir(_prefs(context)),
    }


def _ensure_asset(api, job, scene_name):
    if job["ref_path"] and not job["asset_id"]:
        _set_status(scene_name, "Uploading reference...")
        job["asset_id"] = api.upload_image(job["ref_path"])
    return Artlist.payload(job["kind"], job["prompt"], job["group"], job["settings"], job["asset_id"])


def _start_generation(op, context, job, confirmed):
    try:
        backend = _backend(_prefs(context))
    except ArtlistError as e:
        return op.fail(e)
    name = context.scene.name

    def work(cancel):
        api = Artlist(backend)
        payload = _ensure_asset(api, job, name)
        _set_status(name, "Starting generation...")
        res = api.generate(job["kind"], payload, confirm_cost=confirmed)
        status = str(res.get("status") or "").lower()
        job["warning"] = res.get("_warning", "")
        if status == "confirmation_required":
            return ("confirm", res)
        gen_id = res.get("generationId")
        if not gen_id:
            raise ArtlistError(res.get("message") or "Artlist did not start the generation (%s)." % (status or "no status"))
        job["generation_id"] = gen_id
        price = " (%s)" % _describe_cost(res) if isinstance(res.get("price"), (int, float)) else ""
        _set_status(name, "Generating...%s" % price)
        final = api.wait(gen_id, cancel=cancel,
                         progress=lambda sec: _set_status(name, "Generating... %ds%s" % (sec, price)))
        _set_status(name, "Downloading...")
        return ("files", api.fetch_outputs(final, gen_id, job["kind"], job["out_dir"], job["stem"]))

    def done(result):
        tag, value = result
        if tag == "confirm":
            job["cost_text"] = _describe_cost(value)
            _state["pending"] = job
            return "This generation needs your approval: %s" % job["cost_text"]
        scene = bpy.data.scenes.get(name)
        if not scene:
            return None
        text = import_results(scene, job, value)
        return "%s | Warning: %s" % (text, job["warning"]) if job.get("warning") else text

    return op.start(context, "Preparing...", work, done)


class ARTLIST_OT_generate(_Op):
    bl_idname = "artlist.generate"
    bl_label = "Generate"
    bl_description = "Generate with Artlist using your account's credits"

    def execute(self, context):
        if _state["busy"]:
            return self.fail("Artlist is busy with another request.")
        try:
            job = _collect_job(context)
        except ArtlistError as e:
            return self.fail(e)
        _state["pending"] = None
        return _start_generation(self, context, job, confirmed=False)


class ARTLIST_OT_confirm_cost(_Op):
    bl_idname = "artlist.confirm_cost"
    bl_label = "Approve and Generate"
    bl_description = "Approve the quoted cost and run the generation"

    def execute(self, context):
        job = _state["pending"]
        if not job:
            return self.fail("Nothing is waiting for approval.")
        _state["pending"] = None
        return _start_generation(self, context, job, confirmed=True)


class ARTLIST_OT_discard_pending(_Op):
    bl_idname = "artlist.discard_pending"
    bl_label = "Discard"
    bl_description = "Do not run the generation that is waiting for approval"

    def execute(self, context):
        _state["pending"] = None
        context.scene.artlist.status = "Discarded. No credits were used."
        return {"FINISHED"}


class ARTLIST_OT_quote(_Op):
    bl_idname = "artlist.quote"
    bl_label = "Check Cost"
    bl_description = "Ask Artlist what this generation would cost, without running it"

    def execute(self, context):
        try:
            job = _collect_job(context)
            backend = _backend(_prefs(context))
        except ArtlistError as e:
            return self.fail(e)
        name = context.scene.name

        def work(cancel):
            api = Artlist(backend)
            return api.quote(job["kind"], _ensure_asset(api, job, name))

        def done(res):
            _props(name).cost = _describe_cost(res)
            return "Cost checked."

        return self.start(context, "Checking cost...", work, done)


class ARTLIST_OT_cancel(_Op):
    bl_idname = "artlist.cancel"
    bl_label = "Cancel"
    bl_description = "Stop waiting. A generation that already started may still finish and use credits"

    def execute(self, context):
        if _state["cancel"]:
            _state["cancel"].set()
            context.scene.artlist.status = "Cancelling..."
        proc = _state["proc"]
        if proc is not None and proc.poll() is None:
            proc.terminate()
        return {"FINISHED"}


class ARTLIST_OT_reimport(_Op):
    bl_idname = "artlist.reimport"
    bl_label = "Import Again"
    bl_description = "Bring this saved result into the scene again"
    index: IntProperty()

    def execute(self, context):
        p = context.scene.artlist
        if not 0 <= self.index < len(p.history):
            return {"CANCELLED"}
        item = p.history[self.index]
        if not os.path.isfile(item.path):
            return self.fail("The file is no longer on disk.")
        active = context.active_object
        job = {"kind": item.kind, "prompt": item.prompt, "generation_id": item.generation_id,
               "stem": os.path.splitext(os.path.basename(item.path))[0],
               "image_as_plane": p.image_as_plane, "image_to_active": p.image_to_active,
               "video_to_sequencer": p.video_to_sequencer, "video_as_plane": p.video_as_plane,
               "active_object": active.name if active else ""}
        count = len(p.history)
        import_results(context.scene, job, [item.path])
        while len(p.history) > count:
            p.history.remove(len(p.history) - 1)
        return {"FINISHED"}


SCENE_PROMPT = """You are building a 3D scene inside the Blender file the user has open, using the `blender` MCP tools.

Scene to build: {prompt}

Rules:
- Start with get_scene_info. Never delete, move or edit objects that already exist.
- Build an editable blockout from mesh primitives with execute_python: real-world scale in metres, Z up, ground at Z=0, centred near the 3D cursor.
- Give every object a clear name and put all new objects in a new collection named "{collection}".
- Give parts simple materials with distinct base colors. Add a camera framing the scene and a sun light only if the scene has none.
- Work in a few execute_python calls (not one per object), then check once with get_scene_info.
- Finish with one short sentence saying what you built."""


class ARTLIST_OT_build_scene(_Op):
    bl_idname = "artlist.build_scene"
    bl_label = "Build Scene"
    bl_description = "Let Claude build the described scene here as editable geometry (uses Claude Code, not Artlist credits)"

    def execute(self, context):
        p = context.scene.artlist
        prefs = _prefs(context)
        prompt = p.prompt.strip()
        if not prompt:
            return self.fail("Describe the scene first.")
        if _state["busy"]:
            return self.fail("Artlist is busy with another request.")
        try:
            exe = ClaudeCliBackend(bpy.path.abspath(prefs.claude_path) if prefs.claude_path else "").executable()
        except ArtlistError as e:
            return self.fail(e)
        started_bridge = not bridge.running()
        if started_bridge:
            try:
                bridge.start(prefs.bridge_port, True)
            except OSError as e:
                return self.fail("Could not start the bridge on port %d: %s" % (prefs.bridge_port, e))
        elif not bridge._srv["allow_python"]:
            return self.fail("The bridge is running without Python access. Restart it with Python enabled.")
        name = context.scene.name
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bridge_server.py")
        config = os.path.join(tempfile.gettempdir(), "artlist_scene_builder_mcp.json")
        with open(config, "w", encoding="utf-8") as f:
            json.dump({"mcpServers": {"blender": {"command": sys.executable, "args": [script]}}}, f)
        text = SCENE_PROMPT.format(prompt=prompt, collection="Artlist Scene " + time.strftime("%H%M%S"))
        cmd = [exe, "-p", text, "--output-format", "stream-json", "--verbose", "--model", prefs.scene_model or "sonnet",
               "--mcp-config", config, "--strict-mcp-config", "--allowedTools", "mcp__blender", "ToolSearch"]

        def work(cancel):
            try:
                proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, cwd=os.path.expanduser("~"), env=cli_env(exe))
            except OSError as e:
                raise ArtlistError("Could not run Claude Code: %s" % e)
            _state["proc"] = proc
            steps, summary = 0, ""
            try:
                for raw in proc.stdout:
                    try:
                        ev = json.loads(raw.decode("utf-8", "replace"))
                    except ValueError:
                        continue
                    if not isinstance(ev, dict):
                        continue
                    if ev.get("type") == "result":
                        summary = str(ev.get("result") or "")
                    for block in (ev.get("message") or {}).get("content") or []:
                        if isinstance(block, dict) and block.get("type") == "tool_use" and "blender" in str(block.get("name")):
                            steps += 1
                            _set_status(name, "Building the scene... step %d" % steps)
                proc.wait()
            finally:
                _state["proc"] = None
            if cancel.is_set():
                raise ArtlistError("Cancelled. Objects built so far stay in the scene.")
            if not steps:
                raise ArtlistError("Claude did not build anything. %s" % summary[:200])
            return summary

        def done(summary):
            if started_bridge:
                bridge.stop()
            return "Scene built. %s" % " ".join(summary.split())[:160]

        ok = self.start(context, "Building the scene...", work, done)
        if ok != {"FINISHED"} and started_bridge:
            bridge.stop()
        return ok


class ARTLIST_OT_fetch_library(_Op):
    bl_idname = "artlist.fetch_library"
    bl_label = "Load Artlist Library"
    bl_description = "List your recent Artlist generations"

    def execute(self, context):
        try:
            backend = _backend(_prefs(context))
        except ArtlistError as e:
            return self.fail(e)
        thumbs = os.path.join(tempfile.gettempdir(), "artlist_blender_thumbs")

        def work(cancel):
            import urllib.request
            os.makedirs(thumbs, exist_ok=True)
            found = []
            for kind in ("image", "video", "model3d"):
                res = backend.call("list_generations", {"kind": kind, "perPage": 12}, timeout=120)
                for it in res.get("items") or []:
                    if str(it.get("status", "Completed")).lower() != "completed" or not it.get("id"):
                        continue
                    entry = {"kind": kind, "id": it["id"], "created": str(it.get("createdAt") or ""),
                             "label": "%s  %s" % (str(it.get("feature") or kind).replace("-", " ").capitalize(),
                                                  str(it.get("createdAt") or "")[:16].replace("T", " ")),
                             "right": "%s credits" % it["price"] if it.get("price") is not None else "", "thumb": ""}
                    url = it.get("thumbnailUrl")
                    if url and kind != "model3d" or (url and ".glb" not in url):
                        ext = os.path.splitext(url.split("?")[0])[1].lower()
                        if ext in (".png", ".jpg", ".jpeg", ".webp"):
                            path = os.path.join(thumbs, it["id"] + ext)
                            try:
                                if not os.path.isfile(path):
                                    with urllib.request.urlopen(url, timeout=30) as r, open(path, "wb") as f:
                                        f.write(r.read())
                                entry["thumb"] = path
                            except Exception:
                                pass
                    found.append(entry)
            found.sort(key=lambda e: e["created"], reverse=True)
            return found

        def done(found):
            for entry in found:
                if entry["thumb"]:
                    try:
                        image = bpy.data.images.load(entry["thumb"], check_existing=True)
                        image.name = ".artlist_" + entry["id"][:18]
                        entry["image"] = image.name
                    except RuntimeError:
                        pass
            _state["library"] = found
            return "Loaded %d generations from Artlist." % len(found)

        return self.start(context, "Loading your Artlist generations...", work, done)


class ARTLIST_OT_import_generation(_Op):
    bl_idname = "artlist.import_generation"
    bl_label = "Place Generation"
    bl_description = "Download this Artlist generation and place it in the scene"
    generation_id: StringProperty()
    kind: StringProperty(default="image")

    def execute(self, context):
        try:
            backend = _backend(_prefs(context))
        except ArtlistError as e:
            return self.fail(e)
        p = context.scene.artlist
        active = context.active_object
        gen_id, kind, name = self.generation_id, self.kind, context.scene.name
        job = {"kind": kind, "prompt": "Artlist %s" % gen_id[:8], "generation_id": gen_id,
               "stem": "artlist_%s_%s" % (kind, gen_id[:8]), "out_dir": _output_dir(_prefs(context)),
               "image_as_plane": p.image_as_plane, "image_to_active": p.image_to_active,
               "video_to_sequencer": p.video_to_sequencer, "video_as_plane": p.video_as_plane,
               "active_object": active.name if active else ""}

        def work(cancel):
            api = Artlist(backend)
            final = api.wait(gen_id, cancel=cancel)
            _set_status(name, "Downloading...")
            return api.fetch_outputs(final, gen_id, kind, job["out_dir"], job["stem"])

        def done(paths):
            scene = bpy.data.scenes.get(name)
            return import_results(scene, job, paths) if scene else None

        return self.start(context, "Fetching the generation...", work, done)


# ----------------------------------------------------------------------------
# UI
# ----------------------------------------------------------------------------

def draw_controls(layout, context, popup=False):
    """The generation controls, shared by the sidebar panel and the prompt bar's popup."""
    p = context.scene.artlist
    prefs = _prefs(context)
    busy = _state["busy"]

    row = layout.row(align=True)
    row.label(text=p.account or "Not connected", icon="USER")
    row.operator("artlist.connect", text="", icon="FILE_REFRESH")
    if prefs.backend == "DIRECT":
        row.operator("artlist.logout", text="", icon="X")

    layout.row(align=True).prop(p, "mode", expand=True)
    layout.prop(p, "prompt", text="", icon="GREASEPENCIL")

    col = layout.column(align=True)
    col.prop(p, "source")
    if p.source == "IMAGE":
        col.template_ID(p, "source_image", open="image.open")
    elif p.source == "FILE":
        col.prop(p, "source_file", text="")

    row = layout.row(align=True)
    row.prop(p, p.model_prop(), text="")
    row.operator("artlist.refresh_models", text="", icon="FILE_REFRESH")
    row.operator("artlist.load_settings", text="", icon="PREFERENCES")
    if len(p.settings):
        box = layout.box()
        box.use_property_split = True
        for s in p.settings:
            box.prop(s, "choice" if s.options_json else "value", text=s.label)

    col = layout.column(align=True)
    if p.mode == "IMAGE":
        col.prop(p, "image_as_plane")
        col.prop(p, "image_to_active")
    elif p.mode == "VIDEO":
        col.prop(p, "video_to_sequencer")
        col.prop(p, "video_as_plane")
    else:
        col.label(text="The model is placed at the 3D cursor", icon="CURSOR")

    pending = _state["pending"]
    if pending:
        box = layout.box()
        box.label(text="Approval needed", icon="ERROR")
        box.label(text=pending.get("cost_text", ""))
        row = box.row(align=True)
        row.enabled = not busy
        row.operator("artlist.confirm_cost", icon="CHECKMARK")
        row.operator("artlist.discard_pending", icon="X")
    row = layout.row(align=True)
    if popup:  # the dialog's own button generates
        row.operator("artlist.quote", icon="INFO")
    else:
        row.scale_y = 1.4
        if busy:
            row.operator("artlist.cancel", icon="CANCEL")
        else:
            row.operator("artlist.generate", icon="PLAY")
            row.operator("artlist.quote", text="", icon="INFO")
    if p.cost:
        layout.label(text="Cost: " + p.cost)
    if p.status:
        layout.label(text=p.status, icon="SORTTIME" if busy else "DOT")


class ARTLIST_PT_main(bpy.types.Panel):
    bl_idname = "ARTLIST_PT_main"
    bl_label = "Artlist"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Artlist"

    def draw(self, context):
        draw_controls(self.layout, context)


class ARTLIST_PT_history(bpy.types.Panel):
    bl_idname = "ARTLIST_PT_history"
    bl_label = "History"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Artlist"
    bl_parent_id = "ARTLIST_PT_main"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        p = context.scene.artlist
        icons = {"image": "IMAGE_DATA", "video": "FILE_MOVIE", "model3d": "MESH_MONKEY"}
        if not len(p.history):
            self.layout.label(text="Nothing generated in this file yet")
        for i in range(len(p.history) - 1, -1, -1):
            item = p.history[i]
            row = self.layout.row(align=True)
            row.label(text=item.prompt[:40] or os.path.basename(item.path), icon=icons.get(item.kind, "FILE"))
            row.operator("artlist.reimport", text="", icon="IMPORT").index = i


_classes = (ArtlistPreferences, ArtlistSetting, ArtlistHistoryItem, ArtlistProps,
            ARTLIST_OT_connect, ARTLIST_OT_logout, ARTLIST_OT_detect_server, ARTLIST_OT_refresh_models,
            ARTLIST_OT_load_settings, ARTLIST_OT_generate, ARTLIST_OT_confirm_cost,
            ARTLIST_OT_discard_pending, ARTLIST_OT_quote, ARTLIST_OT_cancel, ARTLIST_OT_reimport,
            ARTLIST_OT_build_scene, ARTLIST_OT_fetch_library, ARTLIST_OT_import_generation,
            ARTLIST_PT_main, ARTLIST_PT_history)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.artlist = PointerProperty(type=ArtlistProps)
    if not bpy.app.timers.is_registered(_pump):
        bpy.app.timers.register(_pump, persistent=True)
    overlay.register()
    bridge.register()


def unregister():
    bridge.unregister()
    overlay.unregister()
    if bpy.app.timers.is_registered(_pump):
        bpy.app.timers.unregister(_pump)
    if _state["cancel"]:
        _state["cancel"].set()
    del bpy.types.Scene.artlist
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
