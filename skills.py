"""skills.py - understanding wake/stop phrases, and simple commands done instantly without Claude.

match(text) returns a function to run, or None when the request should go to Claude.
Patterns must cover the whole sentence, so anything unusual is left to Claude.
"""
import ctypes
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime
from difflib import SequenceMatcher

# ---------------------------------------------------------------- wake and stop phrases
CLAUDE_LIKE = {"forge", "forged", "forges", "fourge", "forg", "forj"}
CLAUDE_MAYBE = {"george", "gorge", "ford", "forth", "fort", "four", "porch", "fudge"}   # only after hello/hey/hi


def words(text):
    return re.findall(r"[a-z0-9']+", text.lower().replace("’", "'"))


def after_wake(text):
    """None if the wake phrase isn't there, else whatever was said after it ('' for nothing)."""
    toks = list(re.finditer(r"[A-Za-z0-9'’]+", text))
    ws = [t.group().lower().replace("’", "'") for t in toks]
    for i, w in enumerate(ws):
        prev = ws[i - 1] if i else ""
        if prev in ("hello", "hey", "hi", "hullo") and (w in CLAUDE_LIKE or w in CLAUDE_MAYBE):
            return text[toks[i].end():].lstrip(" ,.!?-:;").strip()
    return None


STOP = re.compile(r"^(no |hey |ok |okay |please |just |forge |hey forge )*(stop( (it|that|talking|there|please|now))?|wait( stop)?|cancel( (that|it))?|"
                  r"quiet|be quiet|silence|enough|that's enough|shut up|never ?mind|hold on|pause)( please| forge| now)*$")
BYE = re.compile(r"^((ok|okay|alright|thanks|thank you|no|yeah|good|i'll call you|i will call you) )*(good ?bye|good ?night|bye( bye)?|that's all|that is all|"
                 r"that will be all|stop listening|(you can )?go to sleep|leave me|i didn't call you|nothing)"
                 r"( forge| for now| right now| now| thanks| thank you| i'll call you| i will call you)*$")
QUIT = re.compile(r"^(ok |okay |please |just |lord |forge |now )*(shut|turn|switch|power|close|kill|quit|exit)( down| off)? (yourself|the assistant|the voice assistant|"
                  r"the voice bot|the bot|hello forge)( down| off)?( please| now| forge| i'll .*| i will .*)*$")
YES = re.compile(r"^(forge |ok |okay |um |uh )*(yes|yeah|yep|yup|sure|go ahead|do it|confirm(ed)?|of course|absolutely|please do|proceed)\b")
NO = re.compile(r"\b(no|not|don't|stop|cancel|wait|never)\b")


def is_stop(t): return bool(STOP.match(" ".join(words(t))))
def is_stopish(t):
    """Looser: only for short phrases said over the bot, where the worst case is that it goes quiet."""
    return is_stop(t) or bool(re.match(r"^(hey |forge |no )*(st[aou]m?p\w*|stoppe?d?|stock|stob|starboard|dump|top)'?( it| that| now| talking)?$", " ".join(words(t))))


def is_bye(t): return bool(BYE.match(" ".join(words(t))))
def is_quit(t): return bool(QUIT.match(" ".join(words(t))))


def is_yes(t):
    s = " ".join(words(t))
    return bool(YES.match(s)) and not NO.search(s)


def is_scrap(t):
    """One or two stray words that aren't an answer or a command."""
    ws = words(t)
    return len(ws) <= 2 and not (is_stop(t) or is_yes(t) or is_bye(t) or is_quit(t) or NO.search(" ".join(ws)))


def is_echo(heard, spoken):
    """Is this phrase the bot hearing itself? Tolerates "9:09 PM" coming back as "9 0 9 p.m."."""
    mine, theirs = words(heard), set(words(spoken))
    if not mine or not theirs:
        return False
    if sum(w in theirs for w in mine) / len(mine) >= 0.7:
        return True
    if is_stop(heard) or after_wake(heard) is not None:
        return False                       # never swallow a command on a loose match
    a, b = "".join(mine), "".join(words(spoken))
    blocks = SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
    return sum(m.size for m in blocks if m.size >= 3) / len(a) >= 0.75


# ---------------------------------------------------------------- numbers and durations
UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                    "fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if w != "_"}


def number(s):
    s = s.lower().replace("-", " ").strip()
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return float(s)
    total, seen = 0, False
    for w in s.split():
        if w in UNITS: total += UNITS[w]
        elif w in TENS: total += TENS[w]
        elif w == "hundred": total = max(1, total) * 100
        elif w in ("a", "an"): total += 1
        elif w == "and": continue
        else: return None
        seen = True
    return float(total) if seen else None


