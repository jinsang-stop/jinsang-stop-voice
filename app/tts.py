"""MeloTTS 한국어 합성기.

합성한 오디오는 **디스크를 거치지 않는다**. MeloTTS의 `tts_to_file(..., output_path=None)`이
파형을 numpy 배열로 돌려주는 것을 확인했으므로, 그 배열을 메모리에서 WAV로 포장해 그대로
응답 본문에 싣는다. ADR-0006이 "민원인 TTS 음성도 재생 후 보관하지 않는다"고 정했으므로,
파일을 만들었다가 지우는 것이 아니라 애초에 만들지 않는 쪽을 택했다 — `음성 서비스`의
전사 경로(`app/stt.py`)와 같은 판단이다.

ADR-0009에 따라 **CPU로 돌린다.** 시연 장비의 VRAM 8GB는 STT와 `추론 서비스`가 나눠 쓰므로
TTS에 GPU를 내주지 않는다.
"""

from __future__ import annotations

import io
import logging
import re
import threading
import time
import wave
from dataclasses import dataclass

import numpy as np

from app.config import Settings

logger = logging.getLogger(__name__)

# MeloTTS의 한국어 모델과 화자 식별자. 확인한 바로 화자는 'KR' 하나뿐이다.
TARGET_LANGUAGE = "KR"
TARGET_SPEAKER = "KR"


class SynthesisFailedError(Exception):
    """텍스트는 받았는데 합성이 실패했을 때 — 이쪽 문제다.

    보낸 텍스트가 잘못된 경우와 이쪽 장애를 **나누지 않는다.** MeloTTS가 어떤 입력에서
    실패하는지 신뢰할 만하게 가려낼 방법이 없어서, 가려낼 수 있는 척하는 대신 전부
    이쪽 문제로 보고한다. 길이나 빈 문자열처럼 확실히 판별되는 것만 라우터가 먼저 거른다.
    """


@dataclass
class SynthesisResult:
    """합성 결과 — 라우터가 응답으로 옮겨 담는다."""

    wav: bytes
    audio_seconds: float
    processing_seconds: float
    sample_rate: int


#: 감정 표현용 조절 범위 — 이 밖이면 사람 목소리로 들리지 않는다
MAX_PITCH_SEMITONES = 12.0
MAX_GAIN_DB = 12.0
#: 음색(포먼트) 비율 범위 — 0.75면 굵고 큰 체구, 1.25면 가늘고 작은 체구처럼 들린다
MIN_FORMANT_SHIFT = 0.75
MAX_FORMANT_SHIFT = 1.25
#: 음량을 키운 뒤 넘지 않게 맞추는 최대 진폭
PEAK_LIMIT = 0.97

#: WORLD 분석 프레임 간격(ms). 5ms가 WORLD 기본값이며 높낮이 곡선을 매끄럽게 따라간다.
_FRAME_PERIOD_MS = 5.0
#: 이보다 짧은 파형은 분석하지 않고 그대로 둔다(프레임이 몇 개 안 나와 오히려 망가진다)
_MIN_WORLD_SECONDS = 0.05
#: 사람 말소리의 기본 주파수 탐색 범위(Hz) — 낮은 남성 목소리부터 높은 여성 목소리까지
_F0_FLOOR = 60.0
_F0_CEIL = 700.0

#: 문장 끝 처리 — 끝에서 이만큼(초)의 유성음 구간에 높낮이 변화를 준다
_ENDING_SECONDS = 0.22
#: 의문문 끝 올림(반음)
_QUESTION_RISE = 2.5
#: 평서문 끝 내림의 최대치(반음). 차분할수록(억양 폭이 작을수록) 더 내린다.
_STATEMENT_FALL = 2.0

#: 문장 끝 종류
ENDING_STATEMENT = "statement"
ENDING_QUESTION = "question"
ENDING_EXCLAIM = "exclaim"
ENDING_TRAIL = "trail"


def f0_range_scale(intonation: float) -> float:
    """억양 폭(0~1) → 높낮이 곡선을 평균 둘레로 넓히거나 좁히는 배율.

    0.5면 1.0(원래 곡선 그대로), 1.0이면 1.3배로 출렁이고, 0이면 0.7배로 평탄해진다.
    MeloTTS 잡음값(`prosody_params`)은 곡선을 '흔드는' 것이고, 이 배율은 이미 나온 곡선의 폭을 '키우는' 것이다.
    """
    i = min(max(float(intonation), 0.0), 1.0)
    return 0.7 + 0.6 * i


