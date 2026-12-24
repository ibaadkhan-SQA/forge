"""kokoro_voice.py - the Kokoro-82M neural voice, running offline on the CPU.

Text -> phonemes (espeak-ng, bundled with piper-tts) -> Kokoro ONNX -> 24 kHz audio.
"""
import json
import os
import re

import numpy as np
import onnxruntime as ort
from piper_tts.phonemize_espeak import ESPEAK_LOCK, EspeakPhonemizer

RATE = 24000
MAX_TOKENS = 500

# espeak-ng spelling -> the phoneme alphabet Kokoro was trained on (order matters)
_US = [("ʔˌn̩", "tᵊn"), ("ʔn̩", "tᵊn"), ("aɪ", "I"), ("aʊ", "W"), ("dʒ", "ʤ"), ("eɪ", "A"), ("tʃ", "ʧ"),
       ("ɔɪ", "Y"), ("oʊ", "O"), ("ɚ", "əɹ"), ("r", "ɹ"), ("ɐ", "ə"), ("ɾ", "T"), ("x", "k"),
       ("ç", "k"), ("ɬ", "l"), ("ʲ", ""), ("n̩", "ᵊn"), ("l̩", "ᵊl"), ("ː", "")]


class KokoroVoice:
    def __init__(self, folder, voice="am_michael", speed=1.08, threads=6):
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        opts.log_severity_level = 3
        self.net = ort.InferenceSession(os.path.join(folder, "onnx", "model.onnx"), opts,
                                        providers=["CPUExecutionProvider"])
        with open(os.path.join(folder, "tokenizer.json"), encoding="utf-8") as f:
            self.vocab = json.load(f)["model"]["vocab"]
        self.style = np.fromfile(os.path.join(folder, "voices", voice + ".bin"),
                                 dtype=np.float32).reshape(-1, 1, 256)
        self.speed = np.array([speed], dtype=np.float32)
        self.espeak = EspeakPhonemizer()

    def phonemes(self, text):
        with ESPEAK_LOCK:
            sentences = self.espeak.phonemize("en-us", text)
        ph = " ".join("".join(s) for s in sentences)
        for a, b in _US:
            ph = ph.replace(a, b)
        return re.sub(r"\s+", " ", ph).strip()

    def synth(self, text):
        """Return mono float32 audio at 24 kHz."""
        ids = [self.vocab[c] for c in self.phonemes(text) if c in self.vocab]
        out = []
        for i in range(0, len(ids), MAX_TOKENS):
            part = ids[i:i + MAX_TOKENS]
            style = self.style[min(len(part), len(self.style) - 1)]
            audio = self.net.run(None, {"input_ids": np.array([[0, *part, 0]], dtype=np.int64),
                                        "style": style, "speed": self.speed})[0]
            out.append(np.asarray(audio, dtype=np.float32).reshape(-1))
        return np.concatenate(out) if out else np.zeros(0, dtype=np.float32)