def duration(s):
    s = s.lower().replace("half an hour", "30 minutes").replace("half a minute", "30 seconds").replace("quarter of an hour", "15 minutes")
    s = re.sub(r"\b(an|one) hour and a half\b|\bone and a half hours\b", "90 minutes", s)
    total, rest = 0.0, s
    for m in re.finditer(r"([a-z0-9.\- ]+?)\s*(hour|hr|minute|min|second|sec)s?\b", s):
        n = number(re.sub(r"^\s*and\s+", "", m.group(1).strip()))
        if n is None:
            return None
        total += n * {"h": 3600, "m": 60, "s": 1}[m.group(2)[0]]
        rest = rest.replace(m.group(0), " ", 1)
    return total if total and not re.sub(r"\band\b|\s", "", rest) else None


def spoken(seconds):
    seconds, parts = int(round(seconds)), []
    for size, name in ((3600, "hour"), (60, "minute"), (1, "second")):
        n, seconds = divmod(seconds, size)
        if n:
            parts.append(f"{n} {name}{'s' if n != 1 else ''}")
    return " and ".join(parts) or "a moment"


# ---------------------------------------------------------------- timers (survive a restart)
class Timers:
    def __init__(self, path):
        self.path, self.lock = path, threading.Lock()
        try:
            with open(path, encoding="utf-8") as f:
                self.items = json.load(f)
        except (OSError, ValueError):
            self.items = []

    def _save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(self.items, f)
        os.replace(self.path + ".tmp", self.path)

    def add(self, seconds, say):
        with self.lock:
            self.items.append({"at": time.time() + seconds, "say": say})
            self._save()

    def due(self):
        with self.lock:
            now = time.time()
            out = [t for t in self.items if t["at"] <= now]
            if out:
                self.items = [t for t in self.items if t["at"] > now]
                self._save()
            return out

    def clear(self):
        with self.lock:
            n, self.items = len(self.items), []
            self._save()
            return n


# ---------------------------------------------------------------- Windows actions
class Windows:
    MUTE, DOWN, UP, NEXT, PREV, PLAY = 0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB3

    def __init__(self):
        self.apps = {}
        threading.Thread(target=self._scan, daemon=True).start()

    def _scan(self):
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command",
                                  "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                                 capture_output=True, text=True, encoding="utf-8", timeout=60,
                                 stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW).stdout
            self.apps = {a["Name"]: a["AppID"] for a in json.loads(out)}
        except Exception as e:
            print("app list unavailable:", repr(e), flush=True)

    def key(self, code, times=1):
        for _ in range(times):
            ctypes.windll.user32.keybd_event(code, 0, 1, 0)
            ctypes.windll.user32.keybd_event(code, 0, 3, 0)

    def volume(self, percent):
        self.key(self.DOWN, 50)              # each press is 2%
        self.key(self.UP, round(percent / 2))

    def launch(self, name):
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + self.apps[name]])

    def find_app(self, said):
        said = " ".join(words(said))
        best, score = None, 0.0
        for name in self.apps:
            n = " ".join(words(name))
            if re.search(r"\b(uninstall|help|manual|manuals|documentation)\b", n):
                continue
            s = 1.0 if said == n else SequenceMatcher(None, said, n).ratio()
            if len(said) >= 4 and s < 1 and re.search(rf"\b{re.escape(said)}\b", n):
                s = max(s, 0.9 - 0.002 * len(n))
            if s > score:
                best, score = name, s
        return best if score >= 0.84 else None


ALIASES = {"siege": "Tom Clancy's Rainbow Six Siege", "rainbow six": "Tom Clancy's Rainbow Six Siege",
           "chrome": "Google Chrome", "edge": "Microsoft Edge", "vs code": "Visual Studio Code", "vscode": "Visual Studio Code",
           "epic games": "Epic Games Launcher", "epic": "Epic Games Launcher", "file manager": "File Explorer",
           "files": "File Explorer", "ubisoft": "Ubisoft Connect"}


