"""guard.py - Claude Code runs this before every tool call the voice bot makes.

Speech gets misheard, so anything hard to undo (deleting, shutting down, sending, buying)
is refused until the user has said yes out loud. hello_claude.py writes the approval file.
This catches mistakes; it is a pattern list, not a security boundary.
"""
import json
import os
import re
import sys
import time

STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state")
PENDING, APPROVED = os.path.join(STATE, "pending.json"), os.path.join(STATE, "approved.json")

COMMAND = re.compile(
    r"\b(remove-item|remove-itemproperty|clear-content|clear-recyclebin|clear-disk|format-volume|diskpart|mkfs\w*|"
    r"stop-computer|restart-computer|logoff|uninstall\w*|remove-appxpackage|remove-localuser|send-mailmessage|"
    r"set-executionpolicy|set-mppreference|disable-\w+|bcdedit|vssadmin|cipher|takeown|"
    r"unlink|rmtree|shred)\b"
    r"|(^|[\s;|&({\"'])(rm|del|erase|rd|rmdir|ri|format)(\.exe)?\s"
    r"|\bshutdown(\.exe)?\s+[/-]"
    r"|\breg(\.exe)?\s+delete|\bnet(\.exe)?\s+user|\bsc(\.exe)?\s+delete|\.delete\(|os\.remove"
    r"|\bgit\s+(push|reset\s+--hard|clean)|-(encodedcommand|enc)\b"
    r"|approved\.json", re.I)
TOOL = re.compile(r"(^|_)(send|delete|remove|trash|publish|post|purchase|buy|order|pay|transfer|share|forward|reply)(_|$)", re.I)


def risky(tool, args):
    if tool in ("PowerShell", "Bash"):
        return bool(COMMAND.search(str(args.get("command", ""))))
    if tool in ("Write", "Edit", "NotebookEdit"):
        path = str(args.get("file_path", "")).replace("/", "\\").lower()
        return path.endswith("approved.json") or "\\windows\\" in path
    if tool.startswith("mcp__"):
        return bool(TOOL.search(re.sub(r"([a-z])([A-Z])", r"\1_\2", tool.split("__")[-1])))
    return False


def main():
    call = json.load(sys.stdin)
    tool, args = call.get("tool_name", ""), call.get("tool_input") or {}
    if not risky(tool, args):
        return
    try:
        with open(APPROVED, encoding="utf-8") as f:
            if time.time() < json.load(f)["until"]:
                return
    except (OSError, ValueError, KeyError):
        pass
    os.makedirs(STATE, exist_ok=True)
    with open(PENDING, "w", encoding="utf-8") as f:
        json.dump({"at": time.time(), "tool": tool, "what": str(args.get("command", ""))[:500]}, f)
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": "Needs a spoken yes first. Do not look for another way to do it. In one short "
                                    "sentence say exactly what will be deleted, sent or shut down, ask 'should I go "
                                    "ahead?', and end your turn. If the user says yes, run it again."}}))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:           # if the check itself breaks, refuse rather than wave it through
        print(f"voice guard failed: {e!r}", file=sys.stderr)
        sys.exit(2)
