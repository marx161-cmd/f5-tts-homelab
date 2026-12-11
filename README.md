# F5-TTS Voice Cloning Server — Homelab

Production TTS server for the homelab, serving the Pixel 10 Pro ("blazer") via the
comrade-relay + MQTT bridge. Voice cloning with a single reference sample.

## Architecture

```
Pixel (Android share) → com.termux.broadcast → HTTP POST :8766/share
  → comrade-relay → MQTT l/tts/speak → f5-tts server → F5TTS model on ROCm/dGPU
    → WAV written → MQTT l/tts/result → tts-daemon on Pixel → ffplay
```

## Files

| File | Purpose |
|---|---|
| `server.py` | FastAPI server + MQTT bridge. `/speak` endpoint, voice registration, MQTT subscriber on `l/tts/speak` |
| `run.sh` | Launcher — sets ROCm env vars, runs server.py in venv |
| `voices/` | Reference audio + text files for voice cloning (one `.wav` + `.txt` per voice) |

## Voice cloning

The server uses F5-TTS one-shot voice cloning. Each voice needs:
- A reference audio sample in `voices/<name>.wav` (1–15s of clear speech)
- A reference text in `voices/<name>.txt` (exact transcription of the sample)

### Register a voice via API

```bash
curl -X POST http://100.108.8.60:8767/voice/register \
  -F "audio=@sample.wav" -F "voice_id=myvoice"

curl -X POST "http://100.108.8.60:8767/voice/myvoice/set-text?ref_text=what%20they%20said"
```

## Service

```bash
systemctl --user status f5-tts.service
```

Runs at `http://100.108.8.60:8767` (Tailscale). MQTT broker at `127.0.0.1:1883`.

## Model

F5TTS_v1_Base (1250000 steps), running on ROCm 7.2 / HIP. Model files cached at
`/mnt/DDRXT4/hf-cache/`. Vocos mel decoder downloaded from Hugging Face.

## TTS Pipeline (Pixel side)

The Pixel runs `tts-daemon.sh` (from Termux boot) which uses `libcybersyn-mqtt.so sub`
to listen on `l/tts/result` and plays audio URLs via `ffplay`.

## Credits & licence

- [F5-TTS](https://github.com/SWivid/F5-TTS) (Yushen Chen et al.) does the actual synthesis. Its code is MIT; the
  pretrained F5-TTS weights are **CC-BY-NC-4.0** (non-commercial) — check their repo before using them.
- No voice samples are included: put your own `voices/<name>.wav` + `.txt` there.
- This server code: GPL-3.0-or-later (see `LICENSE`). Homelab proof of concept, not maintained.
