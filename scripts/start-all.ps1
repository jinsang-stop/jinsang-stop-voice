<#
    진상 멈춰 — 로컬 통합 실행 (MySQL · 추론 · 음성 · 백엔드 · 프론트)

    다섯 개를 각자 창으로 띄우고 헬스 체크가 모두 통과할 때까지 기다린 뒤 브라우저를 연다.
    음성 서비스 → (Docker 켜기만) → 추론 → 프론트 → (Docker 대기) MySQL → 백엔드 순으로 띄워 Docker 기동 시간과 겹친다.
    세 저장소는 나란히 클론돼 있어야 한다:
        Desktop\jinsang-stop-backend · jinsang-stop-frontend · jinsang-stop-voice

    사용:
        powershell -ExecutionPolicy Bypass -File scripts\start-all.ps1
        powershell -ExecutionPolicy Bypass -File scripts\start-all.ps1 -Smoke      # 다 뜨면 통합 점검까지
        powershell -ExecutionPolicy Bypass -File scripts\start-all.ps1 -Demo       # 시연 모드(아래)

    시연 모드(-Demo)
    - 훈련을 짧게: 장면 2개(첫 장면 + 마무리 장면), 최대 6턴. -DemoScenes·-DemoTurns로 바꾼다.
    - 시연 계정(demo / demo-pass-1234)과 지난 2주치 연습 기록(성공·실패 섞임)을 넣는다. 계정이 있으면 건너뛴다.
    - 이미 떠 있는 백엔드에는 적용되지 않는다 — 백엔드 창을 닫고 다시 실행한다.

    끄기: 각 창에서 Ctrl+C. MySQL 컨테이너는 `docker compose -f ..\jinsang-stop-backend\compose.yaml stop`.

    주의
    - Docker Desktop이 꺼져 있으면 켠다(3분 안에 안 뜨면 멈춘다).
    - 3306을 다른 MySQL·MariaDB가 쓰고 있으면 컨테이너를 3307로 열고 백엔드 DB_URL도 3307로 준다.
    - 추론 서비스는 VRAM을 크게 쓴다. 캐릭터 이미지 생성(SDXL)과 동시에 돌리지 않는다.
    - 브라우저는 반드시 http://localhost:5173 으로 연다(쿠키·CORS 기준 주소). 다 뜨면 스크립트가 직접 연다(-NoBrowser로 끔).
#>
param(
    [switch]$Smoke,
    [switch]$SkipInference,
    [switch]$Demo,
    [switch]$NoBrowser,
    [int]$DemoScenes = 2,
    [int]$DemoTurns = 6,
    [int]$TimeoutSeconds = 600
)

$ErrorActionPreference = 'Stop'
$voiceRoot    = Split-Path -Parent $PSScriptRoot
$desktop      = Split-Path -Parent $voiceRoot
$backendRoot  = Join-Path $desktop 'jinsang-stop-backend'
$frontendRoot = Join-Path $desktop 'jinsang-stop-frontend'

foreach ($dir in @($backendRoot, $frontendRoot)) {
    if (-not (Test-Path $dir)) { Write-Error "저장소가 없다: $dir — 세 저장소를 나란히 클론해라."; exit 1 }
}

function Test-Port([int]$port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try { $client.Connect('127.0.0.1', $port); return $true } catch { return $false } finally { $client.Dispose() }
}

function Test-Http([string]$url) {
    try {
        $res = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3
        return $res.StatusCode -ge 200 -and $res.StatusCode -lt 500
    } catch [System.Net.WebException] {
        # 401 같은 응답도 "떠 있다"로 본다
        return $null -ne $_.Exception.Response -and [int]$_.Exception.Response.StatusCode -lt 500
    } catch { return $false }
}

function Start-Window([string]$title, [string]$workDir, [string]$command) {
    $script = "`$Host.UI.RawUI.WindowTitle = '$title'; Set-Location '$workDir'; $command"
    Start-Process powershell -ArgumentList @('-NoExit', '-ExecutionPolicy', 'Bypass', '-Command', $script) | Out-Null
    Write-Output "  ↗ $title 창을 띄웠다"
}

# Docker 엔진이 응답하는지. 윈도 PowerShell 5.1은 Stop일 때 외부 명령의 stderr만으로도 멈추므로 여기서만 Continue로 내린다.
function Test-DockerEngine {
    $ErrorActionPreference = 'Continue'
    docker info *> $null
    return ($LASTEXITCODE -eq 0)
}

