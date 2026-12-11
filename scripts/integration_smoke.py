"""「진상 멈춰」 통합 점검 — 음성·추론·백엔드가 실제로 맞물려 도는지 한 번에 확인한다.

브라우저와 마이크 없이 실제 경로를 그대로 탄다.

1. 세 서비스 헬스 체크(음성 8000 · 추론 8081 · 백엔드 8080)
2. 점검용 계정 가입·로그인 → 카드 조회 → 훈련 세션 시작(첫 마디 음성까지)
3. 무음 녹음 제출 → `UNHEARD`이고 턴이 줄지 않는지
4. 직원 대사를 음성 서비스로 **합성해 녹음 대신** 제출 → 전사 · 장면 판정 · 손님 대사 · 감정 · 음성
5. 점수 조회 → 세션 중단(진정 전이면) → 리포트

외부 패키지를 쓰지 않는다(표준 라이브러리만). 음성 서비스 가상환경 파이썬으로 돌리면 된다.

    .venv\\Scripts\\python.exe scripts\\integration_smoke.py
    .venv\\Scripts\\python.exe scripts\\integration_smoke.py --card 2 --intensity 2

성공하면 0, 하나라도 어긋나면 1로 끝난다. 각 단계의 걸린 시간을 함께 찍는다.
"""

from __future__ import annotations

import argparse
import base64
import http.cookiejar
import io
import json
import secrets
import sys
import time
import urllib.error
import urllib.request
import wave

# 카드별 직원 대사 — 장면 순서대로 기준을 넘도록 쓴 모범 응대. 앞의 하나는 일부러 기준에 못 미치게 했다.
SCRIPTS: dict[int, list[str]] = {
    1: [
        "영수증이 없으면 환불은 안 됩니다.",  # 사과 없이 규정부터 — 미달이 나와야 자연스럽다
        "상한 도시락 때문에 많이 불쾌하셨을 것 같아요. 정말 죄송합니다.",
        "바쁘신데 죄송합니다. 다만 구매 내역을 확인하지 않고는 현금으로 환불해 드릴 수가 없습니다.",
        "불편하셨던 점 정말 죄송합니다. 카드로 결제하셨다면 결제 내역을 바로 조회해 드리고, 아니면 본사 고객센터에 접수해 드리겠습니다.",
    ],
    2: [
        "다시 만들어 드리면 되잖아요.",
        "주문하신 음료와 다르게 나와서 오래 기다리시게 했네요. 정말 죄송합니다.",
        "죄송하지만 무료 음료 쿠폰은 매장 규정상 드릴 수가 없습니다.",
        "기다리시게 해서 죄송합니다. 주문하신 음료는 지금 바로 제일 먼저 다시 만들어 드리고, 쿠폰은 규정상 어려운 점 양해 부탁드립니다.",
    ],
}


class Failure(Exception):
    pass


class Client:
    def __init__(self, backend: str, voice: str) -> None:
        self.backend = backend.rstrip("/")
        self.voice = voice.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def request(self, method: str, url: str, body: bytes | None = None, content_type: str | None = None,
                timeout: float = 120) -> tuple[int, bytes, str]:
        req = urllib.request.Request(url, data=body, method=method)
        if content_type:
            req.add_header("Content-Type", content_type)
        # 백엔드 CORS·세션 쿠키는 프론트 주소를 기준으로 한다
        req.add_header("Origin", "http://localhost:5173")
        try:
            with self.opener.open(req, timeout=timeout) as res:
                return res.status, res.read(), res.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers.get("Content-Type", "")
        except urllib.error.URLError as e:
            raise Failure(f"{url} 에 연결하지 못했다 — 서비스가 떠 있나? ({e.reason})") from e

    def api(self, method: str, path: str, payload: object | None = None, expect: tuple[int, ...] = (200, 201),
            timeout: float = 120) -> object:
        body = json.dumps(payload).encode() if payload is not None else None
        status, raw, _ = self.request(method, self.backend + path, body,
                                      "application/json" if body is not None else None, timeout)
        if status not in expect:
            raise Failure(f"{method} {path} → {status} (기대 {expect}): {raw.decode('utf-8', 'replace')[:300]}")
        return json.loads(raw) if raw else None


