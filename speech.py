"""speech.py - turning text into sound, with instant stop.

Two offline voices: "natural" (Kokoro) and "fast" (Piper). Text is queued in small pieces;
each piece is rendered while the previous one plays, and stop() cuts the sound off mid-word.
"""
import os
import queue
import re
import threading
import time

import numpy as np

RATE = 24000
BLOCK = 480                      # 20 ms

ABBREV = re.compile(r"\b(mr|mrs|ms|dr|st|vs|etc|e\.g|i\.e|no|approx)\.$", re.I)
SENTENCE = re.compile(r"[.!?…][\"')\]]*\s+|\n+")
CLAUSE = re.compile(r"[,;:—]\s+|\s[–-]\s")
from hearing import in_call


def clean(text, say_as=None):
    """Strip what shouldn't be read aloud and fix what would be mispronounced."""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "a link", text)
    text = re.sub(r"[*_#`>|~]", "", text)
    text = text.replace("°C", " degrees").replace("°F", " degrees").replace("°", " degrees").replace("&", " and ")
    text = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", text)
    for k, v in (say_as or {}).items():
        text = re.sub(rf"\b{re.escape(k)}\b", v, text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip()


class Chunker:
    """Cuts streaming text into speakable pieces. The very first piece may end at a comma,
    so the voice starts sooner."""

    def __init__(self):
        self.buf, self.first = "", True

    def add(self, piece):
        self.buf += piece
        out = []
        while True:
            cut = None
            for m in SENTENCE.finditer(self.buf):
                if not ABBREV.search(self.buf[:m.end()].rstrip()):
                    cut = m.end()
                    break
            if self.first:
                c = next((m for m in CLAUSE.finditer(self.buf) if m.start() >= 14), None)
                if c and (cut is None or c.end() < cut):
                    cut = c.end()
            if cut is None:
                return out
            part, self.buf = self.buf[:cut].strip(), self.buf[cut:]
            if part:
                out.append(part)
                self.first = False

    def flush(self):
        part, self.buf = self.buf.strip(), ""
        if part:
            self.first = False
        return [part] if part else []


class Voices:
    def __init__(self, here, name="natural", kokoro="am_michael", say_as=None):
        self.here, self.kokoro_name, self.say_as = here, kokoro, say_as or {}
        self.loaded, self.lock, self.cache = {}, threading.Lock(), {}
        self.name = name

    def _load(self, name):
        if name not in self.loaded:
            if name == "natural":
                from kokoro_voice import KokoroVoice
                self.loaded[name] = KokoroVoice(os.path.join(self.here, "models", "kokoro"), self.kokoro_name).synth
            else:
                from piper_tts import PiperVoice, SynthesisConfig
                v = PiperVoice.load(os.path.join(self.here, "voices", "en_US-ryan-medium.onnx"))
                cfg, rate = SynthesisConfig(length_scale=0.92), v.config.sample_rate

                def piper(text):
                    a = np.concatenate([c.audio_float_array for c in v.synthesize(text, syn_config=cfg)])
                    n = int(len(a) * RATE / rate)
                    return np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(np.float32)
                self.loaded[name] = piper
        return self.loaded[name]

    def render(self, text, keep=False):
        text = clean(text, self.say_as)
        if not re.search(r"\w", text):
            return np.zeros(0, np.float32)
        key = (self.name, text)
        with self.lock:
            if key in self.cache:
                return self.cache[key]
            try:
                audio = self._load(self.name)(text)
            except Exception:
                if self.name == "fast":
                    raise
                self.name = "fast"               # natural voice broken: carry on with the other
                audio = self._load("fast")(text)
            if keep:
                self.cache[key] = audio
            return audio


class SpeakerSink:
    """Default output device, reopened for each burst so it follows device changes."""
    def open(self):
        import sounddevice as sd
        self.s = sd.OutputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK, latency="low")
        self.s.start()

    def write(self, block):
        self.s.write(block.reshape(-1, 1))

    def close(self, now=False):
        try:
            self.s.abort() if now else self.s.stop()
            self.s.close()
        except Exception:
            pass


