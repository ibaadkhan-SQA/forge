"""hello_claude.py - say "hey Forge" near the PC and Claude answers out loud.

  hearing.py  microphone, speech detection, Whisper        (offline)
  skills.py   wake/stop phrases and instant commands       (offline)
  brain.py    a warm Claude Code process for everything else
  guard.py    asks for a spoken yes before anything hard to undo
  speech.py   the voice, sentence by sentence, interruptible (offline)
  orb.py      the on-screen orb

Say "hey Forge, <anything>", or "hey Forge" and wait. Follow-ups need no wake phrase.
"Stop" interrupts. "Goodbye Forge" ends the chat. "Shut yourself down" quits the program.
"""
import ctypes
import json
import os
import queue
import random
import re
import sys
import threading
import time
from datetime import datetime

import skills as sk
from brain import Brain
from hearing import Ears, Transcriber
from speech import Chunker, Player, Voices, chime

# ---------------------------------------------------------------- settings (override in config.json)
def load_config():
    cfg = {"user": "friend", "say_as": {}, "voice": "natural", "model": "sonnet", "effort": "low"}
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"), encoding="utf-8-sig") as f:
            cfg.update(json.load(f))
    except FileNotFoundError:
        pass
    return cfg


CONFIG = load_config()
USER = CONFIG["user"]
SAY_AS = CONFIG["say_as"]          # how names are pronounced
VOICE = CONFIG["voice"]            # "natural" (Kokoro) or "fast" (Piper)
CLAUDE_MODEL = CONFIG["model"]
CLAUDE_EFFORT = CONFIG["effort"]
FOLLOW_UP_SECONDS = 8              # keep listening this long after a reply
FILLER_SECONDS = 3.0               # say something if Claude is silent this long
FORGET_SECONDS = 600               # start a clean conversation after this much quiet

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "state")
REMINDERS = os.path.join(STATE, "reminders.jsonl")
MEMORY = os.path.join(STATE, "memory.txt")
STYLE = f"""Your name is Forge. You are {USER}'s voice assistant on their Windows PC. You hear them through speech-to-text and your reply is read aloud.
How to talk: like a sharp, warm friend. One or two short sentences, lead with the answer, contractions, no markdown, lists, code, URLs, file paths or emoji. Round numbers. Use the name {USER} only rarely, most replies without it, never sir. Don't end every reply with an offer or a question.
Transcription is imperfect: silently fix obvious mishearings; ask one short question only if a wrong guess would matter.
If what you hear is plainly not meant for you (talking to someone else, a game, a video), reply with exactly SKIP.
Doing things: you can run PowerShell and use your tools. Before a tool call that takes a while, say a few words first, like "Let me check." Then do it in as few steps as possible, and only claim what you verified.
Anything hard to undo, or that sends something to someone, needs a spoken yes first: say exactly what will happen and ask.
Reminders: append one line to {REMINDERS} with Add-Content, like {{"in_seconds": 600, "say": "{USER}, your pizza is ready."}} and it will be spoken at that time.
Memory: when told something worth keeping between conversations, append one short line to {MEMORY} with Add-Content. Never store passwords or other secrets."""


def style():
    """The instructions plus whatever has been remembered so far."""
    try:
        with open(MEMORY, encoding="utf-8-sig", errors="replace") as f:
            notes = f.read()[-4000:].strip()
    except OSError:
        notes = ""
    return STYLE + ("\nWhat you remember from before:\n" + notes if notes else "")


# a question like "That deletes the file for good. Go ahead?" - a yes to it counts as approval
RISKY_TALK = re.compile(r"\b(delet|remov|eras|wip|clear|empty|send|post|repl|forward|shar|shut|restart|reboot|log|sign|"
                        r"uninstall|format|buy|order|pay|push|reset|overwrit|permanent|go ahead)", re.I)


def log(tag, text=""):
    print(f"{datetime.now():%H:%M:%S} {tag:<8} {text}", flush=True)


class NoOrb:
    def state(self, s): pass
    def caption(self, who, text): pass
    def note(self, text): pass


