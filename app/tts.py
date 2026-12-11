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

#: 포먼트 이동용 STFT 설정 — 44.1kHz에서 창 46ms·홉 5.8ms
_N_FFT = 2048
_HOP = 256
#: 스펙트럼 포락선을 얻을 때 남기는 쿼프런시 상한(초). 하모닉스 결(기본 주기, 높은 목소리 450Hz → 2.2ms)은
#: 버리고 성도(포먼트) 모양만 남기는 경계다. 샘플 수로 고정하면 샘플레이트에 따라 해상도가 달라진다 —
#: 예전엔 40샘플(44.1kHz에서 0.9ms ≈ 1.1kHz 해상도)이라 포먼트가 뭉개져 낮추는 쪽 이동이 거의 먹지 않았다.
_ENVELOPE_QUEFRENCY_S = 0.0022
#: 포락선을 맞출 때 한 빈을 키울 수 있는 최대 배율(+9dB)
_MAX_ENVELOPE_GAIN = 10 ** (9 / 20)


def _spectral_envelope(크기: np.ndarray, sample_rate: int) -> np.ndarray:
    """프레임별 스펙트럼 포락선 — 켑스트럼을 낮은 차수만 남겨 부드럽게 만든다."""
    로그 = np.log(np.maximum(크기, 1e-8))
    켑스트럼 = np.fft.irfft(로그, axis=0)
    차수 = max(8, int(sample_rate * _ENVELOPE_QUEFRENCY_S))
    켑스트럼[차수 : 켑스트럼.shape[0] - 차수 + 1] = 0.0
    return np.exp(np.fft.rfft(켑스트럼, axis=0).real[: 크기.shape[0]])


def _warp_envelope(포락선: np.ndarray, ratio: float) -> np.ndarray:
    """새 포락선(f) = 포락선(f / ratio) — 주파수 축으로 늘이거나 줄인다. 빈 사이는 선형 보간한다."""
    빈수 = 포락선.shape[0]
    원래위치 = np.arange(빈수, dtype=np.float64) / ratio
    아래 = np.clip(np.floor(원래위치).astype(int), 0, 빈수 - 1)
    위 = np.clip(아래 + 1, 0, 빈수 - 1)
    비율 = (원래위치 - np.floor(원래위치))[:, None]
    새포락선 = 포락선[아래] * (1 - 비율) + 포락선[위] * 비율
    # 원래 범위를 벗어난 고역은 끝값으로 채우지 않고 줄인다(쇳소리 방지)
    새포락선[원래위치 > 빈수 - 1] *= 0.1
    return 새포락선


def _impose_envelope(파형: np.ndarray, 목표포락선: np.ndarray, sample_rate: int) -> np.ndarray:
    """파형의 미세 구조(성대 진동·음높이)는 두고 스펙트럼 포락선만 목표로 바꾼다. 위상은 파형 것을 쓴다."""
    import librosa

    스펙트럼 = librosa.stft(파형, n_fft=_N_FFT, hop_length=_HOP)
    크기 = np.abs(스펙트럼)
    # 빈마다 목표 포락선 / 지금 포락선만큼 키우거나 줄인다. 음높이를 내리면 맨 위 대역이 거의 비는데,
    # 거기를 그대로 맞추면 빈 대역의 잡음을 키워 쇳소리가 난다 — 그래서 키우는 쪽은 최대 +9dB로 묶는다.
    프레임 = min(크기.shape[1], 목표포락선.shape[1])
    이득 = 목표포락선[:, :프레임] / np.maximum(_spectral_envelope(크기, sample_rate)[:, :프레임], 1e-8)
    새크기 = 크기.copy()
    새크기[:, :프레임] = 크기[:, :프레임] * np.minimum(이득, _MAX_ENVELOPE_GAIN)
    결과 = librosa.istft(새크기 * np.exp(1j * np.angle(스펙트럼)), hop_length=_HOP, length=len(파형))
    return 결과.astype(np.float32)


