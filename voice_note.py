"""Records a WhatsApp voice note in Forge's voice through VB-Cable.

usage: voice_note.py "text"   (the target chat must already be open)
Clicks the mic button, plays the speech into CABLE Input, then clicks send.
The default microphone is switched to CABLE Output only while recording.
"""
import ctypes, json, os, subprocess, sys, time

import numpy as np
import sounddevice as sd
from piper_tts.phonemize_espeak import ESPEAK_LOCK

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
from kokoro_voice import KokoroVoice

with open(os.path.join(here, "config.json"), encoding="utf-8-sig") as f:
    cfg = json.load(f)["voice_note"]
CABLE_MIC = cfg["cable_mic"]      # device id of "CABLE Output"
REAL_MIC = cfg["real_mic"]        # device id of your normal microphone
BUTTON = tuple(cfg["button"])     # screen position of WhatsApp's mic button

user32 = ctypes.windll.user32
user32.SetProcessDPIAware()


def set_mic(device):
    script = os.path.join(here, "set-audio.ps1")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, device],
                   check=True, capture_output=True)


def click():
    title = ctypes.create_unicode_buffer(200)
    user32.GetWindowTextW(user32.GetForegroundWindow(), title, 200)
    if "WhatsApp" not in title.value:
        sys.exit("WhatsApp is not in front, nothing clicked")
    user32.SetCursorPos(*BUTTON)
    user32.mouse_event(2, 0, 0, 0, 0)
    user32.mouse_event(4, 0, 0, 0, 0)


voice = KokoroVoice(os.path.join(here, "models", "kokoro"), "am_michael")
if any("\u0900" <= c <= "\u097f" for c in sys.argv[1]):   # Urdu/Hindi: write it in Devanagari
    def urdu(text):
        with ESPEAK_LOCK:
            ph = "".join("".join(s) for s in voice.espeak.phonemize("hi", text))
        return ph.replace("r", "\u027e")
    voice.phonemes = urdu
audio = voice.synth(sys.argv[1])
loud = np.flatnonzero(np.abs(audio) > 0.003)   # cut the voice's own leading and trailing silence
audio = audio[max(loud[0] - 1200, 0):loud[-1] + 7200].astype(np.float32)
cable = next(i for i, d in enumerate(sd.query_devices())
             if d["name"].startswith("CABLE Input") and d["max_output_channels"] > 0)
try:
    set_mic(CABLE_MIC)
    time.sleep(1)
    click()
    time.sleep(0.25)
    sd.play(audio, 24000, device=cable)
    sd.wait()
    time.sleep(0.8)          # let the cable and WhatsApp catch the last word
    click()
    time.sleep(2)
finally:
    set_mic(REAL_MIC)
print("done", round(len(audio) / 24000, 1), "seconds")