class Assistant:
    HELLO = f"Hello {USER}, what are we doing today?"
    YES = ["Yes?", "I'm listening.", "Go ahead."]
    WAIT = ["One moment.", "Working on it.", "Still on it."]
    BYE = "Talk soon."
    SORRY = "Sorry, something went wrong there. Try me again."

    def __init__(self, ears, player, brain, skills, orb=None):
        self.ears, self.player, self.brain, self.skills = ears, player, brain, skills
        self.orb = orb or NoOrb()
        self.awake_until, self.last_wake = 0.0, 0.0
        self.turn, self.cancel = None, threading.Event()
        self.soft = False                  # only a greeting is playing: talking over it is fine
        self.last_reply = ""
        self.running = True
        self.heard_end, self.latency = None, None
        self.shown = "hidden"
        player.on_start = self._sound_started
        ears.idle = lambda: not self.awake_until and not self.active
        player.talked_over = lambda: ears.talking and not self.soft

    # ---- helpers
    @property
    def active(self):
        return self.player.busy or (self.turn is not None and self.turn.is_alive())

    def show(self, s):
        if s != self.shown:
            self.shown = s
            self.orb.state(s)

    def stay_awake(self, seconds=FOLLOW_UP_SECONDS):
        self.awake_until = time.monotonic() + seconds

    def _sound_started(self):
        if self.heard_end is not None:
            self.latency = time.monotonic() - self.heard_end
            self.heard_end = None
            log("speed", f"{self.latency:.2f}s from you finishing to first sound")
        self.show("speaking")

    def say(self, text, caption=True, keep=False):
        if caption:
            self.orb.caption("claude", text)
            log("Claude", text)
        self.player.say(text, keep)

    def blip(self, *notes):
        self.player.sound(chime(notes))

    # ---- main loop
    def run(self):
        while self.running:
            try:
                self.tick()
            except Exception as e:
                log("error", repr(e))
            try:
                u = self.ears.heard.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                self.on_heard(u)
            except Exception as e:
                log("error", repr(e))
                self.say(self.SORRY)

    def tick(self):
        now = time.monotonic()
        if self.active:
            self.stay_awake() if self.awake_until else None
            return
        self.soft = False
        self._collect_reminders()
        for t in self.skills.timers.due():
            self.blip(880, 1175, 1568)
            self.say(t["say"])
            self.last_reply = t["say"]
            self.stay_awake()
            return
        if now < self.awake_until or (self.awake_until and self.ears.talking):
            self.show("listening")
        else:
            self.awake_until = 0.0
            self.show("hidden")
            if self.brain.turns and now - self.brain.last_used > FORGET_SECONDS:
                self.brain.fresh()

    def _collect_reminders(self):
        """Reminders Claude left for us."""
        if not os.path.exists(REMINDERS):
            return
        try:
            taken = REMINDERS + ".taken"
            os.replace(REMINDERS, taken)
            with open(taken, encoding="utf-8-sig", errors="replace") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                        self.skills.timers.add(float(r["in_seconds"]), str(r["say"])[:300])
                    except (ValueError, KeyError, TypeError):
                        log("error", "unreadable reminder: " + line.strip()[:200])
        except OSError:
            pass                           # still being written; next tick

    # ---- deciding what a phrase means
    def on_heard(self, u):
        rest = sk.after_wake(u.text)
        active = self.active
        over_us = self.player.last_sound and u.began < self.player.last_sound + 0.3
        if over_us:
            if sk.is_echo(u.text, self.player.echo_text()):
                return                     # our own voice coming back through the mic
            if rest is None and not active and sk.is_scrap(u.text):
                return                     # the tail of our own voice, misheard
        if active and not self.soft:
            if rest is None and not sk.is_stopish(u.text) and len(sk.words(u.text)) <= 3:
                u.text = self.ears.stt.refine(u)      # a lone "stop" is easily misheard: listen again
                rest = sk.after_wake(u.text)
            if sk.is_stopish(u.text) or (rest is not None and sk.is_stopish(rest)):
                self.interrupt()
                self.blip(660, 440)
                self.stay_awake()
                return
            if rest is None and not sk.is_quit(u.text) and not sk.is_bye(u.text):
                return                     # chatter while busy
            self.interrupt()
        elif rest is None and not (self.awake_until and u.began <= self.awake_until):
            return                         # not talking to us; deliberately not logged
        elif self.soft:
            self.player.stop()
        self.heard_end = u.ended
        if rest is not None and len(rest) < 2:
            return self.greet()
        self.request(u, u.text if rest is None else rest)

    def greet(self):
        first = time.monotonic() - self.last_wake > 3600 or not self.last_wake
        self.last_wake = time.monotonic()
        self.orb.caption("you", "")
        self.soft = True
        self.say(self.HELLO if first else random.choice(self.YES), keep=True)
        self.stay_awake()

    def interrupt(self):
        self.cancel.set()
        self.player.stop()
        if self.turn is not None:
            self.turn.join(5)
        self.turn = None

    def request(self, u, text):
        self.last_wake = time.monotonic()
        self.stay_awake()
        if self.quick(text):
            return
        self.show("thinking")
        better = self.ears.stt.refine(u)
        if better != u.text:
            log("recheck", f"{u.text!r} -> {better!r} ({u.logprob:.2f})")
            rest = sk.after_wake(better)
            text = better if rest is None else (rest or text)
            if self.quick(text):
                return
        self._approval(text)
        log("You", text)
        self.orb.caption("you", text)
        self.cancel = threading.Event()
        self.turn = threading.Thread(target=self._ask, args=(text, self.cancel), daemon=True)
        self.turn.start()

    def quick(self, text):
        """Things that don't need Claude. True if handled."""
        t = " ".join(sk.words(text))
        if sk.is_stop(text) and not self._pending():
            self.blip(660, 440)
            return True
        if sk.is_quit(text):
            log("You", text)
            self.say(f"Shutting down. Goodbye, {USER}.", keep=True)
            self.player.wait(8)
            self.running = False
            return True
        if sk.is_bye(text):
            log("You", text)
            self.say(self.BYE, keep=True)
            self.player.wait(6)
            self.awake_until = 0.0
            self.brain.fresh()
            return True
        if t in ("repeat that", "say that again", "what did you say", "come again", "repeat"):
            self.say(self.last_reply or "I haven't said anything yet.")
            return True
        if t in ("new conversation", "start over", "forget that", "new chat", "start a new conversation"):
            self.brain.fresh()
            self.say("Okay, fresh start.", keep=True)
            return True
        for name, label in (("fast", "fast"), ("natural", "natural"), ("natural", "normal")):
            if t in (f"use the {label} voice", f"switch to the {label} voice", f"switch to {label} voice", f"{label} voice"):
                self.player.voices.name = name
                self.say(f"This is the {name} voice.")
                return True
        action = self.skills.match(text)
        if action is None:
            return False
        log("You", text)
        self.orb.caption("you", text)
        out = action()
        if out:
            self.last_reply = out
            self.say(out)
        else:
            self.blip(880, 1320)
        return True

    # ---- spoken approval for risky actions (see guard.py)
    def _pending(self):
        try:
            with open(os.path.join(STATE, "pending.json"), encoding="utf-8") as f:
                return time.time() - json.load(f)["at"] < 120
        except (OSError, ValueError, KeyError):
            return False

    def _approval(self, text):
        asked = "?" in self.last_reply and RISKY_TALK.search(self.last_reply)
        yes = sk.is_yes(text) and bool(self._pending() or asked)
        self._forget_approval()
        if yes:
            with open(os.path.join(STATE, "approved.json"), "w", encoding="utf-8") as f:
                json.dump({"until": time.time() + 60}, f)
            log("approved", text)

    @staticmethod
    def _forget_approval():
        for n in ("pending.json", "approved.json"):
            try:
                os.remove(os.path.join(STATE, n))
            except OSError:
                pass

    # ---- one Claude turn, on its own thread
    def _ask(self, text, cancel):
        chunks, head, said = Chunker(), "", threading.Event()

        def out(parts):
            for p in parts:
                if not cancel.is_set():
                    said.set()
                    self.player.say(p)

        def on_text(piece):
            nonlocal head
            if not said.is_set() and not chunks.buf:
                head += piece
                h = head.strip()
                if "SKIP".startswith(h[:4]):       # may turn out to be SKIP: hold it back
                    return
                piece = head
            out(chunks.add(piece))

        def on_tool(label):
            self.orb.note(label)
            log("tool", label)
            out(chunks.flush())
            if not said.is_set():
                self.show("thinking")

        def filler():
            for i, wait in enumerate((FILLER_SECONDS, 12, 25)):
                if cancel.wait(wait) or finished.is_set() or (i == 0 and said.is_set()):
                    return
                if not self.player.busy:
                    self.player.say(self.WAIT[i], keep=True)

        finished = threading.Event()
        threading.Thread(target=filler, daemon=True).start()
        try:
            full, status = self.brain.ask(text, on_text, on_tool, cancel)
        except Exception as e:
            full, status = repr(e), "error"
        finished.set()
        self.orb.note("")
        os.path.exists(os.path.join(STATE, "approved.json")) and self._drop_approved()
        if cancel.is_set() or status == "cancelled":
            log("stopped")
            return
        if status != "ok":
            log("error", f"{status}: {full[:300]}")
            self.say(self.SORRY, keep=True)
            return
        if full.strip().rstrip(".") == "SKIP":
            log("skipped", "not meant for me")
            self.heard_end = None
            self.awake_until = min(self.awake_until, time.monotonic() + 3)
            return
        out(chunks.flush())
        self.last_reply = " ".join(full.split())
        self.orb.caption("claude", self.last_reply)
        log("Claude", self.last_reply)
        self.player.wait(120)

    @staticmethod
    def _drop_approved():
        try:
            os.remove(os.path.join(STATE, "approved.json"))
        except OSError:
            pass


