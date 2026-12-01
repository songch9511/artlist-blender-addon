"""Runs inside Blender: installs and enables the Artlist extension from a zip, then saves preferences.

Usage:  blender --background --python install_addon.py -- /path/to/artlist_blender-x.y.z.zip
"""
import sys

import bpy

zip_path = sys.argv[sys.argv.index("--") + 1]
if bpy.app.version < (4, 2, 0):
    print("ARTLIST-INSTALL: Blender %s is too old. Blender 4.2 or newer is required." % bpy.app.version_string)
    sys.exit(2)
prefs = bpy.context.preferences
prefs.system.use_online_access = True   # the add-on talks to Artlist
repos = prefs.extensions.repos
repo = next((r for r in repos if r.module == "user_default"), None) or next((r for r in repos if not r.use_remote_url), None)
if repo is None:
    repo = repos.new(name="User Default", module="user_default")
try:
    result = bpy.ops.extensions.package_install_files(filepath=zip_path, repo=repo.module, enable_on_install=True, overwrite=True)
except TypeError:
    result = bpy.ops.extensions.package_install_files(filepath=zip_path, repo=repo.module, enable_on_install=True)
enabled = [k for k in prefs.addons.keys() if k.endswith(".artlist_blender")]
if "FINISHED" not in result or not enabled:
    print("ARTLIST-INSTALL: installation failed (%s)." % sorted(result))
    sys.exit(3)
bpy.ops.wm.save_userpref()
print("ARTLIST-INSTALL: installed and enabled %s in Blender %s." % (enabled[0], bpy.app.version_string))
