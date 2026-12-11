"""`음성 서비스`가 주고받는 응답 모델.

Spring이 이 서비스의 유일한 호출자다(ADR-0008). 응답에 판단을 담지 않는다 —
빈 전사를 오류로 만들지 않고 빈 문자열로 돌려주는 것도 같은 이유다.
`발화 턴`을 소모할지 말지는 백엔드가 정한다.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """헬스 체크 응답. Spring이 세션 시작 전에 훈련 환경 준비 여부를 확인할 때 쓴다.

    전사와 합성 **둘 다** 올라왔을 때만 `status`가 'ok'다. 하나라도 준비되지 않으면
    `훈련 세션`을 온전히 진행할 수 없으므로 200을 주지 않는다(슬라이스 #4·#5).
    """

    status: str = Field(description="전사와 합성이 모두 올라와 요청을 받을 수 있으면 'ok'")
    stt_model: str = Field(description="올라온 faster-whisper 모델 크기")
    stt_device: str = Field(description="추론 장치 — 'cuda' 또는 'cpu'")
    stt_compute_type: str = Field(description="양자화 방식 — 예: float16, int8")
    tts_language: str = Field(description="올라온 MeloTTS 언어 — 'KR'")
    tts_device: str = Field(description="합성 장치. ADR-0009에 따라 항상 'cpu'")
    tts_sample_rate: int = Field(description="합성 오디오의 샘플레이트(Hz)")

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "status": "ok",
                    "stt_model": "small",
                    "stt_device": "cuda",
                    "stt_compute_type": "float16",
                    "tts_language": "KR",
                    "tts_device": "cpu",
                    "tts_sample_rate": 44100,
                }
            ]
        }
    }


class SynthesisRequest(BaseModel):
    """합성 요청.

    `민원인` 대사를 음성으로 바꾼다. 이 서비스는 대사를 만들지도, 검사하지도 않는다 —
    금칙 표현과 한국어 여부를 보는 `출력 검사`는 백엔드 몫이다(ADR-0009).
    여기 도착한 텍스트는 이미 검사를 통과한 것으로 본다.
    """

    text: str = Field(description="합성할 한국어 텍스트")
    speed: float | None = Field(
        default=None,
        description=(
            "말하기 속도. 0보다 커야 하며 아니면 400 `INVALID_SPEED`다."
            " 생략하면 `JINSANGSTOP_TTS_SPEED`(기본 1.0)를 쓴다."
            " 감정 표현(분노는 빠르게 등)에도 쓴다."
        ),
    )
    pitch_semitones: float | None = Field(
        default=None,
        description=(
            "음높이 이동(반음). -12~12. 생략하면 0이다."
            " MeloTTS 한국어 모델은 화자가 하나뿐이라, 캐릭터별 목소리(낮은 남성 톤 등)와"
            " 감정(화나면 높고 빠르게, 진정하면 낮고 느리게)을 합성 뒤 음높이로 만든다."
            " 범위를 벗어나면 400 `INVALID_STYLE`이다."
        ),
    )
    gain_db: float | None = Field(
        default=None,
        description=(
            "음량 조절(dB). -12~12. 생략하면 0이다. 키워도 잘리지 않게 최대치를 넘으면 다시 낮춘다."
            " 범위를 벗어나면 400 `INVALID_STYLE`이다."
        ),
    )
    formant_shift: float | None = Field(
        default=None,
        description=(
            "음색(포먼트) 비율. 0.75~1.25. 원래 목소리 기준이며 음높이와 따로 움직인다."
            " 0.85 안팎이면 굵고 체구 큰 목소리, 1.1 안팎이면 가늘고 젊은 목소리다."
            " 생략하면 포먼트가 음높이를 따라간다(이전 동작)."
            " 범위를 벗어나면 400 `INVALID_STYLE`이다."
        ),
    )
    intonation: float | None = Field(
        default=None,
        description=(
            "억양 폭. 0~1. 클수록 음높이와 박자가 크게 출렁여 격앙되게, 작을수록 평탄하고 차분하게 들린다."
            " 생략하면 0.5(MeloTTS 기본값)다. 범위를 벗어나면 400 `INVALID_STYLE`이다."
        ),
    )

    model_config = {
        "json_schema_extra": {
            "examples": [
                {"text": "환불은 영수증이 있어야 가능합니다.", "speed": 1.0},
                {"text": "지금 장난해요?", "speed": 1.15, "pitch_semitones": -2.5, "gain_db": 3},
                {
                    "text": "아니 그러니까 지금 당장 해 달라고요!",
                    "speed": 1.12,
                    "pitch_semitones": -5,
                    "gain_db": 3,
                    "formant_shift": 0.86,
                    "intonation": 0.8,
                },
            ]
        }
    }


class TranscriptionResponse(BaseModel):
    """전사 결과.

    `text`는 사용자가 말한 내용을 그대로 옮긴 것이다. 말소리가 없었으면 빈 문자열이며,
    이때 `발화 턴`을 소모하지 않고 다시 말하게 안내하는 것은 백엔드의 판단이다.
    """

    text: str = Field(description="전사된 한국어 텍스트. 말소리가 없으면 빈 문자열")
    audio_seconds: float = Field(description="받은 오디오의 길이(초)")
    processing_seconds: float = Field(
        description="전사에 걸린 시간(초). 턴 지연 측정에 쓴다"
    )

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "text": "죄송합니다 손님, 규정상 그건 어렵습니다.",
                    "audio_seconds": 3.4,
                    "processing_seconds": 1.12,
                }
            ]
        }
    }


class ErrorResponse(BaseModel):
    """오류 응답.

    사용자에게 보여줄 문구는 백엔드가 정한다. 여기서는 백엔드가 분기할 수 있는
    오류 코드와, 개발자가 읽을 설명만 내려보낸다.
    """

    error_code: str = Field(description="백엔드가 분기에 쓰는 코드")
    message: str = Field(description="개발자용 설명. 그대로 사용자에게 보여주지 않는다")

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "error_code": "AUDIO_DECODE_FAILED",
                    "message": "오디오를 디코딩하지 못했다. 지원하지 않는 형식일 수 있다.",
                }
            ]
        }
    }