class Skills:
    """Each handler returns the words to say ('' = just a soft chime)."""

    def __init__(self, win, timers, user):
        self.win, self.timers, self.user = win, timers, user

    def match(self, text):
        t = " ".join(words(text.replace("%", " percent")))
        t = re.sub(r"^((ok|okay|please|can you|could you|will you|would you|just|now|and|forge|hey)\s+)+", "", t)
        t = re.sub(r"(\s+(please|for me|now|forge|thanks|thank you))+$", "", t)
        w = self.win

        if re.fullmatch(r"(what time is it|what's the time|what is the time|tell me the time|the time)( right)?", t):
            return lambda: f"It's {datetime.now().strftime('%I:%M %p').lstrip('0')}."
        if re.fullmatch(r"(what's|what is|tell me) (the date|today's date|the date today)|what day is it( today)?|what's today", t):
            return lambda: f"It's {datetime.now():%A, %B} {datetime.now().day}."

        m = re.fullmatch(r"(?:set|turn|put|change)?\s*(?:the |my )?(?:volume)(?: up| down)?(?: to| at)? ([a-z0-9 ]+?)(?: percent)?", t) \
            or re.fullmatch(r"(?:set|turn|put) (?:the |my )?volume (?:up |down )?to ([a-z0-9 ]+?)(?: percent)?", t)
        if m and (n := number(m.group(1))) is not None and 0 <= n <= 100:
            return lambda: (w.volume(n), f"Volume {int(n)} percent.")[1]
        if re.fullmatch(r"(turn |bring )?(the |it )?(volume |sound )?up( a bit| a little)?|turn (the volume|the sound|it) up( a bit| a little)?|volume up|louder|make it louder", t) and t != "up":
            return lambda: (w.key(w.UP, 5), "")[1]
        if re.fullmatch(r"turn (the volume|the sound|it) down( a bit| a little)?|turn down the (volume|sound)|volume down|quieter|make it quieter|lower the volume", t):
            return lambda: (w.key(w.DOWN, 5), "")[1]
        if re.fullmatch(r"(mute|unmute)( the)?( sound| volume| pc| computer| audio)?", t):
            return lambda: (w.key(w.MUTE), "")[1]
        if re.fullmatch(r"(pause|resume|play|unpause)( the| my)?( music| song| video| spotify)?", t):
            return lambda: (w.key(w.PLAY), "")[1]
        if re.fullmatch(r"(next|skip)( the| this)?( song| track| one)?|(play )?(the )?next (song|track)", t):
            return lambda: (w.key(w.NEXT), "")[1]
        if re.fullmatch(r"(previous|last) (song|track)|(play )?(the )?previous (song|track)|go back a (song|track)", t):
            return lambda: (w.key(w.PREV, 2), "")[1]

        m = re.fullmatch(r"(?:set|start|make|put on|create)?\s*(?:a |an |the )?timer (?:for|of) (.+)", t) \
            or re.fullmatch(r"(?:set|start) (?:a |an )?(.+?) timer", t)
        if m and (s := duration(m.group(1))):
            return lambda: (self.timers.add(s, f"{self.user}, your {spoken(s)} timer is done."), f"Timer set for {spoken(s)}.")[1]
        m = re.fullmatch(r"remind me in (.+?) to (.+)", t)
        what, long = (m.group(2), m.group(1)) if m else (None, None)
        if not m and (m := re.fullmatch(r"remind me to (.+) in (.+)", t)):
            what, long = m.group(1), m.group(2)
        if m and (s := duration(long)):
            yours = re.sub(r"\bmy\b", "your", re.sub(r"\bme\b", "you", what))
            return lambda: (self.timers.add(s, f"{self.user}, a reminder to {yours}."), f"I'll remind you in {spoken(s)}.")[1]
        if re.fullmatch(r"(cancel|stop|clear|delete|remove) (the |my |all |all the |all my )?(timers?|reminders?)", t):
            return lambda: "Cancelled." if self.timers.clear() else "There aren't any timers running."
        if re.fullmatch(r"(how much time is left|how long is left|how long left)( on (the|my) timer)?|(what|which) timers (do i have|are running)", t):
            return self._left

        m = re.fullmatch(r"(?:open|launch|start|run|turn on|open up)(?: the| my| up)? (.+?)(?: app| application)?", t)
        if m and len(m.group(1).split()) <= 5:
            said = m.group(1)
            app = ALIASES.get(said)
            app = app if app in w.apps else w.find_app(said)
            if app:
                nice = re.sub(r"^(Tom Clancy's |Google |Microsoft )", "", app)
                return lambda: (w.launch(app), f"Opening {nice}.")[1]
        return None

    def _left(self):
        items = sorted(t["at"] for t in self.timers.items)
        if not items:
            return "There aren't any timers running."
        more = f", and {len(items) - 1} more after that" if len(items) > 1 else ""
        return f"{spoken(max(1, items[0] - time.time()))} left{more}."
