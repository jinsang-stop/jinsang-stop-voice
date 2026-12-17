"""합성 뒤 음높이·음량 적용 — 모델 없이 사인파로 확인한다."""

from __future__ import annotations

import numpy as np
import pytest

from app.tts import PEAK_LIMIT, apply_style, prosody_params, shift_formants

SR = 22050


def _sine(freq: float, seconds: float = 1.0, amp: float = 0.3) -> np.ndarray:
    t = np.arange(int(SR * seconds)) / SR
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def _dominant_freq(signal: np.ndarray) -> float:
    spectrum = np.abs(np.fft.rfft(signal))
    return float(np.fft.rfftfreq(len(signal), 1 / SR)[np.argmax(spectrum)])


def test_아무것도_안_주면_그대로다():
    wave = _sine(220)
    np.testing.assert_allclose(apply_style(wave, SR, 0, 0), wave, atol=1e-6)


def test_음높이를_내리면_주파수가_내려가고_길이는_그대로다():
    wave = _sine(440)
    shifted = apply_style(wave, SR, -12, 0)  # 한 옥타브 아래
    assert len(shifted) == len(wave)
    assert abs(_dominant_freq(shifted) - 220) < 15


def test_음량을_올려도_최대_진폭을_넘지_않는다():
    wave = _sine(220, amp=0.8)
    louder = apply_style(wave, SR, 0, 12)
    assert float(np.max(np.abs(louder))) <= PEAK_LIMIT + 1e-6


def test_음량을_내리면_작아진다():
    wave = _sine(220, amp=0.5)
    quieter = apply_style(wave, SR, 0, -6)
    assert float(np.max(np.abs(quieter))) < 0.5 * 0.6


