"""hearing.py - always-on ears: microphone -> speech detector -> Whisper -> Utterance queue.

Silero VAD (a tiny neural net) decides what is speech, so keyboard noise and music don't
wake Whisper up. Transcription starts during the pause at the end of a phrase, and the
pause needed is short for finished sentences and longer for ones that trail off ("and...").
Everything runs on this PC; audio is never stored or sent anywhere.
"""
import os
import queue
import re
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np

RATE = 16000
FRAME = 512                      # 32 ms, the size Silero expects
MS = FRAME * 1000 / RATE
PREROLL = 12                     # frames kept from before speech was detected
PEEK_MS = 220                    # start transcribing after this much silence
END_MS = 640                     # a finished phrase ends after this much silence
OVER_MS = 380                    # ...sooner when interrupting the bot
TRAIL_MS = 1500                  # ...but wait this long if it sounds unfinished
MIN_SPEECH_MS = 200
MAX_SECONDS = 25
SURE = -0.45                     # average log-probability above which the fast model is trusted

NAMES = "Forge, WhatsApp, voice note"    # words the careful model should expect

def in_call():
    """True while call_agent.py is running (it holds this named lock until it exits)."""
    import ctypes
    k32 = ctypes.windll.kernel32
    handle = k32.OpenMutexW(0x00100000, False, "ForgeCallAgent")
    if handle:
        k32.CloseHandle(handle)
    return bool(handle)


UNFINISHED = re.compile(r"(\b(and|or|but|so|to|the|a|an|of|in|on|for|with|from|my|your|that|because|if|then|"
                        r"um|uh|like|is|are|can you|could you|please|also)|,|\.\.\.|-)\s*$", re.I)


@dataclass
class Utterance:
    text: str
    logprob: float
    audio: np.ndarray
    began: float                 # time.monotonic() when the person started / stopped talking
    ended: float


class SpeechDetector:
    def __init__(self):
        from faster_whisper.vad import get_vad_model
        self.net = get_vad_model().session
        self.reset()

    def reset(self):
        self.h = np.zeros((1, 1, 128), np.float32)
        self.c = np.zeros((1, 1, 128), np.float32)
        self.ctx = np.zeros(64, np.float32)

    def __call__(self, frame):
        x = np.concatenate([self.ctx, frame])[None].astype(np.float32)
        out, self.h, self.c = self.net.run(None, {"input": x, "h": self.h, "c": self.c})
        self.ctx = frame[-64:]
        return float(np.asarray(out).reshape(-1)[0])


class EchoGate:
    """Tells a person talking over the bot from the bot's own voice coming out of the speakers.

    Learns how loud the bot normally sounds in the mic compared with what is being played
    (near zero on headphones), and only lets through frames clearly louder than that."""

    def __init__(self):
        self.played, self.ratios = deque([0.0] * 12, 12), deque(maxlen=250)   # ~0.4 s, ~8 s
        self.hold = 0

    def person(self, mic, playing):
        self.played.append(playing)
        ref = max(self.played)
        if ref < 0.005:
            return True                      # nothing is playing
        usual = float(np.percentile(self.ratios, 90)) if len(self.ratios) >= 30 else 0.4
        if ref > 0.04:                       # in quiet gaps, room noise would look like loud echo
            self.ratios.append(mic / ref)
        if mic > 1.6 * usual * ref + 0.004:
            self.hold = 8                    # stay open ~0.25 s so quiet word endings survive
        self.hold -= 1
        return self.hold >= 0


GPU_LIBS = os.environ.get("FORGE_GPU_LIBS", "")
GPU_MODEL = os.environ.get("FORGE_GPU_MODEL", "large-v3-turbo")


def gpu_model():
    """The large turbo model on the graphics card, or None so the processor models are used."""
    try:
        for lib in ("cublas", "cudnn", "cuda_nvrtc"):
            path = os.path.join(GPU_LIBS, lib, "bin")
            if GPU_LIBS and path not in os.environ["PATH"]:
                os.environ["PATH"] = path + os.pathsep + os.environ["PATH"]
        from faster_whisper import WhisperModel
        model = WhisperModel(GPU_MODEL, device="cuda", compute_type="int8_float16")
        list(model.transcribe(np.zeros(RATE, np.float32), language="en", beam_size=1)[0])   # fails here if broken
        return model
    except Exception as e:
        print("graphics card hearing unavailable:", repr(e), flush=True)
        return None


