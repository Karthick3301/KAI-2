"""Manual smoke test: synthesize and speak a sample sentence via the configured TTS engine."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kai.core.config import get_config
from voice.tts import SoundDevicePlayer, create_tts_engine


def main() -> None:
    cfg = get_config().app_config
    engine = create_tts_engine(cfg.tts_engine, voice=cfg.tts_voice)
    player = SoundDevicePlayer(device=cfg.speaker_device)
    sample = "Hello! **KAI** voice output is ready. Check https://example.com for details 🚀"

    print(f"TTS engine: {cfg.tts_engine}")
    try:
        engine.speak(sample)
        return
    except NotImplementedError:
        pass

    audio, sr = engine.synthesize(sample)
    if len(audio) == 0:
        print("No audio synthesized (see message above if engine is not installed).")
        return
    print(f"Playing {len(audio)} samples at {sr} Hz...")
    player.play(audio, sr)
    print("Done.")


if __name__ == "__main__":
    main()