def ending_of(sentence: str) -> str:
    """문장 끝 부호로 끝맺음 종류를 정한다."""
    끝 = sentence.rstrip()
    if 끝.endswith(("...", "…")):
        return ENDING_TRAIL
    if 끝.endswith("?"):
        return ENDING_QUESTION
    if 끝.endswith("!"):
        return ENDING_EXCLAIM
    return ENDING_STATEMENT


def _ending_semitones(ending: str | None, intonation: float) -> float:
    """문장 끝에서 도달할 높낮이 변화(반음)."""
    if ending == ENDING_QUESTION:
        return _QUESTION_RISE
    if ending == ENDING_STATEMENT:
        # 차분할수록 끝을 내려 말을 맺는다. 격앙될수록 끝이 덜 떨어진다.
        i = min(max(float(intonation), 0.0), 1.0)
        return -_STATEMENT_FALL * (1.0 - i)
    # 느낌표·말줄임은 MeloTTS가 만든 끝을 그대로 둔다
    return 0.0


def _shape_f0(
    f0: np.ndarray,
    pitch_semitones: float,
    range_scale: float,
    ending_semitones: float,
) -> np.ndarray:
    """유성음 프레임의 기본 주파수 곡선을 고친다. 무성음(0)은 건드리지 않는다.

    1. 로그 주파수 평균 둘레로 폭을 넓히거나 좁힌다 — 억양의 출렁임
    2. 전체를 반음만큼 옮긴다 — 캐릭터·감정의 기본 높이
    3. 마지막 유성음 구간 끝을 서서히 올리거나 내린다 — 문장 끝맺음
    """
    결과 = f0.copy()
    유성 = f0 > 0
    if not np.any(유성):
        return 결과
    로그 = np.log2(f0[유성])
    평균 = float(np.mean(로그))
    로그 = 평균 + (로그 - 평균) * range_scale + pitch_semitones / 12.0
    결과[유성] = 2.0**로그

    if ending_semitones:
        끝프레임수 = max(1, int(_ENDING_SECONDS * 1000 / _FRAME_PERIOD_MS))
        유성위치 = np.flatnonzero(유성)
        대상 = 유성위치[-끝프레임수:]
        # 0에서 시작해 마지막 프레임에서 목표치에 닿는 완만한 곡선(제곱) — 갑자기 꺾이지 않게
        진행 = np.linspace(0.0, 1.0, len(대상)) ** 2
        결과[대상] = 결과[대상] * 2.0 ** (ending_semitones * 진행 / 12.0)
    return 결과


def _warp_envelope(포락선: np.ndarray, ratio: float) -> np.ndarray:
    """새 포락선(f) = 포락선(f / ratio) — 주파수 축으로 늘이거나 줄인다. 빈 사이는 선형 보간한다.

    포락선은 (프레임, 주파수 빈) 모양이다. ratio < 1이면 포먼트가 내려가 굵고 큰 체구로,
    ratio > 1이면 올라가 가늘고 작은 체구로 들린다.
    """
    빈수 = 포락선.shape[1]
    원래위치 = np.arange(빈수, dtype=np.float64) / ratio
    아래 = np.clip(np.floor(원래위치).astype(int), 0, 빈수 - 1)
    위 = np.clip(아래 + 1, 0, 빈수 - 1)
    비율 = 원래위치 - np.floor(원래위치)
    새포락선 = 포락선[:, 아래] * (1 - 비율) + 포락선[:, 위] * 비율
    # 원래 범위를 벗어난 고역은 끝값으로 채우지 않고 크게 줄인다(쇳소리 방지)
    새포락선[:, 원래위치 > 빈수 - 1] *= 0.01
    return np.ascontiguousarray(새포락선)


