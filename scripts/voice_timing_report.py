"""Summarize KAI voice pipeline timing logs from data/logs/voice_timing.jsonl."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kai.paths import VOICE_TIMING_LOG_FILE

_STAGES = (
    ("stt_s", "STT (end-of-speech -> transcript)"),
    ("llm_first_token_s", "LLM (transcript -> first token)"),
    ("tts_first_audio_s", "TTS (first token -> first audio)"),
    ("playback_start_s", "Playback (first audio -> playback)"),
)


def load_timing_entries(log_path: Path) -> List[Dict[str, Any]]:
    if not log_path.exists():
        return []
    entries: List[Dict[str, Any]] = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
            if isinstance(item, dict):
                entries.append(item)
        except json.JSONDecodeError:
            continue
    return entries


def summarize_timings(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    count = len(entries)
    if count == 0:
        return {"count": 0, "averages": {}, "slowest_stage": None}

    averages: Dict[str, float] = {}
    for key in ("stt_s", "llm_first_token_s", "tts_first_audio_s", "playback_start_s", "total_s", "audio_s"):
        vals = [float(e[key]) for e in entries if isinstance(e.get(key), (int, float))]
        averages[key] = sum(vals) / len(vals) if vals else 0.0

    slowest_key = max((k for k, _ in _STAGES), key=lambda k: averages.get(k, 0.0))
    slowest_label = dict(_STAGES)[slowest_key]
    return {
        "count": count,
        "averages": averages,
        "slowest_stage": {"key": slowest_key, "label": slowest_label, "avg_s": averages[slowest_key]},
    }


def format_report(summary: Dict[str, Any], log_path: Path) -> str:
    if summary["count"] == 0:
        return f"No voice timing entries found at {log_path}."

    avg = summary["averages"]
    slowest = summary["slowest_stage"]
    lines = [
        f"Voice Timing Report ({summary['count']} turn(s)) - {log_path}",
        f"  Avg audio length : {avg['audio_s']:.2f}s",
        f"  Avg STT          : {avg['stt_s']:.3f}s",
        f"  Avg LLM 1st tok  : {avg['llm_first_token_s']:.3f}s",
        f"  Avg TTS 1st aud  : {avg['tts_first_audio_s']:.3f}s",
        f"  Avg Playback     : {avg['playback_start_s']:.3f}s",
        f"  Avg Total        : {avg['total_s']:.3f}s",
        f"  Slowest stage    : {slowest['label']} ({slowest['avg_s']:.3f}s)",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Report average KAI voice turn latencies.")
    parser.add_argument("--path", type=Path, default=VOICE_TIMING_LOG_FILE, help="Path to voice_timing.jsonl")
    args = parser.parse_args()
    entries = load_timing_entries(args.path)
    summary = summarize_timings(entries)
    print(format_report(summary, args.path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
