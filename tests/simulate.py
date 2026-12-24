"""Whole conversations with a synthetic person: speech goes in the "mic", the bot's voice goes to a
silent speaker (and echoes back into the mic). Uses the real Claude; volume/app actions are faked.
Run: python tests\\simulate.py [quick|claude]"""
import os, sys, tempfile, threading, time
import numpy as np
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, HERE); sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hello_claude as hc, skills as sk, hearing, speech
from kokoro_voice import KokoroVoice

ECHO = float(os.environ.get("ECHO", 0.15))      # 0 = headphones
levels, did, echo = {}, [], []
class FakeWin(sk.Windows):
    def __init__(self): self.apps = {"Spotify": "x", "Discord": "x", "Google Chrome": "x"}
    def key(self, c, times=1): did.append(("key", c))
    def volume(self, n): did.append(("volume", n))
    def launch(self, n): did.append(("open", n))
class SilentSpeaker:
    def open(self): self.t = time.monotonic()
    def write(self, b):
        echo.append(b.copy()); self.t += len(b) / speech.RATE
        time.sleep(max(0, self.t - time.monotonic()))
    def close(self, now=False): pass

hc.sk.Windows = FakeWin
hc.STATE = tempfile.mkdtemp(); hc.REMINDERS = os.path.join(hc.STATE, "reminders.jsonl")
a = hc.build(levels=levels); a.player.sink = SilentSpeaker()
person = KokoroVoice(os.path.join(HERE, "models", "kokoro"), "bm_george", 1.0)
mic, rng = [], np.random.default_rng(1)
def to16(x, r):
    n = int(len(x) * 16000 / r); return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)
def mic_loop():
    t, buf, eb = time.monotonic(), np.zeros(0, np.float32), np.zeros(0, np.float32)
    while True:
        while mic: buf = np.concatenate([buf, mic.pop(0)])
        while echo: eb = np.concatenate([eb, to16(echo.pop(0), speech.RATE)])
        f = rng.normal(0, 0.003, hearing.FRAME).astype(np.float32)
        n = min(len(buf), hearing.FRAME); f[:n] += buf[:n]; buf = buf[n:]
        n = min(len(eb), hearing.FRAME); f[:n] += eb[:n] * ECHO; eb = eb[n:]
        a.ears.feed(f); t += hearing.FRAME / 16000; time.sleep(max(0, t - time.monotonic()))
voices = {}
def say(text):
    x = to16(person.synth(text), 24000); mic.append(x / np.abs(x).max() * 0.25); return len(x) / 16000
said = []; real_say = a.player.say
def spy(text, keep=False): said.append(text); real_say(text, keep)
a.player.say = spy
threading.Thread(target=mic_loop, daemon=True).start(); a.ears.start(); runner = threading.Thread(target=a.run, daemon=True); runner.start()

results = []
threading.Timer(110, lambda: (print('TIMED OUT', flush=True), a.brain.close(), os._exit(1))).start()
def step(what, ok, timeout=12, hold=0.0):
    """Say it, wait until ok() holds (or, for silence tests, hold the whole time)."""
    said.clear(); did.clear(); a.latency = None
    time.sleep(say(what) if what else 0)
    end = time.monotonic() + (hold or timeout)
    good = False
    while time.monotonic() < end:
        good = bool(ok())
        if (good and not hold) or (hold and not good): break
        time.sleep(0.05)
    if not hold:
        t = time.monotonic() + 0.5
        while a.latency is None and time.monotonic() < t: time.sleep(0.02)
    lat = f"{a.latency:.2f}s" if a.latency else "  -  "
    results.append(good); print(f"   {'PASS' if good else 'FAIL'} {lat} | {what or '(silence)'} | {' '.join(said)[:120]} {did or ''}", flush=True)
def settle():
    t = time.monotonic() + 25
    while (a.active or a.ears.talking) and time.monotonic() < t: time.sleep(0.05)
    time.sleep(0.3)

text = lambda: " ".join(said).lower()
time.sleep(3)
part = sys.argv[1] if len(sys.argv) > 1 else "all"
if part in ("quick", "all"):
    step("Okay good, let's push the left side now.", lambda: not said and not did, hold=3)
    step("Hey Forge.", lambda: hc.USER.lower() in text()); settle()
    step("What time is it?", lambda: "it's" in text()); settle()
    step("Set a timer for ten minutes.", lambda: "timer set for 10 minutes" in text()); settle()
    step("Open Spotify.", lambda: ("open", "Spotify") in did); settle()
    step("Turn the volume down to thirty percent.", lambda: ("volume", 30.0) in did); settle()
    a.skills.timers.clear(); a.skills.timers.add(0.5, "Sam, your timer is done.")
    step("", lambda: "timer is done" in text()); settle()
    step("Goodbye Forge.", lambda: "goodbye" in text()); settle()
    step("What time is it?", lambda: not said, hold=3)
if part in ("stop", "all"):
    STORY = "Once upon a time there was a very small dragon. He lived on top of a cold mountain. Every morning he looked down at the village. The people there baked bread and sang songs. He wanted to join them more than anything. One day he packed a tiny bag. Then he walked all the way down the hill. Nobody was afraid of him at all. "
    for word in ("Stop.", "Hey Forge, stop.", "Wait.", "Never mind.", "Stop it."):
        clip = to16(person.synth(word), 24000); clip = clip / np.abs(clip).max() * 0.25
        a.stay_awake(60)
        for s in STORY.split(". "): a.player.say(s + ".")
        time.sleep(5); mic.append(clip); time.sleep(len(clip) / 16000); t = time.monotonic()
        while a.player.busy and time.monotonic() - t < 8: time.sleep(0.01)
        dt = time.monotonic() - t; results.append(dt < 3); print(f"   {'PASS' if dt < 3 else 'FAIL'} quiet {dt:.2f}s after {word!r}", flush=True)
        a.player.stop(); settle(); time.sleep(0.5)
if part in ("claude", "all"):
    step("Hey Forge, how are you doing today?", lambda: len(text()) > 5, 15); settle()
    step("What is the capital of Japan?", lambda: "tokyo" in text(), 15); settle()
    step("How much free space is on my C drive?", lambda: "gig" in text() or "gb" in text(), 25); settle()
    step("Tell me a very long story about a dragon.", lambda: a.player.last_sound > time.monotonic() - 0.2 and len(said) > 2, 15)
    time.sleep(4); t = time.monotonic(); step("Stop.", lambda: not a.active, 5); print(f"        silent {time.monotonic()-t:.2f}s after the word began"); settle()
    step("What was that story about?", lambda: "dragon" in text(), 15); settle()
    step("Dude, reload your gun, he is right behind you, shoot him.", lambda: not a.active and not said, 8); settle()
    step("Hey Forge, shut yourself down.", lambda: not a.running or "shutting" in text(), 8); runner.join(8); results.append(not runner.is_alive())
print(f"simulation {part}: {sum(results)}/{len(results)} passed"); a.brain.close(); os._exit(not all(results))