def reshape_voice(
    파형: np.ndarray,
    sample_rate: int,
    pitch_semitones: float = 0.0,
    formant_shift: float | None = None,
    intonation: float | None = None,
    ending: str | None = None,
) -> np.ndarray:
    """WORLD 보코더로 음높이·높낮이 곡선·음색을 바꾼다. 길이는 그대로다.

    파형을 기본 주파수(F0) · 스펙트럼 포락선(성도 모양) · 비주기성(숨소리)으로 나눈 뒤 각각 고쳐 다시 합친다.
    예전 위상 보코더는 음높이를 옮기면 포락선까지 끌려가 크게 내릴수록 금속성 '늘어진 테이프' 소리가 났다.
    WORLD는 셋을 따로 다루므로 남성 목소리처럼 크게 내려도 성대 진동만 바뀌고 성도는 원하는 만큼만 움직인다.

    - `formant_shift`: 원래 목소리 기준 음색 비율. 주지 않으면 이전 동작처럼 음높이를 따라간다.
    - `intonation`: 억양 폭(0~1). 주면 높낮이 곡선의 출렁임 폭에 반영한다. 0.5는 그대로다.
    - `ending`: 문장 끝맺음(`ending_of`). 주면 마지막 유성음 구간 끝을 올리거나 내린다.

    아무것도 바꾸지 않으면 분석 없이 원래 파형을 그대로 돌려준다.
    """
    배열 = np.asarray(파형, dtype=np.float32)
    범위배율 = f0_range_scale(intonation) if intonation is not None else 1.0
    끝변화 = _ending_semitones(ending, intonation if intonation is not None else 0.5)
    음색비율 = (
        float(formant_shift) if formant_shift is not None else float(2.0 ** (pitch_semitones / 12.0))
    )
    할일없음 = (
        not pitch_semitones
        and abs(범위배율 - 1.0) < 1e-6
        and not 끝변화
        and abs(음색비율 - 1.0) < 1e-6
    )
    if 할일없음 or 배열.size < int(sample_rate * _MIN_WORLD_SECONDS):
        return 배열

    import pyworld

    x = 배열.astype(np.float64)
    # dio로 거칠게 잡고 stonemask로 다듬는다. harvest보다 몇 배 빨라 턴 지연을 덜 늘린다.
    f0, 시각 = pyworld.dio(
        x, sample_rate, f0_floor=_F0_FLOOR, f0_ceil=_F0_CEIL, frame_period=_FRAME_PERIOD_MS
    )
    f0 = pyworld.stonemask(x, f0, 시각, sample_rate)
    # 포락선과 비주기성의 FFT 크기가 같아야 다시 합칠 수 있다. 낮은 남성 목소리(60Hz)까지 담는 크기로 맞춘다.
    fft_size = pyworld.get_cheaptrick_fft_size(sample_rate, _F0_FLOOR)
    포락선 = pyworld.cheaptrick(x, f0, 시각, sample_rate, fft_size=fft_size)
    비주기성 = pyworld.d4c(x, f0, 시각, sample_rate, fft_size=fft_size)

    새f0 = _shape_f0(f0, float(pitch_semitones), 범위배율, 끝변화)
    if abs(음색비율 - 1.0) >= 1e-6:
        포락선 = _warp_envelope(포락선, 음색비율)

    결과 = pyworld.synthesize(새f0, 포락선, 비주기성, sample_rate, frame_period=_FRAME_PERIOD_MS)
    # WORLD 출력은 프레임 단위라 길이가 몇 샘플 어긋난다. 원래 길이에 맞춰 자르거나 채운다.
    if len(결과) >= len(배열):
        결과 = 결과[: len(배열)]
    else:
        결과 = np.pad(결과, (0, len(배열) - len(결과)))
    return 결과.astype(np.float32)


def shift_formants(파형: np.ndarray, ratio: float, sample_rate: int = 44100) -> np.ndarray:
    """음높이는 그대로 두고 포먼트(음색)만 ratio배로 옮긴다.

    같은 화자 하나로 체구·나이가 다른 사람처럼 들리게 하는 데 쓴다.
    """
    if abs(ratio - 1.0) < 1e-3:
        return np.asarray(파형, dtype=np.float32)
    return reshape_voice(파형, sample_rate, 0.0, formant_shift=ratio)


def apply_gain(파형: np.ndarray, gain_db: float) -> np.ndarray:
    """음량을 조절하고, 키워도 잘리지 않도록 최대 진폭을 맞춘다."""
    배열 = np.asarray(파형, dtype=np.float32)
    if gain_db:
        배열 = 배열 * float(10 ** (gain_db / 20))
    peak = float(np.max(np.abs(배열))) if 배열.size else 0.0
    if peak > PEAK_LIMIT:
        배열 = 배열 * (PEAK_LIMIT / peak)
    return 배열.astype(np.float32)


