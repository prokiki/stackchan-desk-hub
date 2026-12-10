"""Offline VOICEVOX-compatible TTS shim backed by macOS native `say` + `afconvert`.

Exposes the two endpoints expected by `stackchan_mcp.tts.VoicevoxEngine`:
  POST /audio_query?text=...&speaker=...
  POST /synthesis?speaker=...

So calling `say(text="...", voice="voicevox")` works 100% offline with zero Docker or API keys.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path
from aiohttp import web

SPEAKER_VOICE_MAP = {
    0: "Tingting",   # zh_CN
    1: "Meijia",     # zh_TW
    2: "Samantha",   # en_US
    3: "Tingting",   # default -> zh_CN
    4: "Kyoko",      # ja_JP
}


async def handle_audio_query(request: web.Request) -> web.Response:
    text = request.query.get("text", "")
    speaker = int(request.query.get("speaker", "3"))
    return web.json_response({"text": text, "speaker": speaker})


async def handle_synthesis(request: web.Request) -> web.Response:
    speaker = int(request.query.get("speaker", "3"))
    try:
        body = await request.json()
    except Exception:
        body = {}
    text = body.get("text", "")
    if not text:
        return web.Response(status=400, text="missing text")

    voice = SPEAKER_VOICE_MAP.get(speaker, "Tingting")
    with tempfile.TemporaryDirectory() as tmp:
        aiff_path = Path(tmp) / "out.aiff"
        wav_path = Path(tmp) / "out.wav"

        proc = await asyncio.create_subprocess_exec(
            "/usr/bin/say", "-v", voice, "-o", str(aiff_path), text,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, err = await proc.communicate()
        if proc.returncode != 0:
            return web.Response(status=500, text=err.decode(errors="replace"))

        conv = await asyncio.create_subprocess_exec(
            "/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1",
            str(aiff_path), str(wav_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, err2 = await conv.communicate()
        if conv.returncode != 0:
            return web.Response(status=500, text=err2.decode(errors="replace"))

        wav_bytes = wav_path.read_bytes()
    return web.Response(body=wav_bytes, content_type="audio/wav")


def main() -> None:
    host = os.getenv("MACOS_TTS_HOST", "127.0.0.1")
    port = int(os.getenv("MACOS_TTS_PORT", "50021"))
    app = web.Application()
    app.router.add_post("/audio_query", handle_audio_query)
    app.router.add_post("/synthesis", handle_synthesis)
    app.router.add_get("/healthz", lambda _: web.json_response({"ok": True, "engine": "macos-say"}))
    web.run_app(app, host=host, port=port, print=lambda *_: None)


if __name__ == "__main__":
    main()