# ---------------------------------------------------------------- start-up
def build(orb=None, levels=None):
    levels = levels if levels is not None else {}
    os.makedirs(STATE, exist_ok=True)
    Assistant._forget_approval()
    log("start", "warming up")
    brain = Brain(style, CLAUDE_MODEL, CLAUDE_EFFORT)
    player = Player(Voices(HERE, VOICE, say_as=SAY_AS), on_level=lambda v: levels.__setitem__("voice", v))
    stt = Transcriber("base.en", os.path.join(HERE, "models", "whisper-small.en"))
    ears = Ears(stt, on_level=lambda v: levels.__setitem__("mic", v), playing=lambda: levels.get("voice", 0.0))
    a = Assistant(ears, player, brain, sk.Skills(sk.Windows(), sk.Timers(os.path.join(STATE, "timers.json")), USER), orb)
    player.voices.render(a.HELLO, keep=True)

    def prerender():
        for p in [*a.YES, *a.WAIT, a.BYE, a.SORRY, f"Shutting down. Goodbye, {USER}."]:
            player.voices.render(p, keep=True)
    threading.Thread(target=prerender, daemon=True).start()
    return a


def main(orb=None, levels=None):
    a = build(orb, levels)
    a.ears.open_mic()
    a.ears.start()
    log("Ready", "say 'hey Forge'")
    a.blip(660, 990)
    try:
        a.run()
    finally:
        a.brain.close()


