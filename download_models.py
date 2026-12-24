"""Fetch the speech models (a few hundred MB) once."""
import os
import shutil

from huggingface_hub import hf_hub_download, snapshot_download

HERE = os.path.dirname(os.path.abspath(__file__))
kokoro = os.path.join(HERE, "models", "kokoro")
for name in ("onnx/model.onnx", "tokenizer.json", "voices/am_michael.bin", "voices/bm_george.bin"):
    hf_hub_download("onnx-community/Kokoro-82M-v1.0-ONNX", name, local_dir=kokoro)
snapshot_download("Systran/faster-whisper-small.en", local_dir=os.path.join(HERE, "models", "whisper-small.en"))
os.makedirs(os.path.join(HERE, "voices"), exist_ok=True)
for name in ("en_US-ryan-medium.onnx", "en_US-ryan-medium.onnx.json"):
    path = hf_hub_download("rhasspy/piper-voices", "en/en_US/ryan/medium/" + name)
    shutil.copy(path, os.path.join(HERE, "voices", name))
print("Models ready.")
