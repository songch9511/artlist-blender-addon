"""Artlist workflow on top of a backend: models, settings, upload, quote, generate, wait, download."""
import base64
import mimetypes
import os
import re
import time
import urllib.parse
import urllib.request

from .backend import ArtlistError

KINDS = ("image", "video", "model3d")
GENERATE_TOOL = {"image": "generate_image", "video": "generate_video", "model3d": "generate_3d_model"}
EXTENSIONS = {
    "image": (".png", ".jpg", ".jpeg", ".webp"),
    "video": (".mp4", ".mov", ".webm"),
    "model3d": (".glb",),
}
PENDING = {"pending", "queued", "processing", "in_progress", "running", "started"}
DONE = {"completed", "complete", "succeeded", "success", "done", "ready"}
_NOT_OUTPUT = ("thumb", "preview", "poster", "upload", "input", "reference")
_MIME_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp",
             "video/mp4": ".mp4", "model/gltf-binary": ".glb"}


def _walk_urls(node, key=""):
    """Yield (key path, url) for every http(s) string in a JSON structure."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _walk_urls(v, key + "/" + str(k))
    elif isinstance(node, list):
        for v in node:
            yield from _walk_urls(v, key)
    elif isinstance(node, str) and node.startswith(("http://", "https://")):
        yield key, node


def find_output_urls(result, kind):
    """Output file URLs in a finished generation result, in order, without duplicates."""
    wanted = EXTENSIONS[kind]
    urls = []
    for key, url in _walk_urls(result):
        path = urllib.parse.urlsplit(url).path.lower()
        if not path.endswith(wanted):
            continue
        if any(word in key.lower() for word in _NOT_OUTPUT):
            continue
        if url not in urls:
            urls.append(url)
    return urls


def group_models(models, with_reference):
    """Collapse Artlist's per-variant model list into one entry per model group."""
    groups = {}
    for m in models or []:
        if m.get("status") not in (None, "ON_AIR"):
            continue
        gid = m.get("modelGroupId")
        if gid is None:
            continue
        g = groups.setdefault(gid, {"id": gid, "label": "", "features": set(), "default": False})
        g["features"].add(m.get("feature") or "")
        g["default"] = g["default"] or bool(m.get("isDefault"))
        if m.get("modelGroupName"):
            g["label"] = m["modelGroupName"].strip()
        elif not g["label"]:
            g["label"] = re.sub(r"^\[[^\]]+\]\s*-?\s*", "", m.get("displayName") or str(gid)).strip()
    out = []
    for g in groups.values():
        feats = g["features"]
        takes_ref = any(f.startswith("image-to") or f.startswith(("multi-to", "reference-to")) for f in feats)
        takes_text = any(f.startswith("text-to") for f in feats)
        if (with_reference and takes_ref) or (not with_reference and takes_text):
            out.append(g)
    out.sort(key=lambda g: (not g["default"], g["label"].lower()))
    return out


