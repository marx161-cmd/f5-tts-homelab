#!/usr/bin/env python3
"""F5-TTS voice cloning server — FastAPI + MQTT bridge for Cybersyn."""

import hashlib
import json
import os
import time
import threading
from pathlib import Path

import paho.mqtt.client as mqtt
import soundfile as sf
import uvicorn
from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from f5_tts.api import F5TTS

# --- config -----------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
VOICES_DIR = BASE_DIR / "voices"
AUDIO_DIR = BASE_DIR / "audio_out"
MQTT_HOST = os.environ.get("MQTT_HOST", "127.0.0.1")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_TOPIC_REQUEST = "l/tts/speak"
MQTT_TOPIC_RESULT = "l/tts/result"
MQTT_TOPIC_REGISTER_RESULT = "l/tts/register/result"
# Reachable over Tailscale so the Pixel's mpv/MediaPlayer can stream it directly.
PUBLIC_BASE_URL = os.environ.get("F5TTS_PUBLIC_BASE_URL", "http://100.108.8.60:8767")

VOICES_DIR.mkdir(parents=True, exist_ok=True)
AUDIO_DIR.mkdir(parents=True, exist_ok=True)

# --- models -----------------------------------------------------------
class SpeakRequest(BaseModel):
    voice_id: str
    text: str

# --- TTS engine -------------------------------------------------------
print("Loading F5-TTS model...")
tts = F5TTS(device="cuda")
print("Model ready.")

# --- FastAPI app ------------------------------------------------------
app = FastAPI(title="F5-TTS Voice Cloning Server")
app.mount("/audio", StaticFiles(directory=str(AUDIO_DIR)), name="audio")


def _audio_url(out_path: Path) -> str:
    return f"{PUBLIC_BASE_URL}/audio/{out_path.name}"


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/voice/register")
async def voice_register(audio: UploadFile, voice_id: str | None = None):
    """Register a voice from an audio clip. Returns voice_id."""
    audio_bytes = await audio.read()
    voice_hash = hashlib.sha256(audio_bytes).hexdigest()[:12]
    vid = voice_id or voice_hash
    ext = Path(audio.filename or "sample.wav").suffix or ".wav"
    ref_path = VOICES_DIR / f"{vid}{ext}"

    with open(ref_path, "wb") as f:
        f.write(audio_bytes)

    return {
        "voice_id": vid,
        "path": str(ref_path),
        "message": "Voice registered. You must also provide ref_text via /voice/set-text for best quality."
    }


@app.post("/voice/{voice_id}/set-text")
async def voice_set_text(voice_id: str, ref_text: str):
    """Set the reference text for a registered voice (improves cloning quality)."""
    txt_path = VOICES_DIR / f"{voice_id}.txt"
    txt_path.write_text(ref_text)
    ref_file = _find_ref_audio(voice_id)
    if ref_file is None:
        raise HTTPException(404, f"Voice '{voice_id}' not found. Register it first.")
    return {"voice_id": voice_id, "ref_text": ref_text, "ref_file": str(ref_file)}


@app.post("/speak")
def speak(req: SpeakRequest):
    """Generate speech for a registered voice."""
    ref_file = _find_ref_audio(req.voice_id)
    if ref_file is None:
        raise HTTPException(404, f"Voice '{req.voice_id}' not registered.")

    ref_text = _load_ref_text(req.voice_id)

    start = time.time()
    wav, sr, _ = tts.infer(
        ref_file=str(ref_file),
        ref_text=ref_text or "",
        gen_text=req.text,
        nfe_step=16,  # faster, still good quality
    )

    out_path = AUDIO_DIR / f"{req.voice_id}_{int(time.time())}.wav"
    sf.write(str(out_path), wav, sr)
    elapsed = time.time() - start
    duration = len(wav) / sr

    return {
        "voice_id": req.voice_id,
        "path": str(out_path),
        "url": _audio_url(out_path),
        "duration_s": round(duration, 2),
        "gen_time_s": round(elapsed, 2),
        "rtf": round(elapsed / duration, 1),
    }


# --- helpers ----------------------------------------------------------
def _find_ref_audio(voice_id: str) -> Path | None:
    for ext in (".wav", ".mp3", ".flac", ".ogg", ".m4a"):
        p = VOICES_DIR / f"{voice_id}{ext}"
        if p.exists():
            return p
    return None


def _load_ref_text(voice_id: str) -> str:
    txt = VOICES_DIR / f"{voice_id}.txt"
    if txt.exists():
        return txt.read_text().strip()
    return ""


# --- MQTT bridge ------------------------------------------------------
def on_connect(client, userdata, flags, reason_code, properties=None):
    client.subscribe(MQTT_TOPIC_REQUEST)
    print(f"MQTT connected, subscribed to {MQTT_TOPIC_REQUEST}")


def on_message(client, userdata, msg):
    try:
        payload = json.loads(msg.payload)
        voice_id = payload.get("voice")
        text = payload.get("text", "").strip()
        if not voice_id or not text:
            print(f"Invalid request: {payload}")
            return

        ref_file = _find_ref_audio(voice_id)
        if ref_file is None:
            client.publish(
                MQTT_TOPIC_RESULT,
                json.dumps({"voice": voice_id, "error": f"Voice '{voice_id}' not registered"}),
            )
            return

        ref_text = _load_ref_text(voice_id)
        start = time.time()
        wav, sr, _ = tts.infer(
            ref_file=str(ref_file),
            ref_text=ref_text,
            gen_text=text,
            nfe_step=16,
        )
        out_path = AUDIO_DIR / f"{voice_id}_{int(time.time())}.wav"
        sf.write(str(out_path), wav, sr)
        elapsed = time.time() - start
        duration = len(wav) / sr

        result = {
            "voice": voice_id,
            "path": str(out_path),
            "url": _audio_url(out_path),
            "duration_s": round(duration, 2),
            "gen_time_s": round(elapsed, 2),
            "rtf": round(elapsed / duration, 1),
        }
        result["type"] = "tts"
        client.publish(MQTT_TOPIC_RESULT, json.dumps(result))
        client.publish("cybersyn/comrade/event", json.dumps(result))
        print(f"Generated {voice_id}: {len(wav)/sr:.1f}s in {elapsed:.1f}s (RTF {elapsed/duration:.1f}x)")

    except Exception as e:
        print(f"Error processing MQTT message: {e}")
        client.publish(MQTT_TOPIC_RESULT, json.dumps({"error": str(e)}))


def start_mqtt():
    mqtt_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    mqtt_client.on_connect = on_connect
    mqtt_client.on_message = on_message
    mqtt_client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
    mqtt_client.loop_start()
    return mqtt_client


# --- main -------------------------------------------------------------
if __name__ == "__main__":
    mqtt_client = start_mqtt()
    try:
        uvicorn.run(app, host="100.108.8.60", port=8767, log_level="info")
    finally:
        mqtt_client.loop_stop()