def run_with_orb():
    """Qt owns the main thread (the orb); the assistant runs on a worker thread."""
    import signal
    from PySide6.QtCore import QMetaObject, Qt, QTimer
    from PySide6.QtWidgets import QApplication
    from orb import Orb

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    levels = {"mic": 0.0, "voice": 0.0}
    orb = Orb(levels)

    class Bridge:
        def state(self, s): orb.signals.state.emit(s)
        def caption(self, who, text): orb.signals.caption.emit(who, text)
        def note(self, text): orb.signals.note.emit(text)

    def work():
        try:
            main(Bridge(), levels)
        except Exception as e:
            import traceback
            traceback.print_exc()
            log("error", f"assistant stopped: {e!r}")
        finally:
            QMetaObject.invokeMethod(app, "quit", Qt.QueuedConnection)

    threading.Thread(target=work, daemon=True).start()
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    keepalive = QTimer()                   # lets Python notice Ctrl+C while Qt is running
    keepalive.timeout.connect(lambda: None)
    keepalive.start(500)
    app.exec()


def single_instance():
    """Only one listener at a time, otherwise every reply would be spoken twice."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = k32.CreateMutexW(None, False, "Global\\HelloClaudeVoiceAssistant")
    if ctypes.get_last_error() == 183:     # ERROR_ALREADY_EXISTS
        sys.exit(0)
    return handle


if __name__ == "__main__":
    _MUTEX = single_instance()
    if sys.stdout is None or sys.stderr is None:      # started hidden (pythonw): log to a file
        path = os.path.join(HERE, "hello_claude.log")
        if os.path.exists(path) and os.path.getsize(path) > 1_000_000:
            os.replace(path, path + ".old")
        sys.stdout = sys.stderr = open(path, "a", encoding="utf-8", buffering=1)
    try:
        main() if "--no-orb" in sys.argv else run_with_orb()
    except KeyboardInterrupt:
        pass