def apply_style(
    파형: np.ndarray,
    sample_rate: int,
    pitch_semitones: float,
    gain_db: float,
    formant_shift: float | None = None,
    intonation: float | None = None,
    ending: str | None = None,
) -> np.ndarray:
    """합성한 파형에 음높이·높낮이 곡선·음색·음량을 입힌다 — 캐릭터 목소리와 감정 표현.

    MeloTTS 한국어 모델은 화자가 하나뿐이고 감정 조절값이 없으므로 합성 뒤에 바꾼다.
    음높이·곡선·음색은 `reshape_voice`(WORLD), 음량은 `apply_gain`이 맡는다.
    """
    배열 = reshape_voice(파형, sample_rate, pitch_semitones, formant_shift, intonation, ending)
    return apply_gain(배열, gain_db)


#: 문장을 나누는 끝 부호 — 말줄임(… 또는 ...)·물음표·느낌표·마침표
_SENTENCE_RE = re.compile(r"[^.?!…]+(?:\.{3}|…|[.?!])*")

#: 문장 뒤 쉼(초, 말 빠르기 1.0 기준). MeloTTS는 문장 사이에 0.05초만 두어 숨 돌릴 틈 없이 몰아붙인다.
_PAUSE_SECONDS = {
    ENDING_STATEMENT: 0.30,
    ENDING_EXCLAIM: 0.28,
    ENDING_QUESTION: 0.35,
    ENDING_TRAIL: 0.45,
}


def split_for_speech(text: str) -> list[str]:
    """대사를 문장 단위로 나눈다. 쉼표는 나누지 않는다(MeloTTS가 쉼표 쉼을 스스로 만든다).

    글자 없이 부호만 남은 조각은 앞 문장에 붙인다.
    """
    문장들: list[str] = []
    for 조각 in _SENTENCE_RE.findall(text):
        조각 = 조각.strip()
        if not 조각:
            continue
        if 문장들 and not re.search(r"\w", 조각):
            문장들[-1] += 조각
            continue
        문장들.append(조각)
    return 문장들 or [text.strip()]


def pause_seconds(ending: str, speed: float) -> float:
    """문장 끝맺음과 말 빠르기에 따른 문장 뒤 쉼(초). 빠르게 몰아붙일수록 짧다."""
    return _PAUSE_SECONDS.get(ending, 0.30) / max(speed, 0.1)


#: 억양 폭 기본값 — MeloTTS 기본 잡음값(sdp 0.2·noise 0.6·noise_w 0.8)과 같아지는 값
DEFAULT_INTONATION = 0.5


def prosody_params(intonation: float) -> dict[str, float]:
    """억양 폭(0~1)을 MeloTTS 잡음값으로 바꾼다.

    잡음값이 클수록 음높이 곡선과 박자가 크게 흔들려 들뜨고 격앙된 말투가 되고, 작을수록 평탄하고
    차분해진다. 0.5는 MeloTTS 기본값 그대로다.
    """
    i = min(max(float(intonation), 0.0), 1.0)
    return {
        "sdp_ratio": round(min(max(0.8 * i - 0.2, 0.0), 1.0), 3),
        "noise_scale": round(0.3 + 0.6 * i, 3),
        "noise_scale_w": round(0.4 + 0.8 * i, 3),
    }


def _to_wav(파형: np.ndarray, sample_rate: int) -> bytes:
    """float 파형을 16비트 PCM WAV 바이트로 포장한다. 디스크를 거치지 않는다."""
    # MeloTTS는 -1.0~1.0 범위의 float32를 준다. 범위를 벗어난 값은 잘라내야
    # 16비트로 옮길 때 소리가 깨지지 않는다.
    잘린것 = np.clip(np.asarray(파형, dtype=np.float32), -1.0, 1.0)
    pcm = (잘린것 * 32767.0).astype("<i2")

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm.tobytes())
    return buffer.getvalue()


