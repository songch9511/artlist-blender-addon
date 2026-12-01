English | [한국어](README.ko.md)

# Artlist for Blender (unofficial)

A Blender add-on that generates images, video and 3D models with your own Artlist account, right from the 3D Viewport, and places the results in the open scene. It also includes a Scene builder, where Claude turns a text description into an editable blockout, and a Claude Bridge that lets Claude work directly in the scene you have open.

> This is an unofficial personal project. It is not affiliated with, endorsed by or supported by Artlist, Higgsfield, Anthropic or the Blender Foundation. It only uses Artlist's official MCP endpoint with your own account sign-in. Following Artlist's terms of use is your responsibility.

![Viewport UI](docs/images/ui.png)

## Requirements

- Blender 4.2 or newer
- [Claude Code](https://claude.com/claude-code), used for the Artlist connection and the Scene builder
- An Artlist account with AI credits

## Install

### One-line install (macOS, Linux)

```bash
curl -fsSL https://songch9511.github.io/artlist-blender-addon/get.sh | sh
```

This finds Blender, installs and enables the extension, turns on online access, and registers the Artlist server in Claude Code. If Blender is not found, prefix the command with `BLENDER=/path/to/blender`.

### Add as a Blender repository (also gets updates)

1. In Blender: `Edit > Preferences > Get Extensions > Repositories > + > Add Remote Repository`
2. Enter the URL `https://songch9511.github.io/artlist-blender-addon/index.json`
3. Search for "Artlist" in Get Extensions and install it

### Manual install

Download `artlist_blender-*.zip` from [`docs/`](docs) and drag it onto the Blender window. On Windows you can instead put `install.bat`, `install.ps1` and `install_addon.py` from [`installer/`](installer) next to the zip and run `install.bat`. The Windows installer has not been tested yet.

### Sign in to Artlist (once)

```bash
claude mcp add --scope user --transport http artlist https://mcp.artlist.io/mcp
```

```bash
claude mcp login artlist
```

If you used the one-line install, the first command has already been run.

## Usage

Open Blender: the UI floats at the bottom of the 3D Viewport. Click the credits chip (Connect) to check the connection, type a prompt and press Generate. Everything is drawn by the add-on itself; only picking an image file opens Blender's file browser.

### Tabs

| Tab | What it does |
|---|---|
| **Scene builder** | Describe a scene and Claude builds an editable blockout from primitives in a new collection. Uses Claude Code on your computer, not Artlist credits. Existing objects are left alone. |
| **3D Model** | Generate a textured 3D model from text or one image, placed at the 3D cursor |
| **Image** | Generate an image, or restyle the viewport, a render or an image |
| **Video** | Generate a video, optionally from a start frame |
| **Asset** | Browse results made in this file and your Artlist generations, and click to place them |

### Controls

| Control | What it does |
|---|---|
| Model chip | Model list with search and scrolling. Picking a model loads its settings. On the Scene builder tab it picks the Claude model. |
| Settings button (round, sliders icon) | Model options such as aspect ratio and resolution, typed values, result placement, and a cost check |
| Credits chip | Connects to Artlist and refreshes the remaining credits |
| Reference button (round, +) | No reference, viewport, render, image file, or an image already open in Blender. A chosen image shows as a thumbnail. |
| Prompt area | Click it or press `Ctrl+Alt+A` to type in the bar. `Enter` runs, `Esc` stops typing, `Ctrl/Cmd+V` pastes |
| **Generate / Build / Refresh** | Runs the current tab. Becomes **Cancel** while running. When Artlist asks to confirm a high cost it becomes **Approve**, with **Discard** to its left; no credits are used until you approve. |

Results are saved in an `artlist` folder next to the .blend file, or in the output folder set in the add-on preferences.

In the add-on preferences you can also hide the viewport UI (**Prompt bar in the viewport**), change the highlight color (**Accent color**, Artlist yellow `#FFDA2A` by default) and set the Scene builder's default model. The sidebar (`N`) panel is still available.

### Typing Korean

A text field drawn by an add-on cannot use the operating system's input method, so the add-on composes Korean (2-set layout) itself. While typing, press `Shift+Space` or click the **EN / 한** chip to switch; in **한** mode Latin keys are composed into Hangul (`dkssud` becomes `안녕`). Pasting text also works.

### Claude Bridge

A local connection that lets Claude (Claude Code or Claude Desktop) see and edit the scene you have open.

1. In Blender: Sidebar (`N`) > Artlist > **Claude Bridge** > **Start**
2. Click **Copy Claude Code command** and run the copied command once in a terminal
3. Ask Claude. It gets tools to read the scene, capture the viewport, run Python in Blender, and place a file or URL in the scene.

The bridge listens on this computer only (127.0.0.1) and requires a token that is regenerated each time it starts. It lets Claude run arbitrary Python inside Blender; turn off **Let Claude run Python in Blender** in the preferences if you do not want that. The bridge is off until you press Start.

### Connection modes

- **Claude Code bridge** (default): the Claude Code CLI on your computer acts as the Artlist MCP client. Each call runs a small Claude model to relay the request, so it is a little slower and uses some Claude usage.
- **Direct sign-in**: the add-on signs in to Artlist in your browser and talks to the MCP server itself. This needs an OAuth client ID that Artlist accepts; unregistered clients are rejected.

## Updating

- Added as a Blender repository: refresh Get Extensions and click **Update**
- One-line install: run the same command again
- Manual install: drag the new zip onto Blender

Restart Blender after updating.

## Status

Developed against Blender 5.3 with automated tests (a mock Artlist server and Blender's Python module), and checked visually on Linux. The Windows installer and Windows usage have not been tested.

## Development

| Path | Contents |
|---|---|
| `artlist_blender/` | Add-on source |
| `tests/` | Mock Artlist server and Blender (bpy) tests |
| `installer/` | Install scripts |
| `docs/` | Release zip, Blender repository index and one-line installer, served by GitHub Pages |

To release a new version, raise `version` in `artlist_blender/blender_manifest.toml`, run the command below and commit.

```bash
BLENDER=/path/to/blender sh build.sh
```

A more detailed guide is available in Korean: [USAGE.ko.md](USAGE.ko.md).

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