def _formant_wave(formant_hz: float, f0: float = 150.0, seconds: float = 1.0) -> np.ndarray:
    """기본 주파수 f0의 하모닉스에 formant_hz 근처를 크게 한 모음 비슷한 신호."""
    t = np.arange(int(SR * seconds)) / SR
    wave = np.zeros_like(t)
    for k in range(1, int((SR / 2) // f0)):
        f = k * f0
        amp = np.exp(-(((f - formant_hz) / 250.0) ** 2)) + 0.02
        wave += amp * np.sin(2 * np.pi * f * t)
    return (0.3 * wave / np.max(np.abs(wave))).astype(np.float32)


def _spectral_peak(signal: np.ndarray) -> float:
    spectrum = np.abs(np.fft.rfft(signal * np.hanning(len(signal))))
    return float(np.fft.rfftfreq(len(signal), 1 / SR)[np.argmax(spectrum)])


def _f0(signal: np.ndarray) -> float:
    """기본 주파수 — 자기상관이 가장 큰 주기(50~400Hz 범위)"""
    x = signal - signal.mean()
    ac = np.fft.irfft(np.abs(np.fft.rfft(x, 2 * len(x))) ** 2)[: len(x)]
    lo, hi = int(SR / 400), int(SR / 50)
    return SR / float(lo + np.argmax(ac[lo:hi]))


def test_포먼트만_옮기면_음색_봉우리는_움직이고_음높이와_길이는_그대로다():
    wave = _formant_wave(1500)
    shifted = shift_formants(wave, 0.8, SR)
    assert len(shifted) == len(wave)
    # 봉우리는 1500 → 약 1200Hz로 내려간다(하모닉스 간격 150Hz만큼 오차 허용)
    assert abs(_spectral_peak(shifted) - 1200) <= 160
    # 기본 주파수는 그대로다
    assert abs(_f0(shifted) - 150) < 10


def test_음색_비율을_주면_음높이를_옮겨도_포먼트는_그_비율에_맞춘다():
    wave = _formant_wave(1500)
    # 한 옥타브 아래로 내리되 포먼트는 원래 그대로(1.0) 둔다
    styled = apply_style(wave, SR, -12, 0, formant_shift=1.0)
    assert abs(_f0(styled) - 75) < 10
    assert abs(_spectral_peak(styled) - 1500) <= 160


def test_억양_폭은_MeloTTS_기본값을_가운데로_둔다():
    assert prosody_params(0.5) == {"sdp_ratio": 0.2, "noise_scale": 0.6, "noise_scale_w": 0.8}
    낮음, 높음 = prosody_params(0.0), prosody_params(1.0)
    assert 낮음["noise_scale"] < 0.6 < 높음["noise_scale"]
    assert 낮음["sdp_ratio"] == 0.0
    # 범위 밖 값은 잘라 쓴다
    assert prosody_params(3.0) == 높음


# --- 높낮이 곡선(WORLD) · 문장 나누기 ---

from app.tts import (  # noqa: E402
    ENDING_EXCLAIM,
    ENDING_QUESTION,
    ENDING_STATEMENT,
    ENDING_TRAIL,
    _shape_f0,
    ending_of,
    f0_range_scale,
    pause_seconds,
    reshape_voice,
    split_for_speech,
)


def _glide(start_hz: float, end_hz: float, seconds: float = 1.0) -> np.ndarray:
    """기본 주파수가 start → end로 미끄러지는 하모닉스 신호 — 말소리 대신 쓴다."""
    n = int(SR * seconds)
    f = np.linspace(start_hz, end_hz, n)
    phase = 2 * np.pi * np.cumsum(f) / SR
    wave = sum((1.0 / k) * np.sin(k * phase) for k in range(1, 8))
    return (0.3 * wave / np.max(np.abs(wave))).astype(np.float32)


def test_억양_폭이_가운데면_곡선을_그대로_두고_양끝에서_넓히거나_좁힌다():
    assert f0_range_scale(0.5) == 1.0
    assert f0_range_scale(0.0) < 1.0 < f0_range_scale(1.0)


def test_곡선_폭을_넓히면_평균은_두고_오르내림이_커진다():
    f0 = np.array([0, 100, 200, 0, 150], dtype=np.float64)
    넓힘 = _shape_f0(f0, 0.0, 1.5, 0.0)
    # 무성음(0)은 그대로
    assert 넓힘[0] == 0 and 넓힘[3] == 0
    로그 = np.log2(f0[f0 > 0])
    새로그 = np.log2(넓힘[넓힘 > 0])
    assert np.mean(새로그) == pytest.approx(np.mean(로그))
    assert np.ptp(새로그) == pytest.approx(1.5 * np.ptp(로그))


def test_의문문은_끝이_오르고_차분한_평서문은_끝이_내려간다():
    f0 = np.full(200, 150.0)
    올림 = _shape_f0(f0, 0.0, 1.0, 2.5)
    내림 = _shape_f0(f0, 0.0, 1.0, -1.5)
    assert 올림[-1] == pytest.approx(150 * 2 ** (2.5 / 12))
    assert 내림[-1] == pytest.approx(150 * 2 ** (-1.5 / 12))
    # 앞부분은 건드리지 않는다
    assert 올림[0] == pytest.approx(150.0) and 내림[0] == pytest.approx(150.0)


def test_문장_끝_부호로_끝맺음을_가린다():
    assert ending_of("영수증이 왜 필요해요?") == ENDING_QUESTION
    assert ending_of("지금 당장 해 주세요!") == ENDING_EXCLAIM
    assert ending_of("그러니까...") == ENDING_TRAIL
    assert ending_of("알겠습니다.") == ENDING_STATEMENT
    assert ending_of("알겠습니다") == ENDING_STATEMENT


def test_대사를_문장으로_나누되_쉼표는_나누지_않는다():
    assert split_for_speech("아니, 영수증이 왜 필요해요? 내가 단골인데. 그러니까... 해 줘요!") == [
        "아니, 영수증이 왜 필요해요?",
        "내가 단골인데.",
        "그러니까...",
        "해 줘요!",
    ]
    assert split_for_speech("부호 없는 대사") == ["부호 없는 대사"]
    # 부호가 여러 개 겹쳐도 빈 문장이 생기지 않는다
    assert split_for_speech("뭐라고요?!") == ["뭐라고요?!"]


def test_빠르게_말할수록_문장_사이_쉼이_짧다():
    assert pause_seconds(ENDING_STATEMENT, 1.2) < pause_seconds(ENDING_STATEMENT, 1.0)
    assert pause_seconds(ENDING_TRAIL, 1.0) > pause_seconds(ENDING_STATEMENT, 1.0)


def test_WORLD로_다섯_반음_넘게_내려도_길이는_그대로고_음높이는_목표만큼_내려간다():
    wave = _glide(220, 220)
    내림 = reshape_voice(wave, SR, -5.5, formant_shift=0.84)
    assert len(내림) == len(wave)
    assert abs(_f0(내림) - 220 * 2 ** (-5.5 / 12)) < 8


def test_의문문_끝맺음을_주면_실제_파형의_끝_음높이가_오른다():
    wave = _glide(180, 180)
    결과 = reshape_voice(wave, SR, 0.0, formant_shift=1.0, ending=ENDING_QUESTION)
    끝 = 결과[-int(SR * 0.05) :]
    앞 = 결과[: int(SR * 0.3)]
    assert _f0(끝) > _f0(앞) * 2 ** (1.5 / 12)


def test_아무것도_바꾸지_않으면_분석하지_않고_그대로_돌려준다():
    wave = _glide(200, 260)
    np.testing.assert_array_equal(reshape_voice(wave, SR), wave)
    np.testing.assert_array_equal(reshape_voice(wave, SR, intonation=0.5), wave)
