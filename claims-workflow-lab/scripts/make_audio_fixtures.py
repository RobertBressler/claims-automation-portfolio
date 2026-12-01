"""Generate the synthetic audio fixtures in fixtures/audio from utterances.yaml.

Speech is synthesised with Kokoro (ONNX), then encoded to small 16 kHz mono
Ogg/Opus files with ffmpeg. Usage: ./lab fixtures [--force]
"""
import subprocess
import sys
import tempfile
from pathlib import Path

import soundfile as sf
import yaml

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "fixtures" / "audio"


def main() -> None:
    from kokoro_onnx import Kokoro
    force = "--force" in sys.argv
    k = Kokoro(str(ROOT / "var/models/kokoro/kokoro-v1.0.onnx"), str(ROOT / "var/models/kokoro/voices-v1.0.bin"))
    for u in yaml.safe_load((OUT / "utterances.yaml").read_text())["utterances"]:
        dest = OUT / f"{u['id']}.ogg"
        if dest.exists() and not force:
            continue
        enc = ["-ar", "16000", "-ac", "1", "-c:a", "libopus", "-b:a", "24k", str(dest)]
        if not u["text"]:
            cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", "3", *enc]
        else:
            samples, rate = k.create(u["text"], voice=u["voice"], speed=1.0, lang="en-us")
            wav = Path(tempfile.mkstemp(suffix=".wav")[1])
            sf.write(wav, samples, rate)
            flt = "apad=pad_dur=0.4"
            if u.get("degrade"):
                flt = (f"anoisesrc=color=pink:amplitude={u['degrade']}:sample_rate={rate}[n];"
                       f"[0:a]volume=0.25,apad=pad_dur=0.4[s];[s][n]amix=inputs=2:duration=first:normalize=0")
                cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-filter_complex", flt, *enc]
            else:
                cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-af", flt, *enc]
        subprocess.run(cmd, check=True)
        if u["text"]:
            wav.unlink()
        print(f"{dest.name:28s} {dest.stat().st_size:6d} bytes  {u['text']!r}")


if __name__ == "__main__":
    main()
