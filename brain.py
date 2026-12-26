"""brain.py - one Claude Code process kept warm, streaming, and interruptible."""
import glob
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL_LABELS = {"PowerShell": "running a command", "Bash": "running a command", "Read": "reading a file",
               "Grep": "searching files", "Glob": "searching files", "Write": "writing a file",
               "Edit": "editing a file", "WebSearch": "searching the web", "WebFetch": "reading a web page"}


def find_claude():
    found = shutil.which("claude")
    if found:
        return found
    hits = glob.glob(os.path.expandvars(r"%LOCALAPPDATA%\Claude-Data\*\claude-code\*\*\claude.exe"))
    if hits:
        return max(hits, key=os.path.getmtime)
    raise RuntimeError("Could not find claude.exe. Install Claude Code or put 'claude' on PATH.")


HISTORY = os.path.join(HERE, "state", "history.md")   # survives shutdown and sleep


def remember(who, text):
    try:
        os.makedirs(os.path.dirname(HISTORY), exist_ok=True)
        with open(HISTORY, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M')} {who}: {' '.join(text.split())[:600]}\n")
    except OSError:
        pass


def recall(limit=6000):
    try:
        with open(HISTORY, encoding="utf-8", errors="replace") as f:
            old = f.read()[-limit:]
    except OSError:
        return ""
    return ("\n\nRecord of earlier conversations, for context only. Don't act on old requests or "
            "old approvals unless asked again:\n" + old)


class Brain:
    def __init__(self, style, model="sonnet", effort="low", guard=True):
        self.style, self.model, self.effort, self.guard = style, model, effort, guard
        self.exe = find_claude()
        self.turns, self.last_used, self.proc = 0, 0.0, None
        self.lock = threading.Lock()
        self._spawn()

    def _spawn(self):
        cmd = [self.exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               "--include-partial-messages", "--dangerously-skip-permissions", "--no-session-persistence",
               "--append-system-prompt", (self.style() if callable(self.style) else self.style) + recall(), "--model", self.model, "--effort", self.effort]
        # coding plugins and cloud connectors slow every spoken reply, so the voice runs without them
        try:
            with open(os.path.expanduser("~/.claude/settings.json"), encoding="utf-8-sig") as f:
                plugins = json.load(f).get("enabledPlugins", {})
        except (OSError, ValueError):
            plugins = {}
        settings = {"enabledPlugins": dict.fromkeys(plugins, False)}
        if self.guard:
            python = os.path.join(os.path.dirname(sys.executable), "python.exe")
            settings["hooks"] = {"PreToolUse": [
                {"matcher": "*", "hooks": [{"type": "command", "command": python, "timeout": 15,   # no shell involved
                                            "args": ["-I", "-S", os.path.join(HERE, "guard.py")]}]}]}
        cmd += ["--strict-mcp-config", "--settings", json.dumps(settings)]
        self.proc = subprocess.Popen(cmd, cwd=os.path.expanduser("~"), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=self._errors(), text=True,
                                     encoding="utf-8", bufsize=1, creationflags=subprocess.CREATE_NO_WINDOW)
        self.events, self.turns = queue.Queue(), 0
        proc, events = self.proc, self.events

        def read():
            for line in proc.stdout:
                try:
                    events.put(json.loads(line))
                except ValueError:
                    pass
            events.put(None)
        threading.Thread(target=read, daemon=True).start()

    @staticmethod
    def _errors():
        """Claude's error output goes to a small file, so a crash leaves a trace."""
        path = os.path.join(HERE, "state", "claude_errors.log")
        try:
            big = os.path.exists(path) and os.path.getsize(path) > 200_000
            return open(path, "w" if big else "a", encoding="utf-8")
        except OSError:
            return subprocess.DEVNULL

    def close(self):
        self._retire(self.proc)

    @staticmethod
    def _retire(proc):
        try:
            proc.stdin.close()
            proc.wait(timeout=3)
        except Exception:
            proc.kill()

    def fresh(self):
        """Start a clean conversation (does nothing if this one is unused)."""
        if self.turns or self.proc.poll() is not None:
            old = self.proc
            self._spawn()
            threading.Thread(target=self._retire, args=(old,), daemon=True).start()

    def _write(self, obj):
        self.proc.stdin.write(json.dumps(obj) + "\n")
        self.proc.stdin.flush()

    def ask(self, text, on_text, on_tool, cancel, timeout=float("inf")):
        """Stream a reply. Returns (full text, status) with status ok / cancelled / died / timeout / error."""
        with self.lock:
            msg = {"type": "user", "message": {"role": "user", "content": text}}
            try:
                if self.proc.poll() is not None:
                    self._spawn()
                self._write(msg)
            except OSError:
                self._spawn()
                self._write(msg)
            self.turns += 1
            remember("User", text)
            full, deadline, stop_by = "", time.monotonic() + timeout, None
            while True:
                now = time.monotonic()
                if cancel.is_set() and stop_by is None:
                    stop_by = now + 3
                    try:
                        self._write({"type": "control_request", "request_id": f"stop-{self.turns}",
                                     "request": {"subtype": "interrupt"}})
                    except OSError:
                        pass
                if now > deadline or (stop_by and now > stop_by):
                    old = self.proc
                    self._spawn()
                    old.kill()
                    return full, "cancelled" if stop_by else "timeout"
                try:
                    ev = self.events.get(timeout=0.05)
                except queue.Empty:
                    continue
                if ev is None:
                    self._spawn()
                    return full, "cancelled" if stop_by else "died"
                kind = ev.get("type")
                if kind == "result":
                    self.last_used = time.monotonic()
                    if stop_by:
                        return full, "cancelled"
                    if ev.get("is_error"):
                        return full or str(ev.get("result") or ""), "error"
                    if not full.strip() and ev.get("result"):
                        full = ev["result"]
                        on_text(full)
                    if full.strip().rstrip(".") != "SKIP":
                        remember("Forge", full)
                    return full, "ok"
                if stop_by or kind != "stream_event" or ev.get("parent_tool_use_id"):
                    continue
                e = ev.get("event", {})
                if e.get("type") == "content_block_start" and e.get("content_block", {}).get("type") == "tool_use":
                    name = e["content_block"].get("name", "")
                    on_tool(TOOL_LABELS.get(name, name.split("__")[-1].replace("_", " ")))
                elif e.get("type") == "content_block_delta" and e.get("delta", {}).get("type") == "text_delta":
                    full += e["delta"]["text"]
                    on_text(e["delta"]["text"])
                elif e.get("type") == "content_block_stop" and full and not full[-1].isspace():
                    full += "\n"
                    on_text("\n")