def silence_wav(seconds: float = 1.5, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(seconds * rate))
    return buf.getvalue()


def step(name: str):
    print(f"\n▶ {name}")
    return time.perf_counter()


def ok(message: str, started: float | None = None) -> None:
    suffix = f"  ({time.perf_counter() - started:.1f}초)" if started else ""
    print(f"  ✔ {message}{suffix}")


def check(condition: bool, message: str) -> None:
    if not condition:
        raise Failure(message)


def wav_seconds(data: bytes) -> float:
    with wave.open(io.BytesIO(data)) as w:
        return w.getnframes() / w.getframerate()


def run(args: argparse.Namespace) -> None:
    c = Client(args.backend, args.voice)

    t = step("헬스 체크")
    status, raw, _ = c.request("GET", c.voice + "/health", timeout=10)
    check(status == 200, f"음성 서비스 /health → {status}: {raw[:200]!r}")
    health = json.loads(raw)
    ok(f"음성 서비스 — 전사 {health['stt_device']}/{health['stt_model']}, 합성 {health['tts_device']}")
    status, raw, _ = c.request("GET", args.inference.rstrip("/") + "/health", timeout=10)
    check(status == 200, f"추론 서비스 /health → {status} (모델 로딩 중이면 잠시 뒤 다시)")
    ok("추론 서비스")
    status, _, _ = c.request("GET", c.backend + "/api/intensities", timeout=10)
    check(status in (200, 401), f"백엔드 → {status}")
    ok("백엔드", t)

    t = step("가입 · 로그인")
    login_id = "smoke_" + secrets.token_hex(4)
    password = "smoke-" + secrets.token_hex(8)
    c.api("POST", "/api/auth/signup", {"loginId": login_id, "password": password, "displayName": "통합점검"},
          expect=(200, 201))
    c.api("POST", "/api/auth/login", {"loginId": login_id, "password": password})
    me = c.api("GET", "/api/auth/me")
    ok(f"{me.get('loginId', login_id)} 로그인", t)

    cards = c.api("GET", "/api/cards")
    card = next((x for x in cards if x["cardId"] == args.card), None)
    check(card is not None, f"카드 {args.card}이(가) 없다. 있는 카드: {[x['cardId'] for x in cards]}")
    print(f"  카드 {card['cardId']}: {card['name']}")

    t = step("세션 시작")
    status, raw, _ = c.request("POST", c.backend + "/api/training-sessions",
                               json.dumps({"cardId": args.card, "intensity": args.intensity}).encode(),
                               "application/json", timeout=180)
    if status == 409:
        raise Failure("다른 훈련 세션이 진행 중이다(동시에 1세션). 브라우저에서 진행 중인 세션을 중단하고 다시 돌려라.")
    check(status in (200, 201), f"세션 시작 → {status}: {raw.decode('utf-8', 'replace')[:300]}")
    session = json.loads(raw)
    session_id = session["sessionId"]
    check(len(session.get("scenes") or []) >= 1, "장면 목록이 비었다")
    ok(f"세션 {session_id} · 장면 {len(session['scenes'])}개 · 최대 {session['hardTurnLimit']}턴", t)
    if session.get("openingLine"):
        check(bool(session.get("openingAudio")), "첫 마디 대사는 있는데 음성이 없다")
        audio = base64.b64decode(session["openingAudio"])
        ok(f"첫 마디: \"{session['openingLine']}\" (음성 {wav_seconds(audio):.1f}초)")

    ended = False
    try:
        t = step("무음 제출 → 안 들림")
        status, raw, _ = c.request("POST", f"{c.backend}/api/training-sessions/{session_id}/turns",
                                   silence_wav(), "audio/wav", timeout=180)
        check(status in (200, 201), f"무음 제출 → {status}: {raw.decode('utf-8', 'replace')[:300]}")
        unheard = json.loads(raw)
        check(unheard["kind"] == "UNHEARD", f"무음인데 kind={unheard['kind']}")
        check(unheard["turnNumber"] == 0, f"안 들림인데 턴이 소모됐다: {unheard['turnNumber']}")
        ok(f"UNHEARD · 턴 그대로 · \"{unheard['complainantLine']}\"", t)

        last_turn = 0
        for line in SCRIPTS.get(args.card, SCRIPTS[1])[: args.turns]:
            t = step(f"직원: {line}")
            status, speech, _ = c.request("POST", c.voice + "/synthesize",
                                          json.dumps({"text": line}).encode(), "application/json", timeout=120)
            check(status == 200, f"직원 대사 합성 → {status}")
            started = time.perf_counter()
            status, raw, _ = c.request("POST", f"{c.backend}/api/training-sessions/{session_id}/turns",
                                       speech, "audio/wav", timeout=300)
            took = time.perf_counter() - started
            check(status in (200, 201), f"턴 제출 → {status}: {raw.decode('utf-8', 'replace')[:300]}")
            turn = json.loads(raw)
            check(turn["kind"] == "TURN", f"말했는데 kind={turn['kind']} (전사가 비었나?)")
            check(bool(turn["complainantLine"]) and bool(turn["complainantAudio"]), "손님 대사나 음성이 없다")
            check(turn["judgement"] in ("PASSED", "NOT_YET", "OFF_TOPIC"), f"판정 값이 이상하다: {turn['judgement']}")
            last_turn = turn["turnNumber"]
            audio_s = wav_seconds(base64.b64decode(turn["complainantAudio"]))
            print(f"  전사   : {turn['userTranscript']}")
            print(f"  판정   : {turn['judgement']} — {turn['judgementReason']}"
                  # 장면을 넘겼으면 응답의 sceneOrder는 이미 다음 장면이다
                  + (f" (장면 {turn['sceneOrder'] - 1} 통과 → 장면 {turn['sceneOrder']})" if turn["sceneAdvanced"]
                     else f" (장면 {turn['sceneOrder']})"))
            print(f"  손님   : [{turn['complainantMood']}] {turn['complainantLine']} (음성 {audio_s:.1f}초)")
            score = turn.get("score") or {}
            print(f"  채점   : {score.get('status')}")
            ok(f"턴 {last_turn} 응답", started)
            if turn["calmed"]:
                ended = True
                ok("손님이 진정했다 — 세션 종료")
                break

        if last_turn:
            t = step(f"턴 {last_turn} 점수 조회")
            deadline = time.time() + args.score_wait
            while True:
                score = c.api("GET", f"/api/training-sessions/{session_id}/turns/{last_turn}/score")
                if score.get("status") != "PENDING" or time.time() > deadline:
                    break
                time.sleep(1)
            check(score.get("status") in ("SCORED", "FAILED"), f"점수가 {args.score_wait}초 안에 오지 않았다: {score}")
            ok(f"{score['status']} · 조언: {score.get('advice')}", t)
    finally:
        if not ended:
            c.api("POST", f"/api/training-sessions/{session_id}/abort", expect=(200, 204))
            ok("세션 중단(진정 전에 대본이 끝났다)")

    t = step("리포트")
    report = c.api("GET", f"/api/training-sessions/{session_id}/report")
    ok(f"종료 사유 {report['endReason']}", t)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--backend", default="http://localhost:8080")
    parser.add_argument("--voice", default="http://127.0.0.1:8000")
    parser.add_argument("--inference", default="http://127.0.0.1:8081")
    parser.add_argument("--card", type=int, default=1)
    parser.add_argument("--intensity", type=int, default=1, choices=(1, 2, 3))
    parser.add_argument("--turns", type=int, default=4, help="제출할 직원 대사 수(최대 4)")
    parser.add_argument("--score-wait", type=float, default=30)
    args = parser.parse_args()
    try:
        run(args)
    except Failure as e:
        print(f"\n✘ 실패: {e}")
        return 1
    print("\n모든 점검 통과")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
