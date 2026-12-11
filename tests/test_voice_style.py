"""합성 뒤 음높이·음량 적용 — 모델 없이 사인파로 확인한다."""

from __future__ import annotations

import numpy as np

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