class Synthesizer:
    """MeloTTS 모델을 한 번 올려두고 재사용한다.

    모델 로딩과 첫 합성이 느리므로(첫 호출은 워밍업이 붙어 실측 2.8배 실시간, 이후 1.2배)
    기동 시 한 번 올리고 예열까지 해 둔다. 그래야 첫 `발화 턴`만 유독 느린 일이 없다.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._model = None
        self._speaker_id: int | None = None
        self._sample_rate: int | None = None
        # 한 번에 한 건만 합성한다. 동시 `훈련 세션`이 하나뿐이므로(ADR-0009) 줄을 세워도
        # 사용자가 기다리지 않고, 모델 인스턴스를 동시에 건드리는 위험만 사라진다.
        self._lock = threading.Lock()

    @property
    def is_ready(self) -> bool:
        """모델이 올라와 요청을 받을 수 있는 상태인지."""
        return self._model is not None

    @property
    def sample_rate(self) -> int | None:
        """올라온 모델의 샘플레이트. 확인한 값은 44100이다."""
        return self._sample_rate

    def load(self) -> None:
        """모델을 올리고 한 번 예열한다. 가중치가 없으면 이때 내려받는다."""
        # g2pkk가 윈도에서 eunjeon을 찾지 않도록 먼저 갈아끼운다. 첫 합성보다 앞서야 한다.
        from app import korean_g2p

        korean_g2p.apply()

        from melo.api import TTS

        logger.info("MeloTTS 모델 로딩 — language=%s device=cpu", TARGET_LANGUAGE)
        started = time.perf_counter()
        # ADR-0009: TTS는 CPU에 둔다. GPU는 STT와 `추론 서비스` 몫이다.
        model = TTS(language=TARGET_LANGUAGE, device="cpu")
        self._speaker_id = model.hps.data.spk2id[TARGET_SPEAKER]
        self._sample_rate = int(model.hps.data.sampling_rate)
        self._model = model
        logger.info("모델 로딩 완료 — %.1f초", time.perf_counter() - started)

        if self._settings.tts_warmup:
            # 첫 호출에만 붙는 초기화 비용을 기동 때 치러 둔다.
            started = time.perf_counter()
            try:
                self.synthesize("예열합니다.")
                logger.info("합성 예열 완료 — %.1f초", time.perf_counter() - started)
            except SynthesisFailedError as exc:
                # 예열 실패로 기동을 막지는 않는다. 헬스 체크가 판단할 몫이다.
                logger.warning("합성 예열 실패 — 계속 진행한다: %s", exc)

    def synthesize(
        self,
        text: str,
        speed: float = 1.0,
        pitch_semitones: float = 0.0,
        gain_db: float = 0.0,
        formant_shift: float | None = None,
        intonation: float = DEFAULT_INTONATION,
    ) -> SynthesisResult:
        """한국어 텍스트를 WAV 바이트로 합성한다.

        대사를 문장 단위로 나눠 하나씩 합성한다. 그래야 문장마다 끝맺음(의문문은 끝을 올리고
        평서문은 내림)을 따로 주고, 문장 사이에 사람이 숨 돌리는 만큼의 쉼을 넣을 수 있다.
        억양 폭은 합성 중에(MeloTTS 잡음값)와 합성 뒤에(높낮이 곡선 폭) 둘 다 쓰고,
        음높이·음색은 문장마다, 음량은 이어 붙인 뒤 한 번에 입힌다(문장끼리 음량이 들쭉날쭉하지 않게).
        """
        if self._model is None:
            raise RuntimeError("모델이 아직 로딩되지 않았다")

        started = time.perf_counter()
        sample_rate = self._sample_rate or 44100
        조각들: list[np.ndarray] = []
        with self._lock:
            for 문장 in split_for_speech(text):
                try:
                    파형 = self._model.tts_to_file(
                        문장,
                        self._speaker_id,
                        # 출력 경로를 주지 않으면 파일을 쓰지 않고 배열을 돌려준다(ADR-0006).
                        output_path=None,
                        speed=speed,
                        quiet=True,
                        **prosody_params(intonation),
                    )
                except Exception as exc:  # noqa: BLE001 — 합성 실패를 호출자에게 코드로 전달한다
                    logger.exception("합성이 실패했다")
                    raise SynthesisFailedError(str(exc)) from exc

                끝맺음 = ending_of(문장)
                try:
                    조각 = reshape_voice(
                        np.asarray(파형), sample_rate, pitch_semitones, formant_shift, intonation, 끝맺음
                    )
                except Exception as exc:  # noqa: BLE001 — 효과 실패도 합성 실패로 전달한다
                    logger.exception("음높이·음색 적용이 실패했다")
                    raise SynthesisFailedError(str(exc)) from exc
                조각들.append(조각)
                조각들.append(np.zeros(int(sample_rate * pause_seconds(끝맺음, speed)), dtype=np.float32))

        # 마지막 문장 뒤 쉼은 재생 끝을 늦출 뿐이므로 뺀다
        배열 = apply_gain(np.concatenate(조각들[:-1]), gain_db)
        wav = _to_wav(배열, sample_rate)

        return SynthesisResult(
            wav=wav,
            audio_seconds=len(배열) / sample_rate,
            processing_seconds=time.perf_counter() - started,
            sample_rate=sample_rate,
        )