class Artlist:
    def __init__(self, backend):
        self.backend = backend

    def balance(self):
        return self.backend.call("get_balance", {})

    def models(self, kind):
        return self.backend.call("list_models", {"kind": kind}, timeout=120).get("models") or []

    def settings(self, group_id):
        """Configurable settings of a model group, minus media inputs and the prompt."""
        cfg = self.backend.call("get_model_config", {"modelGroupId": int(group_id)})
        out = []
        for s in cfg.get("settings") or []:
            typ = s.get("type") or ""
            if typ.endswith("_upload") or s.get("key") == "prompt":
                continue
            out.append(s)
        return out

    def upload_image(self, path):
        mime = mimetypes.guess_type(path)[0] or "image/png"
        name = os.path.basename(path)
        slot = self.backend.call("upload_image", {"mimeType": mime, "fileName": name})
        if not slot.get("uploadUrl") or not slot.get("uploadId"):
            raise ArtlistError("Artlist did not return an upload slot: %s" % str(slot)[:200])
        with open(path, "rb") as f:
            body = f.read()
        req = urllib.request.Request(slot["uploadUrl"], data=body, method="PUT",
                                     headers={"Content-Type": mime})
        try:
            urllib.request.urlopen(req, timeout=300).close()
        except Exception as e:
            raise ArtlistError("Upload failed: %s" % e)
        done = self.backend.call("confirm_upload", {"uploadId": slot["uploadId"], "mimeType": mime,
                                                     "fileName": name}, timeout=180)
        if not done.get("assetId"):
            raise ArtlistError(done.get("message") or "Upload was not accepted: %s" % str(done)[:200])
        return done["assetId"]

    @staticmethod
    def payload(kind, prompt, group_id=0, settings=None, asset_id=None, end_asset_id=None):
        args = {}
        if prompt:
            args["prompt"] = prompt
        if group_id:
            args["modelGroupId"] = int(group_id)
        if settings:
            args["settings"] = settings
        if asset_id:
            if kind == "video" and end_asset_id:
                args["input"] = {"startFrame": {"assetId": asset_id}, "endFrame": {"assetId": end_asset_id}}
            else:
                args["input"] = {"assetId": asset_id}
        return args

    def quote(self, kind, payload):
        return self.backend.call("get_generation_cost", dict(payload, kind=kind))

    def generate(self, kind, payload, confirm_cost=False):
        """Start a generation. Returns the raw result: status "queued" or "confirmation_required"."""
        args = dict(payload)
        if confirm_cost:
            args["confirmCost"] = True
        return self.backend.call(GENERATE_TOOL[kind], args, timeout=180)

    def wait(self, generation_id, cancel=None, progress=None, deadline_seconds=660):
        start = time.time()
        while True:
            if cancel is not None and cancel.is_set():
                raise ArtlistError("Cancelled. The generation may still finish on Artlist.")
            res = self.backend.call("get_generation_status",
                                    {"generationId": generation_id, "maxWaitSeconds": 40}, timeout=120)
            status = str(res.get("status") or "").lower()
            # A finished generation comes back as {"assets": [{"assetUrl": ...}], ...} with no status.
            if status in DONE or (not status and res.get("assets")):
                return res
            if status not in PENDING:
                raise ArtlistError(res.get("message") or res.get("error") or
                                   "Generation ended with status '%s'." % (status or "unknown"))
            if time.time() - start > deadline_seconds:
                raise ArtlistError("Timed out waiting for the generation.")
            if progress:
                progress(int(time.time() - start))

    def fetch_outputs(self, result, generation_id, kind, dest_dir, stem):
        """Download every output of a finished generation; returns local file paths."""
        os.makedirs(dest_dir, exist_ok=True)
        paths = []
        urls = find_output_urls(result, kind)
        if not urls:
            for i, (mime, data) in enumerate(result.get("_images") or [] if kind == "image" else []):
                path = os.path.join(dest_dir, "%s_%d%s" % (stem, i, _MIME_EXT.get(mime, ".png")))
                with open(path, "wb") as f:
                    f.write(base64.b64decode(data))
                paths.append(path)
            if paths:
                return paths
            link = self.backend.call("download_generation", {"generationId": generation_id})
            urls = find_output_urls(link, kind) or [u for _, u in _walk_urls(link)][:1]
        if not urls:
            raise ArtlistError("The generation finished but no downloadable file was returned.")
        for i, url in enumerate(urls):
            ext = os.path.splitext(urllib.parse.urlsplit(url).path)[1].lower()
            if ext not in EXTENSIONS[kind]:
                ext = EXTENSIONS[kind][0]
            path = os.path.join(dest_dir, "%s_%d%s" % (stem, i, ext))
            req = urllib.request.Request(url, headers={"User-Agent": "artlist-blender/0.1"})
            try:
                with urllib.request.urlopen(req, timeout=600) as r, open(path, "wb") as f:
                    while True:
                        chunk = r.read(1 << 16)
                        if not chunk:
                            break
                        f.write(chunk)
            except Exception as e:
                raise ArtlistError("Download failed: %s" % e)
            paths.append(path)
        return paths