# Docker Desktop이 꺼져 있으면 켠다. 비정상 종료(전원·강제 종료) 뒤에는 %LOCALAPPDATA%\Docker\run에
# 소켓 파일(sailor-ingest.sock 등)이 남아 다음 기동이 "rename ... The file cannot be accessed by the system"으로
# 죽는다(2026-12 확인). Docker Desktop이 돌고 있지 않을 때만 그 파일들을 지우고 띄운다.
# 기다리지 않고 켜기만 한다 — Docker가 뜨는 동안 DB가 필요 없는 서비스를 먼저 띄우기 위해서다(이슈 #11).
function Request-DockerEngine {
    if (Test-DockerEngine) { return }
    $desktopExe = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
    if (-not (Test-Path $desktopExe)) { return }
    if (-not (Get-Process 'Docker Desktop' -ErrorAction SilentlyContinue)) {
        $runDir = Join-Path $env:LOCALAPPDATA 'Docker\run'
        Get-ChildItem -Force $runDir -Include '*.sock', '*.sock.stale' -Recurse -ErrorAction SilentlyContinue |
            ForEach-Object { Remove-Item -Force $_.FullName -ErrorAction SilentlyContinue; Write-Output "  남은 소켓 파일 정리: $($_.Name)" }
        Write-Output "  Docker Desktop을 켠다 — 뜨는 동안 다른 서비스를 먼저 띄운다"
        Start-Process $desktopExe
    }
}

# Docker 엔진이 응답할 때까지 최대 3분 기다린다.
function Wait-DockerEngine {
    $deadline = (Get-Date).AddMinutes(3)
    while ((Get-Date) -lt $deadline) {
        if (Test-DockerEngine) { return $true }
        Start-Sleep -Seconds 5
    }
    return $false
}

# 기동 순서(이슈 #11): 가장 오래 걸리는 음성 서비스(모델 로딩 약 40초)를 맨 먼저 띄우고, Docker는 켜기만 해 둔 채
# DB가 필요 없는 추론 · 프론트를 띄운 뒤에 Docker를 기다려 MySQL → 백엔드 순으로 띄운다.
# 예전에는 Docker가 뜰 때까지 모두 기다려서 Docker가 꺼진 PC에서 그 시간만큼 통째로 늦어졌다.
Write-Output "=== 1. 음성 서비스 (8000) ==="
if (Test-Http 'http://127.0.0.1:8000/health') { Write-Output "  이미 떠 있다" }
else { Start-Window '진상멈춰 음성 8000' $voiceRoot "`$env:HF_HUB_OFFLINE='1'; & .\.venv\Scripts\python.exe -m app.main" }

Write-Output "=== 2. Docker ==="
Request-DockerEngine

Write-Output "=== 3. 추론 서비스 (8081) ==="
if ($SkipInference) { Write-Output "  건너뜀(-SkipInference)" }
elseif (Test-Http 'http://127.0.0.1:8081/health') { Write-Output "  이미 떠 있다" }
else { Start-Window '진상멈춰 추론 8081' $voiceRoot '& .\scripts\run-inference-service.ps1' }

Write-Output "=== 4. 프론트 (5173) ==="
if (Test-Port 5173) { Write-Output "  이미 떠 있다" }
else { Start-Window '진상멈춰 프론트 5173' $frontendRoot "`$env:VITE_USE_MOCK_API='false'; npm run dev -- --port 5173 --strictPort" }

Write-Output "=== 5. MySQL ==="
if (-not (Wait-DockerEngine)) { Write-Error "Docker 엔진이 뜨지 않았다. Docker Desktop을 직접 켜고 오류 창이 있으면 내용을 확인한 뒤 다시 실행해라."; exit 1 }
$composeArgs = @('compose', '-f', (Join-Path $backendRoot 'compose.yaml'))
$dbPort = 3306
$running = (docker ps --filter 'name=jinsangstop-mysql' --format '{{.Ports}}')
if ($running -match '0\.0\.0\.0:(\d+)') {
    $dbPort = [int]$Matches[1]
    Write-Output "  이미 떠 있다 — 포트 $dbPort"
} else {
    if (Test-Port 3306) {
        Write-Output "  3306을 다른 DB가 쓰고 있다 → 컨테이너를 3307로 연다"
        $composeArgs += @('-f', (Join-Path $PSScriptRoot 'compose.mysql-3307.yaml'))
        $dbPort = 3307
    }
    & docker @composeArgs up -d
    if ($LASTEXITCODE -ne 0) { Write-Error "MySQL 컨테이너를 띄우지 못했다."; exit 1 }
}
$dbUrl = "jdbc:mysql://127.0.0.1:$dbPort/jinsangstop?serverTimezone=Asia/Seoul&characterEncoding=UTF-8"

