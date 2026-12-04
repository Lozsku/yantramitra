"""Generate the spoken test set and plant-noise mixes.

Speech: Cloud Text-to-Speech (needs `gcloud auth` and texttospeech API enabled).
Noise: synthetic cement-plant floor noise (fan blade-pass tone, 50 Hz motor hum harmonics,
broadband rumble and random metal impacts), or a real recording if eval/audio/plant_noise.wav exists.
Mix levels are set by speech-to-noise ratio. 0 dB SNR means the noise is as loud as the
speech at the headset microphone, which is roughly a raised voice on an 85 dB floor.
"""
import array
import base64
import json
import math
import os
import random
import subprocess
import urllib.request
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "audio")
SR = 16000
os.makedirs(OUT, exist_ok=True)


def tts(text, lang):
    token = subprocess.check_output(["gcloud", "auth", "print-access-token"], text=True).strip()
    project = subprocess.check_output(["gcloud", "config", "get-value", "project"], text=True).strip()
    body = {"input": {"text": text}, "voice": {"languageCode": lang},
            "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": SR, "speakingRate": 1.05}}
    req = urllib.request.Request("https://texttospeech.googleapis.com/v1/text:synthesize", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}", "x-goog-user-project": project,
                                          "Content-Type": "application/json"})
    wav = base64.b64decode(json.load(urllib.request.urlopen(req))["audioContent"])
    pcm = array.array("h", wav[44:])  # strip RIFF header
    return [s / 32768 for s in pcm]


def plant_noise(n, seed=7):
    real = os.path.join(OUT, "plant_noise.wav")
    if os.path.exists(real):
        with wave.open(real) as w:
            assert w.getframerate() == SR and w.getnchannels() == 1, "plant_noise.wav must be 16 kHz mono"
            data = array.array("h", w.readframes(w.getnframes()))
        return [data[i % len(data)] / 32768 for i in range(n)]
    rnd = random.Random(seed)
    out, brown, impact = [], 0.0, 0.0
    for i in range(n):
        t = i / SR
        brown = 0.995 * brown + 0.06 * rnd.uniform(-1, 1)
        hum = sum(a * math.sin(2 * math.pi * f * t) for f, a in ((100, .30), (150, .15), (300, .10)))
        blade = 0.35 * math.sin(2 * math.pi * 118 * t) * (0.8 + 0.2 * math.sin(2 * math.pi * 0.7 * t))
        if rnd.random() < 0.00015:
            impact = 1.0
        impact *= 0.9975
        clank = impact * math.sin(2 * math.pi * 2300 * t) * 0.8
        hiss = 0.08 * rnd.uniform(-1, 1)
        out.append(brown * 1.6 + hum + blade + clank + hiss)
    return out


def rms(x):
    return math.sqrt(sum(v * v for v in x) / max(1, len(x)))


def mix(speech, snr_db, lead=0.6, tail=1.6):
    pad_l, pad_t = int(lead * SR), int(tail * SR)
    total = pad_l + len(speech) + pad_t
    s = [0.0] * pad_l + speech + [0.0] * pad_t
    if snr_db is None:
        return s, pad_l + len(speech)
    noise = plant_noise(total)
    k = rms(speech) / (rms(noise) * (10 ** (snr_db / 20)))
    y = [a + k * b for a, b in zip(s, noise)]
    peak = max(abs(v) for v in y) or 1
    if peak > 0.99:
        y = [v * 0.99 / peak for v in y]
    return y, pad_l + len(speech)


def save(path, x):
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(array.array("h", [int(max(-1, min(1, v)) * 32767) for v in x]).tobytes())


def main():
    spec = json.load(open(os.path.join(HERE, "testset.json")))
    manifest = []
    items = spec["clips"] + [dict(i, id=i["id"] + "_b") for i in spec["interruptions"]]
    for c in items:
        speech = tts(c["text"], c["lang"])
        for snr in spec["noise_snr_db"]:
            y, speech_end = mix(speech, snr)
            name = f"{c['id']}__{'clean' if snr is None else f'snr{snr}'}.wav"
            save(os.path.join(OUT, name), y)
            manifest.append({"clip": c["id"], "snr_db": snr, "file": name, "speech_end_s": speech_end / SR})
            print("wrote", name)
    json.dump(manifest, open(os.path.join(OUT, "manifest.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