class Player:
    def __init__(self, voices, sink=None, on_level=None, on_start=None):
        self.voices, self.sink = voices, sink or SpeakerSink()
        self.on_level = on_level or (lambda v: None)
        self.on_start = on_start or (lambda: None)      # called when sound actually begins
        self.talked_over = lambda: False                # is someone talking right now? then play quietly
        self.texts, self.sounds = queue.Queue(), queue.Queue(maxsize=3)
        self.gen = 0                                    # bumped by stop(): older pieces are dropped
        self.pending = 0
        self.cv = threading.Condition()
        self.last_sound = 0.0
        self.recent = []                                # (time, text) lately spoken, to recognise echo
        threading.Thread(target=self._render, daemon=True).start()
        threading.Thread(target=self._play, daemon=True).start()

    def say(self, text, keep=False):
        if in_call():                # the call would pick up our voice as the caller's
            return
        with self.cv:
            self.pending += 1
            self.texts.put((self.gen, text, keep))

    def sound(self, audio):
        if in_call():
            return
        with self.cv:
            self.pending += 1
            self.texts.put((self.gen, audio, False))

    def stop(self):
        with self.cv:
            self.gen += 1

    @property
    def busy(self):
        return self.pending > 0

    def wait(self, timeout=None):
        with self.cv:
            return self.cv.wait_for(lambda: self.pending == 0, timeout)

    def echo_text(self):
        """What was being said during the last few seconds."""
        now = time.monotonic()
        self.recent = [(t, s) for t, s in self.recent if now - t < 20]
        return " ".join(s for _, s in self.recent)

    def _done(self):
        with self.cv:
            self.pending -= 1
            self.cv.notify_all()

    def _render(self):
        while True:
            gen, item, keep = self.texts.get()
            audio, text = None, ""
            t = time.monotonic()
            while self.talked_over() and gen == self.gen and time.monotonic() - t < 2.5:
                time.sleep(0.02)                        # let Whisper have the processor first
            if gen == self.gen:
                try:
                    if isinstance(item, str):
                        text, audio = item, self.voices.render(item, keep)
                    else:
                        audio = item
                except Exception as e:
                    print("voice error:", repr(e), flush=True)
            self.sounds.put((gen, text, audio))

    def _play(self):
        opened, gain = False, 1.0
        while True:
            try:
                gen, text, audio = self.sounds.get(timeout=0.15 if opened else None)
            except queue.Empty:
                self.sink.close()
                opened = False
                self.on_level(0.0)
                continue
            if gen == self.gen and audio is not None and len(audio):
                try:
                    if not opened:
                        self.sink.open()
                        opened = True
                    self.recent.append((time.monotonic(), text))
                    self.on_start()
                    pad = (-len(audio)) % BLOCK
                    for block in np.pad(audio, (0, pad)).reshape(-1, BLOCK):
                        if gen != self.gen:
                            self.sink.close(now=True)
                            opened = False
                            break
                        gain += ((0.25 if self.talked_over() else 1.0) - gain) * 0.3
                        block = np.ascontiguousarray(block * gain, dtype=np.float32)
                        self.sink.write(block)
                        self.last_sound = time.monotonic()
                        self.on_level(float(np.sqrt(np.mean(block * block))))
                except Exception as e:
                    print("speaker error:", repr(e), flush=True)
                    self.sink.close(now=True)
                    opened = False
            self._done()


def chime(notes, length=0.11, volume=0.12):
    out = []
    for f in notes:
        t = np.arange(int(RATE * length)) / RATE
        out.append(np.sin(2 * np.pi * f * t) * np.minimum(1, t / 0.008) * np.exp(-t * 14) * volume)
    return np.concatenate(out).astype(np.float32)
