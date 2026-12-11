"""캐릭터 목소리 비교 샘플 — 카드별 기본 목소리 × 감정 5종을 WAV로 뽑아 귀로 비교한다.

값은 백엔드 V10 마이그레이션(카드 음색)과 `ComplainantMood`(감정 변화)와 같게 맞춰 두었다.
바꿔 보고 싶으면 이 표를 고쳐 들어 본 뒤 백엔드 쪽에 옮긴다.

    .venv\\Scripts\\python.exe scripts\\voice_samples.py out\\voices

주의: Claude 앱 셸 안에서는 nltk 경로 검사에 막힌다(README "테스트"). 일반 터미널에서 돌린다.
"""

from __future__ import annotations

import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from app.config import load_settings  # noqa: E402
from app.tts import Synthesizer  # noqa: E402

# 카드 기본 목소리: (음높이 반음, 음색 비율, 말 빠르기, 억양 폭)
CHARACTERS = {
    "card1_40대남성": (-5.5, 0.84, 1.0, 0.55),
    "card2_30대여성": (1.0, 1.07, 1.08, 0.65),
}
# 감정: (빠르기 배수, 음높이 더하기, 음량 dB, 억양 더하기)
MOODS = {
    "annoyed": (1.06, 0.5, 1.0, 0.10),
    "angry": (1.15, 2.0, 4.0, 0.30),
    "confused": (0.95, 1.5, 0.0, 0.15),
    "softening": (0.96, -0.5, -1.0, -0.10),
    "calm": (0.90, -1.0, -3.0, -0.20),
}
TEXT = "아니 영수증이 왜 필요해요? 내가 여기 단골인데 그냥 해 주면 되잖아요."


def main() -> None:
    out = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "voice-samples")
    out.mkdir(parents=True, exist_ok=True)
    synth = Synthesizer(load_settings())
    synth.load()
    plain = synth.synthesize(TEXT)
    (out / "00_원래목소리.wav").write_bytes(plain.wav)
    for name, (pitch, formant, speed, inton) in CHARACTERS.items():
        for mood, (s_mul, p_add, gain, i_add) in MOODS.items():
            started = time.perf_counter()
            result = synth.synthesize(
                TEXT,
                speed * s_mul,
                pitch + p_add,
                gain,
                formant,
                min(max(inton + i_add, 0.0), 1.0),
            )
            path = out / f"{name}_{mood}.wav"
            path.write_bytes(result.wav)
            print(f"{path.name}: 음성 {result.audio_seconds:.1f}초 · 처리 {time.perf_counter() - started:.1f}초")


if __name__ == "__main__":
    main()
