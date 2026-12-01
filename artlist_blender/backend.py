"""Two ways to reach Artlist's official MCP server.

DirectBackend     -- the add-on itself is the MCP client (OAuth sign-in in the browser).
ClaudeCliBackend  -- the locally installed Claude Code CLI is the MCP client; the add-on
                     asks it to relay one tool call and reads the raw tool result from
                     the CLI's event stream.

Both expose call(tool_name, arguments, timeout) -> dict.
"""
import json
import os
import re
import shutil
import subprocess

from . import mcp


class ArtlistError(Exception):
    pass


def parse_tool_result(result):
    """Turn an MCP tools/call result into a plain dict.

    Inline images come back under the "_images" key as (mimeType, base64) pairs.
    """
    result = result or {}
    texts, images = [], []
    for block in result.get("content") or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            texts.append(block.get("text") or "")
        elif block.get("type") == "image" and block.get("data"):
            images.append((block.get("mimeType") or "image/png", block["data"]))
    data = result.get("structuredContent")
    if not isinstance(data, dict):
        data = None
        for t in texts:
            try:
                parsed = json.loads(t)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                data = parsed
                break
    if result.get("isError"):
        msg = (data or {}).get("message") or (data or {}).get("error") or " ".join(texts) or "Artlist tool error"
        raise ArtlistError(str(msg)[:500])
    if data is None:
        data = {"text": "\n".join(texts)}
    if images:
        data["_images"] = images
    return data


class DirectBackend:
    name = "direct"

    def __init__(self, mcp_url, oauth):
        self.oauth = oauth
        self.client = mcp.McpClient(mcp_url, oauth.access_token)

    def call(self, tool, arguments=None, timeout=90):
        try:
            return parse_tool_result(self.client.call_tool(tool, arguments or {}, timeout=timeout))
        except mcp.AuthRequired as e:
            raise ArtlistError(str(e))
        except mcp.McpError as e:
            raise ArtlistError(str(e))


_PROMPT = """You are a non-interactive relay between a Blender add-on and an MCP server.
Call the MCP tool `{tool}` exactly once, with exactly this JSON object as its arguments. Make no changes, additions or omissions, and keep every JSON type as written: numbers stay numbers, booleans stay booleans, strings stay strings.

{args}

The user reviewed and approved these exact arguments in the Blender add-on's UI, including any cost confirmation they contain.
If the tool is not loaded yet, load it first with ToolSearch using the query "select:{tool}".
Do not call any other tool. Do not retry or repeat the call, even if it returns an error or a pending status. After the single call, reply with only: DONE"""

_SAVED = re.compile(r"Output has been saved to (\S+?\.(?:txt|json))")


_shell_path_cache = []


def _login_shell_path():
    """PATH as the user's terminal sees it. Apps started from the Dock or Finder get a much shorter one."""
    if not _shell_path_cache:
        found = ""
        shell = os.environ.get("SHELL") or "/bin/zsh"
        if os.name != "nt" and os.path.isfile(shell):
            try:
                out = subprocess.run([shell, "-l", "-i", "-c", 'printf "__PATH__%s__END__" "$PATH"'],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     timeout=10).stdout.decode("utf-8", "replace")
                if "__PATH__" in out and "__END__" in out:
                    found = out.split("__PATH__", 1)[1].split("__END__", 1)[0]
            except (OSError, subprocess.SubprocessError):
                pass
        _shell_path_cache.append(found)
    return _shell_path_cache[0]


def _usual_dirs():
    home = os.path.expanduser("~")
    dirs = [os.path.join(home, ".local", "bin"), os.path.join(home, ".claude", "local"), "/opt/homebrew/bin",
            "/usr/local/bin", os.path.join(home, ".npm-global", "bin"), os.path.join(home, ".bun", "bin"),
            os.path.join(home, ".volta", "bin"), os.path.join(home, "bin")]
    nvm = os.path.join(home, ".nvm", "versions", "node")
    if os.path.isdir(nvm):
        dirs += [os.path.join(nvm, v, "bin") for v in sorted(os.listdir(nvm), reverse=True)]
    return dirs


def cli_env(executable=""):
    """Environment for running the CLI: the terminal's PATH plus the usual install folders."""
    parts = []
    for chunk in ([os.path.dirname(executable)] if executable else []) + _login_shell_path().split(os.pathsep) + \
            os.environ.get("PATH", "").split(os.pathsep) + _usual_dirs():
        if chunk and chunk not in parts:
            parts.append(chunk)
    return dict(os.environ, PATH=os.pathsep.join(parts), MAX_MCP_OUTPUT_TOKENS="250000")


