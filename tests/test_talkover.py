"""Can you interrupt while the bot is talking, from headphones to loud speakers? Offline. Run: python tests\\test_talkover.py"""
import os, sys, threading, time
import numpy as np
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, HERE)
import hearing, skills as sk
from kokoro_voice import KokoroVoice
K = os.path.join(HERE, "models", "kokoro")
to16 = lambda x: np.interp(np.linspace(0, len(x) - 1, int(len(x) / 1.5)), np.arange(len(x)), x).astype(np.float32)
bot = to16(KokoroVoice(K, "am_michael").synth("High in the cold mountains lived a small copper dragon who had a problem no dragon would admit. "
           "She could not make fire, only warm and gentle steam, and her brothers laughed and flew away to guard their gold."))
gaps = [bot[i:i + 16000] for i in range(0, 16000 * 5, 16000)]                # a reply with fading pauses between sentences
gappy = np.concatenate([np.concatenate([g, g[:9600] * np.linspace(0.06, 0.02, 9600, dtype=np.float32)]) for g in gaps])
person = KokoroVoice(K, "bm_george", 1.0)
stt = hearing.Transcriber("base.en", os.path.join(HERE, "models", "whisper-small.en")); F = hearing.FRAME; rng = np.random.default_rng(3)
clips = {t: (lambda x: x / np.abs(x).max() * 0.25)(to16(person.synth(t))) for t in ("Stop.", "Hey Forge, stop.", "Wait.", "Nice shot.", "He is on the roof.", "Yeah.")}
jobs, out = [], []
def run(echo, phrase, bot=bot):
    level = {"v": 0.0}; ears = hearing.Ears(stt, playing=lambda: level["v"]); ears.start()
    mic = bot * echo + rng.normal(0, 0.003, len(bot)).astype(np.float32); mic = np.roll(mic, 1600)   # 0.1 s late
    if phrase: at = 16000 * 5; mic[at:at + len(clips[phrase])] += clips[phrase]
    t = time.monotonic()
    for i in range(0, len(bot) - F, F):
        level["v"] = float(np.sqrt(np.mean(bot[i:i + F] ** 2))); ears.feed(mic[i:i + F]); t += F / 16000; time.sleep(max(0, t - time.monotonic()))
    level["v"] = 0.0
    end = time.monotonic() + 20                              # many run at once: wait for the transcripts
    for i in range(620):
        if i > 50 and not ears.talking: break
        ears.feed(rng.normal(0, 0.003, F).astype(np.float32)); time.sleep(F / 16000)
    ears.alive = False
    got = [stt.refine(u) if len(sk.words(u.text)) <= 3 and not sk.is_stopish(u.text) else u.text for u in list(ears.heard.queue)]
    hit = any(sk.is_stopish(g) or (sk.after_wake(g) is not None and sk.is_stopish(sk.after_wake(g))) for g in got)
    out.append((echo, phrase + ' (gaps)' if phrase and bot is gappy else phrase, hit == (phrase in ("Stop.", "Wait.", "Hey Forge, stop.")), got))
for e in (0.0, 0.15, 0.4):
    for p in ("Stop.", "Hey Forge, stop.", "Wait.", "Nice shot.", "He is on the roof.", "Yeah.", None): jobs.append(threading.Thread(target=run, args=(e, p)))
for e in (0.0, 0.15): jobs += [threading.Thread(target=run, args=(e, p, gappy)) for p in ('Stop.', 'Hey Forge, stop.', 'Nice shot.')]
for j in jobs: j.start()
for j in jobs: j.join()
for e, p, ok, got in sorted(out, key=lambda r: (r[0], str(r[1]))): print("PASS" if ok else "FAIL", f"echo {e:.2f} | {p} | heard {got}")
print(f"talkover: {sum(o[2] for o in out)}/{len(out)} passed"); sys.exit(not all(o[2] for o in out))
