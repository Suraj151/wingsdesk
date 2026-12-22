"""English voice dictation on the room host. Audio exists only in memory."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import urllib.request
import zipfile

NAME = "vosk-model-small-en-us-0.15"
SHA = "30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498"
ARCHIVE = Path(__file__).resolve().parents[2] / ".tools" / "voice" / (NAME + ".zip")
# 0.3.45 was never built for macOS; 0.3.44 is the newest one there, for Intel and Apple processors.
PACKAGE = "vosk==0.3.44" if sys.platform == "darwin" else "vosk==0.3.45"
MAX_BYTES = 16000 * 2 * 60
_lock = threading.Lock()
_model = None
_folder = None


def verified(path):
    try:
        with path.open("rb") as src:
            digest = hashlib.sha256()
            for chunk in iter(lambda: src.read(262144), b""):
                digest.update(chunk)
            return digest.hexdigest() == SHA
    except OSError:
        return False


def install():
    subprocess.run([sys.executable, "-m", "pip", "install", PACKAGE], check=True)
    if not verified(ARCHIVE):
        ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
        url = "https://alphacephei.com/vosk/models/" + ARCHIVE.name
        with tempfile.TemporaryDirectory(dir=ARCHIVE.parent) as tmp:
            part = Path(tmp) / "download"
            with urllib.request.urlopen(url, timeout=45) as src, part.open("wb") as out:
                while chunk := src.read(262144):
                    out.write(chunk)
                    if out.tell() > 41205931:
                        raise ValueError("Unexpected voice model size")
            if not verified(part):
                raise ValueError("Voice model checksum mismatch")
            os.replace(part, ARCHIVE)
    print("English voice model verified.")


def transcribe(audio):
    global _model, _folder
    if not _lock.acquire(blocking=False):
        return {"error": "Voice is busy. Try again shortly."}
    try:
        import vosk
        if _model is None:
            if not verified(ARCHIVE):
                raise ValueError("missing voice model")
            _folder = tempfile.TemporaryDirectory()
            with zipfile.ZipFile(ARCHIVE) as src:
                src.extractall(_folder.name)
            vosk.SetLogLevel(-1)
            _model = vosk.Model(str(Path(_folder.name) / NAME))
        rec = vosk.KaldiRecognizer(_model, 16000)
        words = []
        for start in range(0, len(audio), 8000):
            if rec.AcceptWaveform(audio[start:start + 8000]):
                words.append(json.loads(rec.Result())["text"])
        words.append(json.loads(rec.FinalResult())["text"])
        return {"text": " ".join(filter(None, words))}
    except Exception:
        return {"error": "Host voice unavailable. Rerun the desktop installer to repair voice support."}
    finally:
        _lock.release()


async def recognize(request):
    from fastapi.responses import JSONResponse
    if request.headers.get("content-type") != "application/octet-stream":
        return JSONResponse({"error": "Expected PCM audio."}, status_code=415)
    audio = bytearray()
    async for chunk in request.stream():
        if len(audio) + len(chunk) > MAX_BYTES:
            return JSONResponse({"error": "Recording exceeds 60 seconds."}, status_code=413)
        audio.extend(chunk)
    if not audio or len(audio) % 2:
        return JSONResponse({"error": "Invalid recording."}, status_code=400)
    return JSONResponse(await asyncio.to_thread(transcribe, bytes(audio)))


if __name__ == "__main__":
    try:
        install()
    except Exception as exc:
        print("Voice setup failed. Rerun the installer to retry:", exc, file=sys.stderr)
        sys.exit(1)