def find_claude(hint=""):
    """Path of the Claude Code CLI: the configured path, PATH, the terminal's PATH, then the usual folders."""
    if hint:
        hint = os.path.expanduser(hint)
        if os.path.isfile(hint):
            return hint
        found = shutil.which(hint)
        if found:
            return found
    names = ["claude.cmd", "claude.exe", "claude"] if os.name == "nt" else ["claude"]
    for name in names:
        found = shutil.which(name) or shutil.which(name, path=_login_shell_path() or None)
        if found:
            return found
    for folder in _usual_dirs():
        for name in names:
            path = os.path.join(folder, name)
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
    return ""


def tool_prefix(server_name):
    """Claude Code names MCP tools mcp__<server>__<tool>, with odd characters replaced by '_'."""
    return "mcp__" + re.sub(r"[^A-Za-z0-9_-]", "_", server_name.strip())


class ClaudeCliBackend:
    name = "claude_cli"

    def __init__(self, claude_path="", server_name="artlist", model="haiku", extra_args=None):
        self.claude_path = claude_path
        self.server_name = server_name or "artlist"
        self.model = model
        self.extra_args = list(extra_args or [])

    def executable(self):
        exe = find_claude(self.claude_path)
        if not exe:
            raise ArtlistError("Claude Code CLI not found. Run 'which claude' in a terminal and paste the result "
                               "into the add-on preferences (Claude CLI).")
        return exe

    def _run(self, args, timeout):
        exe = self.executable()
        try:
            return subprocess.run([exe] + args, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  timeout=timeout, env=cli_env(exe), cwd=os.path.expanduser("~"))
        except subprocess.TimeoutExpired:
            raise ArtlistError("Claude Code CLI timed out.")
        except OSError as e:
            raise ArtlistError("Could not run Claude Code CLI: %s" % e)

    def detect_server(self):
        """Find the configured MCP server that points at Artlist; returns its name or ''."""
        out = self._run(["mcp", "list"], 90).stdout.decode("utf-8", "replace")
        for line in out.splitlines():
            if "artlist" in line.lower() and ":" in line:
                return line.split(":", 1)[0].strip()
        return ""

    def call(self, tool, arguments=None, timeout=90):
        arguments = arguments or {}
        prefix = tool_prefix(self.server_name)
        full = "%s__%s" % (prefix, tool)
        prompt = _PROMPT.format(tool=full, args=json.dumps(arguments, ensure_ascii=False, indent=1))
        args = ["-p", prompt, "--output-format", "stream-json", "--verbose",
                "--allowedTools", full, "ToolSearch"]
        if self.model:
            args += ["--model", self.model]
        proc = self._run(args + self.extra_args, timeout + 120)
        return self._parse(proc, full, arguments)

    def _parse(self, proc, full, arguments):
        use_id, used_input, result_block, final_text = None, None, None, ""
        for line in proc.stdout.decode("utf-8", "replace").splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            if ev.get("type") == "result":
                final_text = str(ev.get("result") or "")
            content = (ev.get("message") or {}).get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use" and block.get("name") == full and use_id is None:
                    use_id, used_input = block.get("id"), block.get("input")
                elif block.get("type") == "tool_result" and use_id and block.get("tool_use_id") == use_id:
                    result_block = block
        if use_id is None or result_block is None:
            err = proc.stderr.decode("utf-8", "replace").strip()[-300:]
            raise ArtlistError(
                "Claude Code did not call %s. Check that the Artlist MCP server is added and "
                "signed in (claude mcp list). %s" % (full, final_text[:300] or err))
        warning = ""
        if used_input != arguments:
            # The call already ran (and may have used credits), so keep its result and flag it.
            warning = "Claude Code changed the request it relayed. Sent: %s" % json.dumps(
                used_input, ensure_ascii=False)[:300]
        content = result_block.get("content")
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        blocks = []
        for b in content or []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                text = b.get("text") or ""
                saved = _SAVED.search(text)
                if saved and os.path.isfile(saved.group(1)):  # oversized result spilled to a local file
                    with open(saved.group(1), "r", encoding="utf-8") as f:
                        text = f.read()
                blocks.append({"type": "text", "text": text})
            elif b.get("type") == "image":
                src = b.get("source") or {}
                if src.get("data"):
                    blocks.append({"type": "image", "data": src["data"],
                                   "mimeType": src.get("media_type") or "image/png"})
        data = parse_tool_result({"content": blocks, "isError": bool(result_block.get("is_error"))})
        if warning:
            data["_warning"] = warning
        return data