class Transcriber:
    """Fast model for everything; the careful one only when the fast one is unsure."""

    def __init__(self, fast, careful=None, threads=6):
        self.lock = threading.Lock()
        big = gpu_model()
        if big:                                        # accurate and quick, so one model does both jobs
            self.fast, self.careful = big, None
            return
        from faster_whisper import WhisperModel
        self.fast = WhisperModel(fast, device="cpu", compute_type="int8", cpu_threads=threads)
        self.careful = WhisperModel(careful, device="cpu", compute_type="int8", cpu_threads=threads) if careful else None

    def _run(self, model, audio, hint="Forge"):
        if len(audio) < 2 * RATE:            # lone words are misheard without some silence around them
            audio = np.pad(audio, (RATE // 2, RATE // 2))
        with self.lock:
            segs, _ = model.transcribe(audio, language="en", beam_size=1, temperature=0.0,
                                       condition_on_previous_text=False, without_timestamps=True,
                                       hotwords=hint)
            segs = [s for s in segs if not (s.no_speech_prob > 0.6 and s.avg_logprob < -0.7)]
        text = " ".join(s.text.strip() for s in segs).strip()
        if not re.search(r"[A-Za-z0-9]", text):
            return "", -9.0
        return text, float(np.mean([s.avg_logprob for s in segs]))

    def quick(self, audio, over_bot=False):
        """over_bot: said while the bot was talking, so most likely one of these."""
        return self._run(self.fast, audio, "Stop. Wait. Cancel. Hey Forge, stop." if over_bot else "Forge")

    def refine(self, u):
        """Second opinion for a phrase the fast model wasn't sure about."""
        if u.logprob >= SURE or self.careful is None:
            return u.text
        return self._run(self.careful, u.audio, NAMES)[0] or u.text


class Ears:
    def __init__(self, transcriber, on_level=None, playing=None):
        self.stt, self.vad = transcriber, SpeechDetector()
        self.on_level = on_level or (lambda v: None)
        self.playing = playing or (lambda: 0.0)        # loudness of the bot's voice right now
        self.gate = EchoGate()
        self.idle = lambda: False                      # nobody is talking to us: save processor time
        self.frames, self.heard = queue.Queue(), queue.Queue()
        self.pool = ThreadPoolExecutor(1)
        self.talking = False
        self.alive = True
        self.last_frame = time.monotonic()
        self.stream = None

    # ---- microphone
    def open_mic(self):
        import sounddevice as sd
        self.stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=FRAME,
                                     callback=lambda d, n, t, s: self.feed(d[:, 0].copy()))
        self.stream.start()

    def feed(self, frame):
        if in_call():                # the call assistant is talking to someone: stay out of it
            return
        self.last_frame = time.monotonic()
        self.frames.put((self.last_frame, frame))

    def _reopen_mic(self):
        """The mic went quiet (unplugged, device switched): start over with the current default."""
        import sounddevice as sd
        try:
            self.stream.abort()
            self.stream.close()
        except Exception:
            pass
        self.last_frame = time.monotonic()
        try:
            sd._terminate()
            sd._initialize()
            self.open_mic()
        except Exception:
            pass                 # tried again after the next silence

    # ---- segmentation
    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        pre, speech, run, silent, peek, peek_at = [], [], 0, 0, None, 0
        began = ended = 0.0
        over_bot, peeks = False, 0
        while self.alive:
            try:
                now, f = self.frames.get(timeout=0.5)
            except queue.Empty:
                if self.stream is not None and time.monotonic() - self.last_frame > 4:
                    self._reopen_mic()
                continue
            level = float(np.sqrt(np.mean(f * f)))
            self.on_level(level)
            p = self.vad(f)
            playing = self.playing()
            person = self.gate.person(level, playing)
            if not person:
                p = 0.0
                if speech:
                    f = f * 0.1                           # keep our own voice out of the recording
            if not speech:
                pre = (pre + [f])[-PREROLL:]
                run = run + 1 if p > 0.5 else 0
                if run >= 3:
                    over_bot = playing >= 0.005 or max(self.gate.played) >= 0.005
                    if over_bot:
                        pre = [x * 0.1 for x in pre[:-5]] + pre[-5:]
                    speech, silent, peek, began, peeks = pre[:], 0, None, now - 3 * MS / 1000, 0
                    voiced, pre, run, self.talking = 3, [], 0, True
                continue
            speech.append(f)
            if p > 0.35:
                silent, peek, ended = 0, None, now
                voiced += 1
            else:
                silent += MS
            full = len(speech) * MS >= MAX_SECONDS * 1000
            if voiced * MS < (MIN_SPEECH_MS if playing < 0.005 else 100):
                if silent >= END_MS:                      # click or cough
                    speech, self.talking = [], False
                continue
            eager = PEEK_MS if not self.idle() else 380 if peeks == 0 else END_MS
            if peek is None and (silent >= eager or full):
                peeks += 1
                peek = self.pool.submit(self.stt.quick, np.concatenate(speech), over_bot)
            if peek is None or not (silent >= (OVER_MS if over_bot else END_MS) or full):
                continue
            if not peek.done() and not full:
                continue                                  # keep listening until the text is in
            try:
                text, lp = peek.result()
            except Exception as e:
                print("hearing error:", repr(e), flush=True)
                text, lp = "", -9.0
            if text and UNFINISHED.search(text) and silent < TRAIL_MS and not full:
                continue
            audio = np.concatenate(speech)
            speech, self.talking = [], False
            self.vad.reset()
            if text:
                self.heard.put(Utterance(text, lp, audio, began, ended))