def _envelope_of(파형: np.ndarray, sample_rate: int) -> np.ndarray:
    import librosa

    return _spectral_envelope(np.abs(librosa.stft(파형, n_fft=_N_FFT, hop_length=_HOP)), sample_rate)


def shift_formants(파형: np.ndarray, ratio: float, sample_rate: int = 44100) -> np.ndarray:
    """음높이는 그대로 두고 포먼트(음색)만 ratio배로 옮긴다.

    프레임마다 크기 스펙트럼을 포락선(성도)과 미세 구조(성대 진동)로 나누고, 포락선만 주파수 축으로
    늘이거나 줄인 뒤 다시 곱한다. 같은 화자 하나로 체구·나이가 다른 사람처럼 들리게 하는 데 쓴다.
    """
    if abs(ratio - 1.0) < 1e-3 or 파형.size < _N_FFT:
        return 파형
    return _impose_envelope(파형, _warp_envelope(_envelope_of(파형, sample_rate), ratio), sample_rate)


def apply_style(
    파형: np.ndarray,
    sample_rate: int,
    pitch_semitones: float,
    gain_db: float,
    formant_shift: float | None = None,
) -> np.ndarray:
    """합성한 파형에 음높이·음색·음량을 입힌다 — 캐릭터 목소리와 감정 표현.

    MeloTTS 한국어 모델은 화자가 하나뿐이고 감정 조절값이 없으므로 합성 뒤에 바꾼다.
    음높이는 길이를 유지한 채 옮긴다(위상 보코더). 위상 보코더는 포먼트까지 같이 옮기므로,
    `formant_shift`를 주면 **원래 목소리의 포락선**을 그 비율로 늘이거나 줄여 음높이를 옮긴 파형에 다시 입힌다.
    음높이 이동이 남긴 포먼트 변화를 되돌리는 계산을 따로 하지 않아 오차가 쌓이지 않는다
    (음높이만 낮춘 '늘어진 테이프' 소리 대신 실제로 체구가 큰 사람 소리가 난다).
    주지 않으면 포먼트는 음높이를 따라간다(이전 동작).
    음량을 키워도 잘리지 않도록 최대 진폭을 맞춘다.
    """
    배열 = np.asarray(파형, dtype=np.float32)
    목표포락선 = None
    if formant_shift is not None and 배열.size >= _N_FFT:
        목표포락선 = _warp_envelope(_envelope_of(배열, sample_rate), float(formant_shift))
    if pitch_semitones:
        import librosa  # MeloTTS가 이미 끌고 오는 의존성이다

        배열 = librosa.effects.pitch_shift(배열, sr=sample_rate, n_steps=float(pitch_semitones))
    if 목표포락선 is not None:
        배열 = _impose_envelope(배열, 목표포락선, sample_rate)
    if gain_db:
        배열 = 배열 * float(10 ** (gain_db / 20))
    peak = float(np.max(np.abs(배열))) if 배열.size else 0.0
    if peak > PEAK_LIMIT:
        배열 = 배열 * (PEAK_LIMIT / peak)
    return 배열.astype(np.float32)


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

        억양 폭은 합성 중에(MeloTTS 잡음값), 음높이·음색·음량은 합성 뒤에 입힌다.
        """
        if self._model is None:
            raise RuntimeError("모델이 아직 로딩되지 않았다")

        started = time.perf_counter()
        with self._lock:
            try:
                파형 = self._model.tts_to_file(
                    text,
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

        sample_rate = self._sample_rate or 44100
        try:
            배열 = apply_style(np.asarray(파형), sample_rate, pitch_semitones, gain_db, formant_shift)
        except Exception as exc:  # noqa: BLE001 — 효과 실패도 합성 실패로 전달한다
            logger.exception("음높이·음색·음량 적용이 실패했다")
            raise SynthesisFailedError(str(exc)) from exc
        wav = _to_wav(배열, sample_rate)

        return SynthesisResult(
            wav=wav,
            audio_seconds=len(배열) / sample_rate,
            processing_seconds=time.perf_counter() - started,
            sample_rate=sample_rate,
        )