Write-Output "=== 6. 백엔드 (8080) ==="
if (Test-Port 8080) { Write-Output "  이미 떠 있다" }
else {
    $backendEnv = "`$env:DB_URL='$dbUrl'; "
    if ($Demo) {
        $backendEnv += "`$env:DEMO_SEED_ENABLED='true'; `$env:TRAINING_MAX_SCENES='$DemoScenes'; `$env:TRAINING_MAX_TURNS='$DemoTurns'; "
        # `$DemoScenes개`로 쓰면 PowerShell이 한글까지 변수 이름으로 삼켜 빈 값이 찍히므로 중괄호로 끊는다.
        Write-Output "  시연 모드 — 장면 ${DemoScenes}개 · 최대 ${DemoTurns}턴 · 시연 계정 demo / demo-pass-1234"
    }
    # RAM이 64GB보다 작으면 22GB 모델이 다 올라가지 못해 페이징으로 한 턴의 대사 생성이 60초(기본 대기)를 넘길 수 있다.
    # RAM 32GB PC 실측(2026-12-16): 기본값이면 첫 직원 턴이 503, 300초로 늘리면 턴당 10~15초로 끝까지 통과.
    $ramGB = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB)
    if ($ramGB -lt 60 -and -not $env:INFERENCE_COMPLETION_TIMEOUT) {
        $backendEnv += "`$env:INFERENCE_COMPLETION_TIMEOUT='300s'; "
        Write-Output "  RAM ${ramGB}GB — 64GB보다 작아 대사 생성이 느리다. 백엔드의 추론 대기 시간을 300초로 늘린다(턴당 10초 넘게 걸릴 수 있다)."
    }
    Start-Window '진상멈춰 백엔드 8080' $backendRoot "$backendEnv.\gradlew.bat bootRun"
}

Write-Output ""
Write-Output "=== 헬스 체크 대기 (최대 ${TimeoutSeconds}초 — 모델 로딩이 오래 걸린다) ==="
$checks = [ordered]@{
    '음성 서비스' = 'http://127.0.0.1:8000/health'
    '백엔드'     = 'http://localhost:8080/api/intensities'
    '프론트'     = 'http://localhost:5173/login'
}
if (-not $SkipInference) { $checks.Insert(0, '추론 서비스', 'http://127.0.0.1:8081/health') }
$started = Get-Date
$deadline = $started.AddSeconds($TimeoutSeconds)
$lastNotice = $started
$pending = [System.Collections.ArrayList]@($checks.Keys)
while ($pending.Count -gt 0 -and (Get-Date) -lt $deadline) {
    foreach ($name in @($pending)) {
        if (Test-Http $checks[$name]) { Write-Output "  ✔ $name"; $pending.Remove($name) }
    }
    if ($pending.Count -gt 0) {
        # 멈춘 것처럼 보이지 않도록 15초마다 무엇을 기다리는지 찍는다.
        if (((Get-Date) - $lastNotice).TotalSeconds -ge 15) {
            $waited = [int]((Get-Date) - $started).TotalSeconds
            Write-Output ("  … ${waited}초째 기다리는 중: " + ($pending -join ', '))
            $lastNotice = Get-Date
        }
        Start-Sleep -Seconds 2
    }
}
if ($pending.Count -gt 0) {
    Write-Error ("시간 안에 뜨지 않았다: " + ($pending -join ', ') + " — 해당 창의 로그를 봐라.")
    exit 1
}

Write-Output ""
Write-Output "모두 떴다 → http://localhost:5173"

# -Smoke는 통합 점검이자 예열이다. 기동 직후 첫 턴은 추론 모델이 아직 메모리에 다 올라오지 않아 매우 느리다
# (RAM 32GB PC 실측 2026-12-17: 기동 직후 첫 턴 47.5초 → 같은 세션 다음 턴들 7.5~9.0초). 점검이 훈련을 한 판 끝까지 돌려
# 모델을 데워 두므로, 시연은 그 뒤에 시작한다(start-demo.cmd가 -Smoke를 붙이는 이유).
if ($Smoke) {
    Write-Output ""
    Write-Output "=== 통합 점검 · 예열 (훈련 한 판을 끝까지 돌린다) ==="
    & (Join-Path $voiceRoot '.venv\Scripts\python.exe') (Join-Path $PSScriptRoot 'integration_smoke.py')
    $smokeExit = $LASTEXITCODE
    if ($smokeExit -ne 0) {
        Write-Output ""
        Write-Output "✘ 통합 점검이 실패해 브라우저를 열지 않았다 — 위 메시지와 각 서비스 창의 로그를 본다."
        exit $smokeExit
    }
}

# 다 뜨기 전에 브라우저를 열어 "안 열린다"로 헷갈리지 않도록, 준비(와 예열)가 끝난 뒤 기본 브라우저로 직접 연다(이슈 #11).
# 쿠키·CORS 기준 주소가 localhost라서 127.0.0.1이 아니라 localhost로 연다.
if (-not $NoBrowser) {
    Write-Output ""
    Write-Output "시연 준비 끝 — 브라우저를 연다(끄려면 -NoBrowser)"
    Start-Process 'http://localhost:5173/login'
}
if ($Smoke) { exit 0 }
