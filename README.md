# jinsang-stop-voice

「진상 멈춰」 `음성 서비스`(faster-whisper · MeloTTS) · `추론 서비스`(llama.cpp) 실행 설정.

- 도메인 문서 · PRD · 슬라이스: [jinsang-stop/jinsang-stop](https://github.com/jinsang-stop/jinsang-stop)
- 작업 규약: [CONTRIBUTING.md](CONTRIBUTING.md)

이 저장소에는 두 가지가 들어 있다.

- **`음성 서비스`** — faster-whisper 전사와 MeloTTS 합성을 하는 파이썬 HTTP 서비스
- **`추론 서비스` 실행 설정** — llama.cpp `llama-server`를 ADR-0009 기준값으로 띄우는 스크립트

`민원인` 대사 생성과 `태도 3축` 채점은 여기서 하지 않는다. `추론 서비스`는 받은 요청을 그대로
추론할 뿐이고, 프롬프트 조립과 `출력 검사`는 백엔드 몫이다.

이 서비스는 **Spring 백엔드만 호출한다**(ADR-0008). 브라우저에서 직접 부르지 않으며 외부에 노출하지 않는다.
받은 오디오는 디스크에 쓰지 않고 메모리에서만 다룬다(ADR-0006).

## 빠른 시작 — 받아서 바로 시연하기

이 저장소만 받으면 나머지는 스크립트가 맞춘다.

```powershell
git clone https://github.com/jinsang-stop/jinsang-stop-voice.git
cd jinsang-stop-voice
.\setup.cmd        # 처음 한 번(더블클릭해도 된다) — 의존성 · llama.cpp · 모델 약 22GB를 받는다
.\start-demo.cmd   # 다섯 개를 띄우고 다 뜨면 브라우저를 연다(시연 모드) — 계정 demo / demo-pass-1234
```

| 필요한 것 | 기준 |
|---|---|
| GPU | NVIDIA, VRAM 8GB 이상 — 없으면 손님 대사 생성(`추론 서비스`)이 돌지 않는다 |
| RAM | 64GB 권장. 32GB도 끝까지 돌지만 턴당 10~15초 걸린다(2026-12-16 실측) |
| 디스크 | 약 30GB 여유 |
| 프로그램 | Git · Python 3.13 · Node 22.22 이상 · JDK 21 · Docker Desktop |

`setup.cmd`(`scripts\setup.ps1`)가 하는 일:

1. 사양·프로그램 점검 — 모자라면 무엇이 모자란지와 `winget` 설치 명령을 보여 주고 **아무것도 설치하지 않고 멈춘다**
2. 옆 저장소(`jinsang-stop-backend` · `jinsang-stop-frontend`)를 같은 폴더에 클론
3. 음성 서비스 가상환경과 의존성(아래 "설치" 절과 같은 절차)
4. llama.cpp `b11330` CUDA 빌드 · cudart를 `tools\`에 풀고 GPU 인식 확인
5. 추론 모델을 `models\`에 받기 — 끊기면 다시 돌리면 이어받고, 크기와 SHA-256을 허브 값과 맞춘다
6. 음성 모델(whisper · MeloTTS)을 미리 받기 — `start-all.ps1`은 음성 서비스를 오프라인 모드로 띄우므로 캐시가 있어야 한다
7. 프론트 `npm ci` · 백엔드 빌드 · MySQL 이미지 받기

끝난 단계는 건너뛰므로 여러 번 돌려도 된다(`-Force`면 전부 다시). 저장소를 `git pull`한 뒤에도 한 번 돌린다.
처음 한 번은 NVIDIA 제어판의 CUDA 시스템 메모리 폴백을 끈다(아래 "시연 장비 실측" 절).

## 요구 사항

- Python 3.13 (확인 환경: 3.13.2 / Windows 11)
- 별도의 ffmpeg 설치는 **필요 없다.** 오디오 디코딩은 `faster-whisper`가 끌고 오는 PyAV가 처리한다.
- C++ 빌드 도구도 **필요 없다.** 아래 설치 절차대로 하면 전부 미리 빌드된 휠로 깔린다.
- 전사는 GPU가 있으면 쓰고 없으면 CPU로 떨어진다. **합성은 언제나 CPU다**(ADR-0009) —
  시연 장비의 VRAM 8GB는 전사와 `추론 서비스`가 나눠 쓴다.
- CUDA 툴킷 설치도 **필요 없다.** GPU 전사가 찾는 cuBLAS·cuDNN(CUDA 12)은 `requirements.txt`의
  `nvidia-*-cu12` 휠로 깔리고, 서비스가 기동할 때 그 DLL 경로를 스스로 잡는다(`app/config.py`).
  NVIDIA 드라이버만 있으면 된다(확인 환경: 595.95).
- **WSL은 쓰지 않는다.** 두 서비스 모두 윈도에서 네이티브로 돈다. `추론 서비스`의 35B 모델이 VRAM 8GB에
  들어가지 않는 것은 llama.cpp가 전문가 가중치를 RAM에 두는 것으로 풀고(ADR-0009), 이것은 윈도 CUDA
  빌드에서 그대로 된다 — 맥의 통합 메모리가 필요한 구성이 아니다.

## 설치

```bash
python -m venv .venv
.venv\Scripts\activate          # PowerShell은 .venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install --no-deps git+https://github.com/myshell-ai/MeloTTS.git
```

**마지막 줄의 `--no-deps`는 실수가 아니다.** MeloTTS 0.1.2의 `setup.py`는 `numpy==1.26.4`와
`transformers==4.27.4`처럼 오래된 버전을 못박아 두었는데, 그 조합은 Python 3.13용 휠이 없어
소스 빌드로 떨어지고(빌드 도구가 필요해진다) 전사가 쓰는 numpy 2.x도 함께 끌어내린다.
그래서 코드만 받고, 실제로 import 되는 것들은 `requirements.txt`에 최신 버전으로 고정해 두었다.
확인한 조합에서 MeloTTS는 `transformers 5.17.0` · `numpy 2.5.3`과 문제없이 돈다.

**`numba`를 `0.67.0`으로 고정한 것도 실수가 아니다.** librosa가 끌고 오는 의존성인데, 고정하지 않으면
pip가 갓 나온 버전을 깐다. 윈도 11 **스마트 앱 컨트롤**은 평판이 쌓이지 않은 새 바이너리를 막으므로,
2026-09-30에 나온 0.68.0이 깔린 기계에서는 `_typeconv` DLL이 "애플리케이션 제어 정책에서 이 파일을
차단했습니다"로 막혀 MeloTTS가 import되지 않았다(확인함). 스마트 앱 컨트롤을 끄지 않는다 — 버전을
고정해 푼다. 같은 메시지가 다른 패키지에서 나오면 그 패키지도 한 단계 이전 버전으로 고정한다.

환경변수를 바꿀 일이 있으면 `.env.example`을 참고한다. 모든 값에 기본값이 있어 아무것도 설정하지 않아도 뜬다.

### 한국어 발음 처리에 관하여

MeloTTS의 한국어 경로는 `g2pkk`로 한글을 발음대로 바꾸고, 그 과정에서 형태소 분석기를 쓴다.
`g2pkk`는 윈도에서 **`eunjeon`만** 찾는데, `eunjeon`은 PyPI에 Python 3.6용 윈도 휠까지만 올라와 있어
3.13에서는 소스 빌드가 유일하고 그러려면 Visual Studio C++ 빌드 도구가 필요하다.

시연 장비에 빌드 도구를 얹지 않으려고, 같은 mecab-ko 사전을 쓰면서 3.13 윈도 휠이 있는
`mecab-ko`로 갈아끼웠다(`app/korean_g2p.py`). **발음이 달라지지 않는지 확인했다** —
`g2pkk`가 스스로 docstring에 적어둔 예시를 그대로 재현하며, `tests/test_korean_g2p.py`가 이를 지킨다.

```
나의 친구가 mp3 file 3개를 다운받고 있다  ->  나의 친구가 엠피쓰리 파일 세개를 다운받꼬 읻따
```

## 모델 내려받기

**따로 받을 필요 없다.** 처음 기동할 때 faster-whisper가 `models/`로 내려받고(`small` 기준 약 460MB),
MeloTTS도 한국어 가중치를 같은 방식으로 받는다. `models/`는 `.gitignore` 대상이라 커밋되지 않는다.

(`추론 서비스`가 쓰는 GGUF는 이것과 별개다. 아래 "추론 서비스" 절을 보라.)

한 번 받아두면 그다음부터는 캐시에서 올라온다. 네트워크가 없는 시연 환경에서는 `HF_HUB_OFFLINE=1`을
주면 허브에 접속하지 않고 캐시만 쓴다(확인함).

## 실행

```bash
python -m app.main
```

기동 로그에 `음성 서비스 준비 완료`가 찍히면 받을 준비가 된 것이다. 모델 로딩이 끝난 뒤에야
`/health`가 200을 주므로, Spring은 이것만 보고 `훈련 세션` 시작 여부를 정할 수 있다.

**모델 로딩이 실패해도 서비스는 죽지 않는다.** 로그에 `모델 로딩 실패`를 남기고 계속 떠서
`/health`가 503 `STT_NOT_READY`를 준다. 프로세스가 죽으면 Spring이 받는 것은 연결 거부뿐이고
문서에 적힌 503은 영원히 나오지 않는 죽은 계약이 되기 때문이다.

기본 주소는 `http://127.0.0.1:8000`이다. **루프백을 벗어나게 바꾸지 않는다** — 그건 배포 설정이 아니라
ADR-0008을 어기는 일이다.

API 문서: <http://127.0.0.1:8000/docs>

## 엔드포인트

### `GET /health` — 준비 여부

Spring이 `훈련 세션`을 시작하기 전에 확인한다. 200이 아니면 세션을 만들지 않는다.

```bash
curl http://127.0.0.1:8000/health
```

```json
{
  "status": "ok",
  "stt_model": "small", "stt_device": "cpu", "stt_compute_type": "int8",
  "tts_language": "KR", "tts_device": "cpu", "tts_sample_rate": 44100
}
```

**전사와 합성이 둘 다 올라왔을 때만 200이다.** 전사만 되고 합성이 안 되면 `민원인`이 말을
못 하므로 온전한 `훈련 세션`이 아니다. 준비되지 않은 쪽에 따라 `503` ·
`STT_NOT_READY` 또는 `TTS_NOT_READY`를 준다.

`추론 서비스`는 별도 프로세스이므로 여기서 확인하지 않는다 — 백엔드가 8081을 따로 본다.

### `POST /transcribe` — 한국어 전사

오디오를 **요청 본문에 원시 바이너리로** 담아 보낸다. multipart가 아니다 — Starlette이 1MB 넘는
업로드를 임시 파일로 디스크에 흘리기 때문에, ADR-0006을 지키려면 본문으로 받는 쪽이어야 한다.

| 항목 | 값 |
|---|---|
| 메서드 · 경로 | `POST /transcribe` |
| `Content-Type` | 오디오 형식을 적는다. 서비스가 파싱하지 않고 PyAV가 판별한다 |
| 본문 | 오디오 바이트 그대로 |

```bash
curl -X POST http://127.0.0.1:8000/transcribe \
  -H "Content-Type: audio/webm;codecs=opus" \
  --data-binary @녹음.webm
```

```json
{ "text": "죄송합니다. 손님. 규정상 그건 어렵습니다.", "audio_seconds": 5.46, "processing_seconds": 2.23 }
```

받는 형식은 `wav` · `webm/opus` · `ogg/opus` · `mp3`를 실제로 확인했다. 브라우저 `MediaRecorder`가
내보내는 `webm/opus`가 여기 포함된다.

**말소리가 없으면 오류가 아니라 빈 문자열(`text: ""`)에 200이다.** 이 서비스는 변환만 하고 판단하지
않는다 — 빈 전사에 `발화 턴`을 소모하지 않는 처리는 백엔드 몫이다(슬라이스 #4).

| 상태 | `error_code` | 언제 |
|---|---|---|
| 400 | `EMPTY_REQUEST_BODY` | 본문이 비었다 |
| 413 | `AUDIO_TOO_LARGE` | `JINSANGSTOP_MAX_AUDIO_BYTES`(기본 25MB)를 넘었다 |
| 422 | `AUDIO_DECODE_FAILED` | 보낸 바이트를 오디오로 열지 못했다 — **보낸 쪽 문제** |
| 503 | `STT_NOT_READY` | 모델이 아직 안 올라왔다 — **이쪽 문제** |
| 503 | `STT_FAILED` | 오디오는 받았는데 전사가 실패했다(예: GPU 메모리 부족) — **이쪽 문제** |

422와 503을 가르는 기준은 "누구 탓인가"다. 422는 다시 말하게 해서 풀리는 문제이고,
503 두 가지는 다시 말해도 풀리지 않는다 — 백엔드는 이 둘을 훈련 환경 문제로 다뤄야 한다.
전사 중 GPU 메모리가 부족한 경우가 `STT_FAILED`로 오는데, 이걸 422로 내려보내면 백엔드가
"다시 말해 달라"를 띄우고 사용자는 같은 말을 반복하는데 원인은 GPU에 있게 된다.

413은 `Content-Length`를 먼저 보고 본문을 받기 전에 거절한다. 헤더가 없는 청크 전송이면
받으면서 누적 합계로 세다가 상한을 넘는 순간 끊는다. 본문을 통째로 읽은 뒤 크기를 재면
상한이 막으려던 메모리 고갈을 못 막기 때문이다.

### `POST /synthesize` — 한국어 합성

`민원인` 대사를 음성으로 바꾼다. **성공 응답의 본문은 JSON이 아니라 오디오 바이트**다.

| 항목 | 값 |
|---|---|
| 메서드 · 경로 | `POST /synthesize` |
| `Content-Type` | `application/json` |
| 바디 | `{"text": "...", "speed": 1.0, "pitch_semitones": 0, "gain_db": 0, "formant_shift": 0.85, "intonation": 0.5}` — `text` 외에는 모두 생략 가능 |
| 응답 | `audio/wav` (16비트 PCM, 모노, 44100Hz) |

```bash
curl -X POST http://127.0.0.1:8000/synthesize \
  -H "Content-Type: application/json" \
  -d "{\"text\": \"환불은 영수증이 있어야 가능합니다.\"}" \
  --output 민원인.wav
```

본문이 오디오라 측정값을 JSON에 섞을 수 없으므로 헤더로 준다.

```
content-type: audio/wav
x-audio-seconds: 3.52
x-processing-seconds: 2.80
x-sample-rate: 44100
```

`speed`를 생략하면 `JINSANGSTOP_TTS_SPEED`(기본 1.0)를 쓴다.

**캐릭터 목소리와 감정.** MeloTTS 한국어 모델은 화자가 하나뿐이라, 같은 목소리를 아래 값으로 바꿔
캐릭터(카드)와 감정을 나눈다. 백엔드가 카드 기본값 위에 감정 변화를 더해 보낸다.

| 값 | 범위 | 언제 입히나 | 효과 |
|---|---|---|---|
| `pitch_semitones` | ±12 | 합성 뒤(위상 보코더) | 음높이 |
| `formant_shift` | 0.75~1.25 | 합성 뒤(스펙트럼 포락선 이동) | **음색** — 원래 목소리 기준 비율. 0.85면 굵고 체구 큰 목소리, 1.07이면 가늘고 젊은 목소리. 음높이와 따로 움직인다. 생략하면 음높이를 따라간다(이전 동작 — 음높이만 낮추면 '늘어진 테이프' 소리가 난다) |
| `intonation` | 0~1 | 합성 중(MeloTTS 잡음값) | **억양 폭** — 클수록 음높이·박자가 출렁여 격앙되게, 작을수록 평탄하게. 0.5가 MeloTTS 기본값 |
| `gain_db` | ±12 | 합성 뒤 | 음량. 최대 진폭을 넘지 않게 맞춘다 |

음높이만으로 나누던 때는 두 손님이 같은 사람처럼 들렸다. 귀로 비교하려면
`scriptsoice_samples.py`가 카드별 목소리 × 감정 5종을 WAV로 뽑는다(일반 터미널에서 돌린다).

이 서비스는 대사를 만들지도 검사하지도 않는다. 금칙 표현과 한국어 여부를 보는 `출력 검사`는
백엔드 몫이고(ADR-0009), 여기 도착한 텍스트는 이미 통과한 것으로 본다.

| 상태 | `error_code` | 언제 |
|---|---|---|
| 400 | `EMPTY_TEXT` | 텍스트가 비었거나 공백뿐이다 |
| 400 | `INVALID_SPEED` | `speed`가 0 이하이거나 유한한 수가 아니다 — 보낸 쪽 문제 |
| 400 | `INVALID_STYLE` | `pitch_semitones`·`gain_db`·`formant_shift`·`intonation`이 범위를 벗어났다 |
| 413 | `TEXT_TOO_LONG` | `JINSANGSTOP_MAX_TEXT_CHARS`(기본 500자)를 넘었다 |
| 503 | `TTS_NOT_READY` | 모델이 아직 안 올라왔다 — **이쪽 문제** |
| 503 | `TTS_FAILED` | 텍스트는 받았는데 합성이 실패했다 — **이쪽 문제** |

합성 실패에 422를 두지 않은 것은 의도적이다. 보낸 텍스트가 잘못된 경우와 이쪽 장애를
신뢰할 만하게 가려낼 방법이 없어서, 가려낼 수 있는 척하는 대신 전부 이쪽 문제로 보고한다.
길이와 빈 문자열, 0 이하의 `speed`처럼 확실히 판별되는 것만 먼저 거른다.

## 추론 서비스 (llama-server)

`민원인` 대사 생성과 `태도 3축` 채점을 맡는 로컬 LLM 서비스다. `음성 서비스`와 **별개 프로세스**이고,
이 저장소는 실행 설정만 갖는다. 프롬프트 조립과 `출력 검사`는 백엔드 몫이다(ADR-0009).

### 내려받기

둘 다 `.gitignore` 대상이라 커밋되지 않는다.

1. **llama-server** — [ggml-org/llama.cpp 릴리스](https://github.com/ggml-org/llama.cpp/releases)에서
   빌드를 받아 `tools/llama-<빌드번호>/`에 푼다.
   - 시연 장비(RTX 5060 Ti)는 **CUDA 빌드**를 쓴다: `llama-<빌드>-bin-win-cuda-13.4-x64.zip`.
     CUDA 툴킷이 설치돼 있지 않으면 같은 릴리스의 `cudart-llama-bin-win-cuda-13.4-x64.zip`도 함께 푼다.
   - 실행 스크립트의 기본 경로는 `tools/llama-b11330/`이다. 시연 장비에서 확인한 빌드이고,
     드라이버가 CUDA 13.2까지만 표시해도(595.95) 13.4 빌드가 GPU를 잡는다
     (`llama-server --list-devices` → `CUDA0: NVIDIA GeForce RTX 5060 Ti`).
     다른 빌드를 쓰면 `JINSANGSTOP_LLAMA_DIR`로 경로를 준다.
   - Vulkan 백엔드는 쓰지 않는다(ADR-0009).
2. **모델 가중치** — Qwen3.6-35B-A3B의 GGUF를 `models/`에 둔다. 공식 가중치에서 양자화한 것만 쓰고,
   검열이 제거된(abliterated·uncensored) 변형은 쓰지 않는다(ADR-0009).
   Q4_K_M이 약 21GB이므로 디스크와 RAM 여유를 먼저 확인한다.
   시연 장비에서는 [unsloth/Qwen3.6-35B-A3B-GGUF](https://huggingface.co/unsloth/Qwen3.6-35B-A3B-GGUF)의
   `Qwen3.6-35B-A3B-UD-Q4_K_M.gguf`(22,134,528,992바이트)를 스크립트 기본 이름
   `models/Qwen3.6-35B-A3B-Q4_K_M.gguf`로 받아 썼다. 큰 파일이라 내려받기가 중간에 끊겨도 오류 없이
   끝나는 경우가 있었다 — 크기와 SHA-256을 허브 값과 맞춰 본 뒤 쓴다. 덜 받은 파일은 기동할 때
   `data is not within the file bounds`로 실패한다.

### 실행

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run-inference-service.ps1
```

경로와 인자는 환경변수로 바꾼다(`.env.example`의 "추론 서비스" 절). 기본값은 ADR-0009의
실행 기준값 그대로다. 배치 파일이 아니라 PowerShell인 이유는, cmd가 UTF-8로 저장한 한글 주석을
콘솔 코드페이지로 잘못 읽어 스크립트 자체가 깨지기 때문이다.

### 확인된 지원 범위

ADR-0009와 PRD-v2가 "받은 `llama-server` 버전에서 확인한다"고 남겨 둔 항목들이다.
**빌드 `b11026`(`0.4.1-dev`, 커밋 `b49650adb`)에서 직접 확인했다.**

시연 장비가 없어 CUDA 빌드 대신 같은 릴리스의 **CPU 빌드**에 Qwen3-0.6B를 올려 확인했다.
여기서 보는 것은 API가 그 인자를 받아들이는지이고 그건 백엔드 종류가 아니라 버전의 함수이므로,
시연 장비에서는 **같은 태그의 CUDA 빌드**를 쓰면 같은 결과가 나온다.

이후 시연 장비에서 **CUDA 빌드 `b11330`(`0.5.0-dev`, 커밋 `c061df198`)에 Qwen3.6-35B-A3B Q4_K_M**을 올려
`id_slot`(0·1) · `chat_template_kwargs` · 한글 속성명 JSON 스키마를 다시 확인했다. 결과는 아래 표와 같다.

| 항목 | 결과 | 확인 방법 |
|---|---|---|
| `id_slot` | **된다** | `/completion` 응답에 `id_slot: 1`이 그대로 돌아오고, 서버 로그에 `selected slot by id (1)`이 찍힌다 |
| `chat_template_kwargs` | **된다** | `{"enable_thinking": false}`를 주면 `reasoning_content`가 사라진다. 빼면 다시 나타난다 |
| JSON 스키마 응답 형식 | **된다** | `response_format: json_schema`에 한글 속성명(`대사`·`진정함`)과 `strict: true`를 주었더니 스키마대로 파싱되는 JSON만 나왔다 |
| 슬롯당 컨텍스트 | `-c` ÷ `-np` | `-c 16384 -np 2`로 띄우면 `n_ctx_slot = 8192`다. 슬롯당 값을 직접 주려면 `--kv-unified-per-slot`이 따로 있다 |

주의할 점 세 가지를 함께 확인했다.

- **`id_slot` 범위를 검사하지 않는다.** 슬롯이 2개인데 `id_slot: 99`를 보내도 오류가 아니라
  200이 돌아오고 로그에는 `selected slot by id (99)`가 찍히지만 실제로는 다른 슬롯이 쓰인다.
  "슬롯 0은 연기, 슬롯 1은 채점"이라는 경계(ADR-0009)를 서버가 지켜 주지 않으므로 백엔드가
  보내는 값을 스스로 맞춰야 한다.
- **CORS 기본값이 `*`다.** llama-server가 기동할 때 스스로 위험하다고 경고한다. 루프백 바인딩이
  외부는 막지만 시연 장비 브라우저에서 열린 아무 페이지나 요청을 보낼 수 있으므로, 실행 스크립트에
  `--cors-origins localhost`를 넣어 좁혀 두었다. Spring은 서버에서 부르므로 `Origin`이 없어 영향이 없다.
- **JSON 스키마는 모양만 강제한다.** 시스템 프롬프트에 출력 형식을 적지 않은 연기 요청에서
  temperature 0.8 · seed 7이 `{"대사": "},{", "진정함": false}`를 냈다 — 스키마는 통과하지만 대사가 아니다.
  프롬프트에 `{"대사", "진정함"} JSON으로만 답한다`를 적자 같은 조건에서 정상 대사가 나왔다.
  백엔드는 연기 프롬프트에 출력 형식을 함께 적고, `출력 검사`에서 대사 내용도 본다.

추론 모드는 요청마다 `chat_template_kwargs`로 끄는 것 외에 서버 인자 `--reasoning off`로도 끌 수 있다.
어느 쪽을 쓸지는 백엔드와 맞춘다.

## 통합 실행 · 통합 점검

세 저장소(`jinsang-stop-backend` · `-frontend` · `-voice`)를 나란히 클론해 두면 한 번에 띄우고 점검할 수 있다.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-all.ps1           # MySQL·추론·음성·백엔드·프론트를 각자 창으로
powershell -ExecutionPolicy Bypass -File scripts\start-all.ps1 -Smoke    # 다 뜨면 통합 점검까지
powershell -ExecutionPolicy Bypass -File scripts\start-all.ps1 -Demo     # 시연 모드(짧은 훈련 + 시연 계정 기록)
.venv\Scripts\python.exe scripts\integration_smoke.py --card 2           # 이미 떠 있으면 점검만
```

- `start-all.ps1` — 다섯 개를 각자 창으로 띄우고 헬스 체크가 다 통과하면 **브라우저를 `http://localhost:5173`으로 직접 연다**
  (`-NoBrowser`로 끈다. `-Smoke`일 때는 열지 않는다). 이미 떠 있는 것은 건너뛰고, 기다리는 동안 15초마다 무엇을 기다리는지 찍는다.
  - 순서: 음성 서비스(가장 오래 걸림) → Docker 켜기(기다리지 않음) → 추론 → 프론트 → Docker 대기 → MySQL → 백엔드.
    DB가 필요 없는 셋을 Docker가 뜨는 동안 함께 올린다. 3306을 다른 DB가 쓰면 `compose.mysql-3307.yaml`로 3307에 열고
    백엔드 `DB_URL`도 맞춘다.
  - 실측(RTX 5060 8GB · RAM 32GB, Docker가 꺼진 상태에서 "모두 떴다"까지): 순서를 바꾸기 전 57.4초 → 바꾼 뒤 53.1초.
    Docker 기동이 13~31초로 들쭉날쭉하고, 음성 서비스가 혼자면 21초인데 Docker·추론과 함께 뜨면 50초 안팎까지 늘어 이 PC에서는
    차이가 작았다. Docker가 이미 떠 있으면 39초. 발표 직전이 아니라 **미리 띄워 두는 것**이 가장 확실하다.
  - Docker 엔진이 꺼져 있으면 Docker Desktop을 켠다. 비정상 종료 뒤 `%LOCALAPPDATA%\Docker\run`에 남은
    소켓 파일(`sailor-ingest.sock` 등) 때문에 Docker Desktop이 "rename ... The file cannot be accessed by the system"
    오류 창을 띄우며 죽는 일이 있어, Docker Desktop이 돌고 있지 않을 때만 그 파일들을 지우고 띄운다.
  - RAM이 64GB보다 작으면 백엔드의 추론 대기 시간(`INFERENCE_COMPLETION_TIMEOUT`)을 300초로 늘린다.
    RAM 32GB PC에서 기본값 60초로는 첫 직원 턴이 503으로 끝났다.
- `integration_smoke.py` — 브라우저·마이크 없이 실제 경로를 탄다. 점검용 계정 가입 → 세션 시작(첫 마디 음성)
  → 무음 제출이 `UNHEARD`이고 턴을 안 쓰는지 → 직원 대사를 **음성 서비스로 합성해 녹음 대신** 제출
  (전사 · 장면 판정 · 손님 대사 · 감정 · 음성) → 점수 조회 → 중단 → 리포트. 단계마다 걸린 시간을 찍고,
  어긋나면 종료 코드 1이다. 동시에 1세션만 되므로 브라우저 세션이 진행 중이면 먼저 중단한다.
- `-Demo` — 백엔드를 시연 모드로 띄운다. 훈련은 장면 2개(첫 장면 + 마무리 장면)·최대 6턴으로 줄고
  (`-DemoScenes 3 -DemoTurns 8`처럼 바꿀 수 있다), 시연 계정 `demo` / `demo-pass-1234`에 지난 2주치 연습 기록
  (실패 2번 뒤 점점 빨리 진정)이 들어가 성장 기록 그래프가 처음부터 보인다. 백엔드가 이미 떠 있으면 적용되지
  않으니 백엔드 창을 닫고 다시 실행한다. 실측: 짧은 모드에서 두 카드 모두 4턴(약 30초)에 진정.

### 발표장 시연 체크리스트

- 노트북 한 대에서 다섯 개가 다 돈다(외부 네트워크 불필요). 전날 `-Demo -Smoke`로 한 번 끝까지 돌려 둔다.
- **마이크**: 핀 마이크나 단일 지향 마이크를 쓴다. 강당 스피커 소리가 마이크로 다시 들어가면 손님 말이 전사돼
  엉뚱한 판정이 나온다 — 말할 때만 「말하기 시작」을 누르고, 스피커와 마이크를 떨어뜨린다.
  시작 전에 훈련 화면의 「마이크 테스트」로 입력 장치와 레벨을 확인한다.
- **스피커**: 손님 목소리는 노트북 출력으로 나온다. 윈도 기본 출력 장치를 강당 스피커(HDMI·3.5mm)로 바꿔 둔다.
- **발표 10분 전에 `start-demo.cmd`로 미리 띄워 둔다.** 다섯 개가 뜨는 데 40~60초가 걸리고, 다 뜨면 브라우저가 저절로 열린다.
  기동 직후 첫 턴은 추론 모델이 덜 데워져 느리다(RAM 32GB PC 실측: 첫 턴 47.5초, 다음 턴부터 7.5~9.0초) — 발표 전에 한 판 돌려 둔다.
  미리 점검까지 하려면 `.\start-demo.cmd -Smoke`(훈련 한 판을 자동으로 끝까지 돌린 뒤 브라우저를 연다).
  Docker Desktop 설정 → General의 "Start Docker Desktop when you sign in to your computer"를 켜 두면 Docker를 기다리는 시간이 없어진다.
- 동시에 1세션만 된다. 발표 중 다른 탭에서 훈련을 열지 않는다.

## 테스트

```bash
python -m pytest tests/ -v
```

라우터 계약 테스트와 한국어 발음 테스트는 모델 없이 돈다(몇 초).

실제 모델을 태우는 통합 검증은 기본으로 건너뛴다. 켜서 돌리려면:

```bash
JINSANGSTOP_RUN_INTEGRATION=1 python -m pytest tests/ -v
```

- `tests/test_stt_integration.py` — 한국어 전사. 샘플은 윈도 내장 TTS(`ko-KR`)로 그 자리에서
  합성하고 바이트를 읽는 즉시 지운다. `ko-KR` 음성이 없는 기계에서는 건너뛴다.
- `tests/test_tts_integration.py` — 한국어 합성. **파형이 있다는 것만으로 "재생 가능"을
  주장하지 않는다** — 합성한 음성을 이 서비스의 전사기로 되돌려 알아들을 수 있는 한국어인지까지 본다.
- `tests/test_korean_g2p.py` — 형태소 분석기를 갈아끼운 뒤에도 발음이 같은지. 모델이 필요 없어 항상 돈다.

이 검증들이 이슈 #1·#2의 완료 조건 중 "한국어 전사", "재생 가능한 음성", "오디오가 디스크에
남지 않음"을 기계로 확인한다.

## 직접 확인하는 방법

루프백 밖에서 접속되지 않는지:

```bash
netstat -ano | findstr :8000        # 127.0.0.1:8000 만 LISTENING 이어야 한다
curl --max-time 5 http://<이_기계의_LAN_IP>:8000/health   # 연결 거부되어야 한다
```

요청 처리 후 오디오가 남지 않았는지 — 저장소와 `%TEMP%`에 오디오 파일이 새로 생기지 않아야 한다.
`tests/test_stt_integration.py`가 같은 것을 자동으로 확인한다.

합성이 실제로 알아들을 수 있는 한국어인지 — 합성한 WAV를 그대로 전사에 넣어 본다.
서비스를 띄운 채로:

```bash
curl -X POST http://127.0.0.1:8000/synthesize -H "Content-Type: application/json" \
  -d "{\"text\": \"죄송합니다 손님. 규정상 그건 어렵습니다.\"}" --output 확인.wav
curl -X POST http://127.0.0.1:8000/transcribe -H "Content-Type: audio/wav" --data-binary @확인.wav
```

확인한 결과는 `{"text":"죄송합니다, 손님. 뷰정상 그건 어렵습니다.", ...}`였다.
작은 전사 모델이 합성음을 다루므로 토씨까지 같지는 않지만, 알아들을 수 있는 한국어가 나온다는
증거로는 충분하다. `tests/test_tts_integration.py`가 같은 것을 자동으로 확인한다.
(확인이 끝나면 `확인.wav`를 지운다 — 서비스는 파일을 만들지 않지만 이 명령은 만든다.)

크기 상한이 메모리를 정말 지키는지 — 상한을 작게 두고 큰 본문을 보내면서 프로세스 RSS를 본다.
거절되는 동안 RSS가 올라가지 않아야 한다. 이 확인은 테스트로 옮기지 못했다.
`TestClient`(httpx의 ASGI 전송)가 요청 본문을 서버에 넘기기 전에 다 소진해서, 서버가 중간에
끊어도 클라이언트 쪽에서는 구분이 되지 않기 때문이다.

```bash
JINSANGSTOP_MAX_AUDIO_BYTES=1024 JINSANGSTOP_VOICE_PORT=8020 python -m app.main
# 다른 셸에서 — 300MB를 보내고 RSS를 지켜본다
curl -X POST http://127.0.0.1:8020/transcribe --data-binary @big.bin -w "%{size_upload}"
```

확인한 결과는 `Content-Length`가 있으면 업로드 0바이트에 RSS 증가 0MB,
청크 전송이면 300MB 중 약 0.6MB만 올라가고(소켓 버퍼에 실려 있던 분량) RSS 증가 0MB다.

## 측정값 (참고)

시연 장비 실측은 이 절 끝에 있다. 바로 아래 값은 **시연 장비의 것이 아니다.** 측정한 기계는 Intel Core Ultra 5 125H · RAM 16GB ·
NVIDIA GPU 없음(Intel Arc 내장)이고, ADR-0009가 말하는 시연 장비는 RTX 5060 Ti · RAM 64GB ·
Core Ultra 7이다. 전사는 GPU가 없어 CPU `int8`로 떨어졌고, 합성은 어차피 CPU다.

전사 — `small` · CPU · `int8`, 5.46초 한국어 발화:

| 항목 | 값 |
|---|---|
| 모델 로딩 | 약 2초 (캐시), 최대 RSS 714MB |
| 전사 | 2.3초 (실시간계수 0.42x) |

합성 — MeloTTS `KR` · CPU, 예열 뒤 3회 평균:

| 항목 | 값 |
|---|---|
| 첫 기동(전사+합성 로딩, 예열 포함) | 약 10초 |
| 합성 | 오디오 1초당 약 0.77초 (실시간계수 0.74~0.80x) |
| 출력 | 16비트 PCM · 모노 · 44100Hz |

`JINSANGSTOP_TTS_WARMUP=false`로 예열을 끄면 **첫 합성만** 실시간계수 2.8배까지 느려진다.
기본값을 켜 둔 이유다 — 첫 `발화 턴`만 유독 느린 것은 훈련 흐름을 끊는다.

전사와 합성 모델을 모두 올린 프로세스의 RSS는 약 2.35GB다. ADR-0009 자원 배치표에서
MeloTTS는 CPU 칸에 있으므로 이 값은 VRAM이 아니라 RAM을 쓴다.

### 시연 장비 실측 (2026-10-02)

RTX 5060 Ti 8GB · RAM 64GB · Core Ultra 7 265 · Windows 11 · 드라이버 595.95.
`음성 서비스`(기본값 그대로 — 전사 `small` · `cuda` · `float16`)와 `추론 서비스`(스크립트 기본값 —
`b11330` CUDA 빌드 · Qwen3.6-35B-A3B Q4_K_M · `--n-cpu-moe 99`)를 **함께 띄운 상태**에서 쟀다.

| 항목 | 값 |
|---|---|
| VRAM 합계(OS 화면 포함) | 약 4.4GB / 8GB |
| ㄴ 전사 모델 | 약 0.75GB (계획값 1.5GB) |
| RAM 합계(시스템 전체) | 약 34GB / 64GB |
| `추론 서비스` 기동 | 약 3초 (가중치는 mmap) |
| 생성 속도 | 초당 약 47토큰 |
| 프롬프트 처리 — 캐시 없음 | 2,915토큰에 9.3초 (초당 약 315토큰) |
| 프롬프트 처리 — 같은 슬롯의 다음 턴 | 27토큰에 0.26초 |

한 `발화 턴` — 직원 음성 전사 → 연기 요청(슬롯 0, 캐시 예열 뒤) → 대사 합성:

| 전사 | 대사 생성 | 합성(음성 약 7초) | 합계 |
|---|---|---|---|
| 0.6~0.9초 | 1.1~1.6초 | 1.4초 | **3.1~3.7초** |

- 캐시가 없으면 긴 카드 프롬프트 처리만 10초 가까이 걸린다. ADR-0009의 "세션 시작 시 카드·강도 프롬프트
  캐시 예열"이 턴 지연을 지키는 전제다.
- `--n-cpu-moe 32`로 전문가 일부를 GPU에 올리면 VRAM이 7.7GB까지 차는데 생성 속도는 5~10%만 오른다.
  KV 캐시가 세션 내내 커지는 것을 생각하면 여유가 없으므로 **기본값 99를 유지한다.**
- 위 VRAM은 NVIDIA 제어판의 CUDA 시스템 메모리 폴백을 끈("시스템 메모리 비대체 선호") 상태를 전제로 한다(ADR-0009).
  NVIDIA 제어판 → 3D 설정 관리 → 전역 설정 → `CUDA - 시스템 메모리 대체 정책` → `시스템 메모리 비대체 선호`
  (영문 드라이버: `CUDA - Sysmem Fallback Policy` → `Prefer No Sysmem Fallback`). 고른 뒤 `적용`을 눌러야 저장된다.

## 설정

전부 환경변수이고 전부 기본값이 있다. 자세한 설명은 [.env.example](.env.example)에 있다.

| 변수 | 기본값 |
|---|---|
| `JINSANGSTOP_VOICE_HOST` | `127.0.0.1` |
| `JINSANGSTOP_VOICE_PORT` | `8000` |
| `JINSANGSTOP_STT_MODEL` | `small` |
| `JINSANGSTOP_STT_DEVICE` | `auto` (CUDA 장치가 있고 cuBLAS가 올라오면 `cuda`, 아니면 `cpu`) |
| `JINSANGSTOP_STT_COMPUTE_TYPE` | `cuda`면 `float16`, `cpu`면 `int8` |
| `JINSANGSTOP_STT_BEAM_SIZE` | `5` |
| `JINSANGSTOP_STT_DOWNLOAD_ROOT` | `./models` |
| `JINSANGSTOP_MAX_AUDIO_BYTES` | `26214400` (25MB) |
| `JINSANGSTOP_TTS_WARMUP` | `true` |
| `JINSANGSTOP_TTS_SPEED` | `1.0` |
| `JINSANGSTOP_MAX_TEXT_CHARS` | `500` |

`추론 서비스`는 이 서비스가 읽지 않는 별도 환경변수를 쓴다(`JINSANGSTOP_LLAMA_*`).
목록은 [.env.example](.env.example)에 있고, 실행 스크립트만 그 값을 본다.
