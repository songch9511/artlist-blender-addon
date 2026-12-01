#!/usr/bin/env python3
"""Blender Bridge: a stdio MCP server that lets Claude work in the open Blender scene.

Claude Code / Claude Desktop starts this script. It forwards each tool call to the
add-on running inside Blender over a local socket (127.0.0.1 only, token-protected).
Standard library only; never imported by Blender itself.
"""
import base64
import json
import os
import socket
import sys

INFO_PATH = os.path.join(os.path.expanduser("~"), ".artlist_blender", "bridge.json")
VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")


def _obj(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required)}


TOOLS = [
    {"name": "get_scene_info",
     "description": "Summarize the Blender scene that is open right now: objects (name, type, location, "
                    "visibility), active and selected objects, camera, 3D cursor, frame range and render engine.",
     "inputSchema": _obj({})},
    {"name": "get_object_info",
     "description": "Details of one object by name: transform, dimensions, materials, modifiers, mesh counts.",
     "inputSchema": _obj({"name": {"type": "string"}}, ["name"])},
    {"name": "capture_viewport",
     "description": "Take a picture of the 3D Viewport as it looks now and return it as an image. Use it to see "
                    "the scene, or to check the result of a change.",
     "inputSchema": _obj({"max_size": {"type": "integer", "description": "Longest side in pixels (default 1024)."}})},
    {"name": "execute_python",
     "description": "Run Python inside Blender with `bpy` available, to create or edit objects, materials, "
                    "cameras, lights, animation and so on. Printed output is returned; assign a value to a "
                    "variable named `result` to return it too. Work in small steps and check with get_scene_info "
                    "or capture_viewport. Never delete or overwrite the user's work unless they asked for it.",
     "inputSchema": _obj({"code": {"type": "string"}}, ["code"])},
    {"name": "import_asset",
     "description": "Bring a generated file into the open scene. `source` is a local path or an http(s) URL, for "
                    "example the assetUrl of a finished Artlist generation. Images become a textured plane at "
                    "the 3D cursor (or the Base Color of the active object), videos a Sequencer strip (or a "
                    "plane), and GLB models are imported at the 3D cursor.",
     "inputSchema": _obj({
         "source": {"type": "string"},
         "kind": {"type": "string", "enum": ["image", "video", "model3d"],
                  "description": "Omit to infer it from the file extension."},
         "name": {"type": "string", "description": "Name for the new object or strip."},
         "as_plane": {"type": "boolean", "description": "Images/videos: add a textured plane (default true for images)."},
         "to_active_object": {"type": "boolean", "description": "Images: use as Base Color of the active object."},
         "to_sequencer": {"type": "boolean", "description": "Videos: add a Sequencer strip (default true)."}},
         ["source"])},
]


def blender(command, args):
    try:
        with open(INFO_PATH, "r", encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        raise RuntimeError("The Blender bridge is not running. In Blender open the 3D Viewport sidebar (N) > "
                           "Artlist > Claude Bridge and press Start.")
    try:
        sock = socket.create_connection(("127.0.0.1", int(info["port"])), timeout=10)
    except OSError:
        raise RuntimeError("Could not reach Blender. Is it still open, and is the bridge started?")
    with sock:
        sock.settimeout(600)
        sock.sendall((json.dumps({"token": info["token"], "command": command, "args": args}) + "\n").encode())
        chunks = []
        while True:
            data = sock.recv(1 << 16)
            if not data:
                break
            chunks.append(data)
            if data.endswith(b"\n"):
                break
    reply = json.loads(b"".join(chunks).decode("utf-8"))
    if not reply.get("ok"):
        raise RuntimeError(reply.get("error") or "Blender reported an error.")
    return reply.get("result")


def call_tool(name, args):
    if name not in {t["name"] for t in TOOLS}:
        raise RuntimeError("Unknown tool: %s" % name)
    result = blender(name, args or {})
    if name == "capture_viewport":
        with open(result["path"], "rb") as f:
            data = base64.b64encode(f.read()).decode()
        return [{"type": "image", "data": data, "mimeType": "image/png"},
                {"type": "text", "text": "Viewport captured (%dx%d)." % (result["width"], result["height"])}]
    return [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=1)}]


def handle(msg):
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:
        return None  # notification
    if method == "initialize":
        wanted = (msg.get("params") or {}).get("protocolVersion")
        result = {"protocolVersion": wanted if wanted in VERSIONS else VERSIONS[0],
                  "capabilities": {"tools": {}},
                  "serverInfo": {"name": "artlist-blender-bridge", "version": "0.2.0"},
                  "instructions": "Tools for the Blender scene the user has open. Look before you change things "
                                  "(get_scene_info, capture_viewport). To place an Artlist generation in the "
                                  "scene, pass its file URL to import_asset."}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        params = msg.get("params") or {}
        try:
            result = {"content": call_tool(params.get("name"), params.get("arguments"))}
        except Exception as e:
            result = {"content": [{"type": "text", "text": str(e)}], "isError": True}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            reply = handle(json.loads(line))
        except Exception as e:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(e)}}
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
