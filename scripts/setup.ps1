<#
    진상 멈춰 — 시연 준비 설치 스크립트 (이슈 #9)

    저장소를 받은 PC에서 이것 하나만 돌리면 start-all.ps1로 바로 띄울 수 있게 준비한다.
    이미 끝난 단계는 건너뛰므로 여러 번 돌려도 된다(-Force면 전부 다시 한다).

    하는 일
      1. 사양·도구 점검 — 모자라면 무엇이 모자란지와 설치 명령을 보여 주고, 아무것도 설치하지 않고 멈춘다
      2. 옆 저장소(backend · frontend) 클론
      3. 음성 서비스 가상환경과 의존성 설치(MeloTTS는 --no-deps — README "설치" 절)
      4. llama.cpp b11330 CUDA 빌드 · cudart 내려받아 풀기
      5. Qwen3.6-35B-A3B Q4_K_M(약 22GB) 내려받기 — 끊기면 이어받고, 크기·SHA-256을 허브 값과 맞춘다
      6. 음성 모델(whisper · MeloTTS) 미리 받기 — start-all.ps1은 오프라인 모드로 띄우므로 캐시가 있어야 한다
      7. 프론트 npm ci · 백엔드 빌드 · MySQL 이미지 받기

    사용:
        powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
        powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -Force   # 건너뛰지 않고 전부 다시

    필요한 사양(ADR-0009): NVIDIA GPU VRAM 8GB 이상, RAM 64GB 권장(32GB는 돌지만 턴당 10초 넘게 걸린다).
#>
param(
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # Invoke-WebRequest 진행 막대가 내려받기를 몇 배 느리게 만든다

# ── 고정값 ────────────────────────────────────────────────────────────────
# llama.cpp 빌드와 모델은 시연 장비에서 확인한 것 그대로 고정한다(README "추론 서비스" 절).
$LlamaBuild    = 'b11330'
$LlamaZip      = "llama-$LlamaBuild-bin-win-cuda-13.4-x64.zip"
$CudartZip     = 'cudart-llama-bin-win-cuda-13.4-x64.zip'
$LlamaBaseUrl  = "https://github.com/ggml-org/llama.cpp/releases/download/$LlamaBuild"
$ModelUrl      = 'https://huggingface.co/unsloth/Qwen3.6-35B-A3B-GGUF/resolve/main/Qwen3.6-35B-A3B-UD-Q4_K_M.gguf'
$ModelFileName = 'Qwen3.6-35B-A3B-Q4_K_M.gguf'                 # run-inference-service.ps1의 기본 이름
$ModelSize     = 22134528992                                    # 허브의 X-Linked-Size
$ModelSha256   = 'ac0e2c1189e055faa36eff361580e79c5bd6f8e76bffb4ce547f167d53e31a61'  # 허브의 X-Linked-ETag
$MinNode       = [version]'22.22.0'                             # @react-router/dev의 engines.node
$OrgUrl        = 'https://github.com/jinsang-stop'

# ── 경로 ──────────────────────────────────────────────────────────────────
$voiceRoot    = Split-Path -Parent $PSScriptRoot
$parentDir    = Split-Path -Parent $voiceRoot
$backendRoot  = Join-Path $parentDir 'jinsang-stop-backend'
$frontendRoot = Join-Path $parentDir 'jinsang-stop-frontend'
$venvPython   = Join-Path $voiceRoot '.venv\Scripts\python.exe'
$modelsDir    = Join-Path $voiceRoot 'models'
$modelPath    = Join-Path $modelsDir $ModelFileName
$llamaDir     = Join-Path $voiceRoot "tools\llama-$LlamaBuild"

# ── 출력 도우미 ───────────────────────────────────────────────────────────
$summary = New-Object System.Collections.ArrayList

# 단계 제목을 찍는다.
function Write-Step([string]$title) { Write-Output ''; Write-Output "=== $title ===" }

# 단계 결과를 찍고 마지막 요약에 남긴다.
function Add-Result([string]$step, [string]$status) {
    Write-Output "  → $status"
    [void]$summary.Add([pscustomobject]@{ 단계 = $step; 결과 = $status })
}

# 외부 프로그램을 돌리고 실패하면 멈춘다. PowerShell은 네이티브 명령의 종료 코드로 멈추지 않으므로 직접 본다.
# 윈도 PowerShell 5.1은 ErrorActionPreference가 Stop이면 외부 명령이 stderr에 경고만 써도 멈추므로
# (pip 알림, npm 경고 등) 이 안에서만 Continue로 내리고 종료 코드로 판단한다.
function Invoke-Native([string]$what, [scriptblock]$block) {
    $ErrorActionPreference = 'Continue'
    & $block
    if ($LASTEXITCODE -ne 0) { throw "$what 실패 (종료 코드 $LASTEXITCODE)" }
}

# 외부 명령이 성공하는지만 조용히 본다(출력·오류는 버린다). 실패해도 멈추지 않는다.
function Test-Native([scriptblock]$block) {
    $ErrorActionPreference = 'Continue'
    & $block *> $null
    return ($LASTEXITCODE -eq 0)
}

# 명령이 PATH에 있는지.
function Test-Command([string]$name) { return $null -ne (Get-Command $name -ErrorAction SilentlyContinue) }

# 파일의 SHA-256. 22GB는 1~2분 걸리므로 확인이 끝나면 크기·수정 시각과 함께 표시 파일에 남겨 다음 실행에서 건너뛴다.
function Test-ModelVerified {
    $stamp = "$modelPath.verified"
    if (-not (Test-Path $modelPath)) { return $false }
    $item = Get-Item $modelPath
    if ($item.Length -ne $ModelSize) { return $false }
    $expectedStamp = "$ModelSha256 $($item.Length) $($item.LastWriteTimeUtc.Ticks)"
    if ((-not $Force) -and (Test-Path $stamp) -and ((Get-Content $stamp -Raw).Trim() -eq $expectedStamp)) { return $true }
    # 함수 안에서 Write-Output을 쓰면 반환값에 섞여 결과가 늘 참이 되므로 안내는 Write-Host로 찍는다.
    Write-Host "  SHA-256 확인 중(1~2분)..."
    $actual = (Get-FileHash -Algorithm SHA256 $modelPath).Hash.ToLowerInvariant()
    if ($actual -ne $ModelSha256) {
        Write-Host "  SHA-256 불일치: $actual"
        return $false
    }
    Set-Content -Path $stamp -Value $expectedStamp -Encoding ascii
    return $true
}

Write-Output '진상 멈춰 - 시연 준비 설치'
Write-Output "  음성 저장소 : $voiceRoot"
Write-Output "  옆 저장소   : $parentDir"

# ══ 1. 사양·도구 점검 ═════════════════════════════════════════════════════
Write-Step '1. 사양·도구 점검'
$problems = New-Object System.Collections.ArrayList   # 있으면 설치 전에 멈춘다
$installs = New-Object System.Collections.ArrayList   # 안내할 winget 명령

# GPU — 전사와 추론 서비스가 CUDA를 쓴다. NVIDIA가 아니면 손님 대사 생성이 돌지 않는다.
if (Test-Command 'nvidia-smi') {
    $gpu = (& nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits | Select-Object -First 1)
    $gpuName, $gpuMiB = $gpu -split ',\s*'
    Write-Output "  GPU    : $gpuName ($gpuMiB MiB)"
    if ([int]$gpuMiB -lt 7800) { [void]$problems.Add("GPU VRAM이 8GB보다 작다($gpuMiB MiB) - 추론 서비스가 올라가지 않는다") }
} else {
    [void]$problems.Add('NVIDIA GPU(nvidia-smi)를 찾지 못했다 - 이 PC에서는 손님 대사 생성(추론 서비스)이 돌지 않는다')
}

# RAM — 모델 22GB를 mmap으로 올린다. 32GB에서는 페이징으로 턴이 10~15초까지 늘어난다(2026-12-16 실측).
$ramGB = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)
Write-Output "  RAM    : $ramGB GB"
if ($ramGB -lt 30) { [void]$problems.Add("RAM이 $ramGB GB다 - 32GB 이상이어야 한다(64GB 권장)") }
elseif ($ramGB -lt 60) { Write-Output "  [주의] RAM 64GB 권장 - 이 PC에서는 손님 응답이 턴당 10초 넘게 걸릴 수 있다. 시연 전에 다른 프로그램을 끈다." }

# 디스크 — 모델 22GB + 압축 파일 · 의존성 여유.
$needGB = 8
if (-not (Test-Path $modelPath)) { $needGB += 22 }
$drive = (Get-Item $voiceRoot).PSDrive
$freeGB = [math]::Round($drive.Free / 1GB, 1)
Write-Output "  디스크 : $($drive.Name): 여유 $freeGB GB (필요 약 $needGB GB)"
if ($freeGB -lt $needGB) { [void]$problems.Add("디스크 여유가 $freeGB GB다 - 약 $needGB GB가 필요하다") }

# Git — 옆 저장소 클론과 MeloTTS 설치에 쓴다.
if (Test-Command 'git') { Write-Output "  Git    : $((& git --version) -replace 'git version ', '')" }
else { [void]$problems.Add('Git이 없다'); [void]$installs.Add('winget install -e --id Git.Git') }

# Python 3.13 — 음성 서비스 의존성이 3.13 기준으로 고정돼 있다(README "요구 사항").
$python313 = $null
if (Test-Command 'py') {
    if (Test-Native { py -3.13 -c "import sys" }) { $python313 = @('py', '-3.13') }
}
if ((-not $python313) -and (Test-Command 'python')) {
    $pyVer = (cmd /c "python -c `"import sys; print(*sys.version_info[:2], sep='.')`" 2>nul")
    if ($pyVer -eq '3.13') { $python313 = @('python') }
}
if ($python313) { Write-Output "  Python : 3.13 ($($python313 -join ' '))" }
else { [void]$problems.Add('Python 3.13이 없다'); [void]$installs.Add('winget install -e --id Python.Python.3.13') }

# Node — 프론트 개발 서버.
if (Test-Command 'node') {
    $nodeVer = [version]((& node -v).TrimStart('v'))
    Write-Output "  Node   : $nodeVer"
    if ($nodeVer -lt $MinNode) { [void]$problems.Add("Node $nodeVer 은 낮다 - $MinNode 이상이 필요하다"); [void]$installs.Add('winget upgrade -e --id OpenJS.NodeJS.LTS') }
} else { [void]$problems.Add('Node.js가 없다'); [void]$installs.Add('winget install -e --id OpenJS.NodeJS.LTS') }

# JDK 21 — 백엔드 툴체인이 Java 21이다(build.gradle).
if (Test-Command 'java') {
    $javaLine = (cmd /c 'java -version 2>&1' | Select-Object -First 1)
    Write-Output "  Java   : $javaLine"
    if ($javaLine -notmatch 'version "21') { [void]$problems.Add("JDK 21이 아니다: $javaLine"); [void]$installs.Add('winget install -e --id EclipseAdoptium.Temurin.21.JDK') }
} else { [void]$problems.Add('JDK 21이 없다'); [void]$installs.Add('winget install -e --id EclipseAdoptium.Temurin.21.JDK') }

# Docker — MySQL 컨테이너. 엔진이 꺼져 있는 것은 문제가 아니다(이미지 받기만 건너뛴다).
if (Test-Command 'docker') { Write-Output "  Docker : $((& docker --version) -replace 'Docker version ', '')" }
else { [void]$problems.Add('Docker Desktop이 없다'); [void]$installs.Add('winget install -e --id Docker.DockerDesktop') }

if ($problems.Count -gt 0) {
    Write-Output ''
    Write-Output '✘ 아래가 모자라서 설치를 시작하지 않았다:'
    $problems | ForEach-Object { Write-Output "   - $_" }
    if ($installs.Count -gt 0) {
        Write-Output ''
        Write-Output '  설치 명령(PowerShell에서 하나씩 실행한 뒤 새 창에서 이 스크립트를 다시 돌린다):'
        $installs | Select-Object -Unique | ForEach-Object { Write-Output "   $_" }
    }
    exit 1
}
Add-Result '사양·도구 점검' '통과'

# ══ 2. 옆 저장소 ═════════════════════════════════════════════════════════
Write-Step '2. 옆 저장소 (backend · frontend)'
$cloned = @()
foreach ($repo in @(@{ Name = 'jinsang-stop-backend'; Path = $backendRoot }, @{ Name = 'jinsang-stop-frontend'; Path = $frontendRoot })) {
    if (Test-Path (Join-Path $repo.Path '.git')) { Write-Output "  있음: $($repo.Name)"; continue }
    Write-Output "  클론: $($repo.Name)"
    Invoke-Native "$($repo.Name) 클론" { git clone -q "$OrgUrl/$($repo.Name).git" $repo.Path }
    $cloned += $repo.Name
}
if ($cloned.Count -gt 0) { Add-Result '옆 저장소' ('클론함 - ' + ($cloned -join ', ')) } else { Add-Result '옆 저장소' '건너뜀(이미 있음)' }

# ══ 3. 음성 서비스 가상환경 ══════════════════════════════════════════════
Write-Step '3. 음성 서비스 가상환경'
# requirements.txt가 바뀌었을 때만 다시 설치하도록 해시를 남긴다.
$reqHash = (Get-FileHash -Algorithm SHA256 (Join-Path $voiceRoot 'requirements.txt')).Hash
$venvStamp = Join-Path $voiceRoot '.venv\.setup-requirements'
$venvOk = (Test-Path $venvPython) -and (Test-Path $venvStamp) -and ((Get-Content $venvStamp -Raw).Trim() -eq $reqHash)
if ($venvOk -and -not $Force) {
    # 해시가 맞아도 MeloTTS가 실제로 import 되는지는 따로 본다(--no-deps 설치라 빠지기 쉽다).
    $venvOk = Test-Native { & $venvPython -c "import melo, faster_whisper, fastapi" }
}
if ($venvOk -and -not $Force) {
    Add-Result '음성 서비스 가상환경' '건너뜀(설치돼 있음)'
} else {
    if (-not (Test-Path $venvPython)) {
        Write-Output '  가상환경 만들기'
        $pyExe = $python313[0]; $pyArgs = @($python313 | Select-Object -Skip 1) + @('-m', 'venv', (Join-Path $voiceRoot '.venv'))
        Invoke-Native '가상환경 만들기' { & $pyExe @pyArgs }
    }
    Write-Output '  pip install -r requirements.txt (처음이면 몇 분 걸린다)'
    Invoke-Native 'pip 업그레이드' { & $venvPython -m pip install -q --upgrade pip }
    Invoke-Native '의존성 설치' { & $venvPython -m pip install -q -r (Join-Path $voiceRoot 'requirements.txt') }
    # MeloTTS는 오래된 버전을 못박아 두어서 --no-deps로 코드만 받는다(README "설치" 절).
    Write-Output '  MeloTTS 설치(--no-deps)'
    Invoke-Native 'MeloTTS 설치' { & $venvPython -m pip install -q --no-deps 'git+https://github.com/myshell-ai/MeloTTS.git' }
    Invoke-Native 'import 확인' { & $venvPython -c "import melo, faster_whisper, fastapi" }
    Set-Content -Path $venvStamp -Value $reqHash -Encoding ascii
    Add-Result '음성 서비스 가상환경' '설치함'
}

# ══ 4. llama.cpp ═════════════════════════════════════════════════════════
Write-Step "4. llama.cpp $LlamaBuild (CUDA)"
$llamaExe = Join-Path $llamaDir 'llama-server.exe'
$cudartDll = Join-Path $llamaDir 'cudart64_13.dll'
if ((Test-Path $llamaExe) -and (Test-Path $cudartDll) -and -not $Force) {
    Add-Result 'llama.cpp' '건너뜀(이미 있음)'
} else {
    $dl = Join-Path $voiceRoot 'tools\_download'
    New-Item -ItemType Directory -Force $dl, $llamaDir | Out-Null
    foreach ($zip in @($LlamaZip, $CudartZip)) {
        Write-Output "  내려받기: $zip"
        Invoke-Native "$zip 내려받기" { curl.exe -fL --retry 5 -s -o (Join-Path $dl $zip) "$LlamaBaseUrl/$zip" }
        Expand-Archive -Force -Path (Join-Path $dl $zip) -DestinationPath $llamaDir
    }
    Remove-Item -Recurse -Force $dl
    Add-Result 'llama.cpp' '설치함'
}
# GPU를 실제로 잡는지 본다. 못 잡으면 CPU로 돌아 턴이 매우 느려진다.
# llama-server는 장치 목록을 stderr에도 쓰므로 cmd로 합쳐 받는다(5.1에서 stderr가 오류로 멈추지 않게).
$devices = (cmd /c "`"$llamaExe`" --list-devices 2>&1" | Out-String)
if ($devices -match 'CUDA0') { Write-Output "  GPU 인식: $((($devices -split "`n") | Where-Object { $_ -match 'CUDA0' }).Trim())" }
else { Write-Output '  [주의] llama-server가 CUDA 장치를 찾지 못했다 - NVIDIA 드라이버를 최신으로 올린다.'; Write-Output $devices }

# ══ 5. 추론 모델 ═════════════════════════════════════════════════════════
Write-Step '5. 추론 모델 (Qwen3.6-35B-A3B Q4_K_M, 약 22GB)'
New-Item -ItemType Directory -Force $modelsDir | Out-Null
if (Test-ModelVerified) {
    Add-Result '추론 모델' '건너뜀(크기·SHA-256 확인됨)'
} else {
    # 크기가 넘치거나 해시가 틀린 파일은 이어받을 수 없으므로 지우고 처음부터 받는다.
    if ((Test-Path $modelPath) -and ((Get-Item $modelPath).Length -ge $ModelSize)) { Remove-Item -Force $modelPath }
    Write-Output '  내려받기(끊기면 이 스크립트를 다시 돌리면 이어받는다)'
    Invoke-Native '모델 내려받기' { curl.exe -fL --retry 10 --retry-delay 5 -C - -o $modelPath $ModelUrl }
    if (-not (Test-ModelVerified)) { throw '모델 파일의 크기나 SHA-256이 허브 값과 다르다 - 스크립트를 다시 돌린다.' }
    Add-Result '추론 모델' '내려받음(크기·SHA-256 확인됨)'
}

# ══ 6. 음성 모델 ═════════════════════════════════════════════════════════
Write-Step '6. 음성 모델 (whisper · MeloTTS)'
# start-all.ps1은 음성 서비스를 HF_HUB_OFFLINE=1로 띄운다. 캐시가 없으면 첫 실행이 실패하므로
# 여기서 온라인으로 한 번 띄워 /health가 200이 될 때까지(= 모델을 다 받고 올릴 때까지) 기다린다.
$voiceStamp = Join-Path $modelsDir '.voice-models-ready'
if ((Test-Path $voiceStamp) -and -not $Force) {
    Add-Result '음성 모델' '건너뜀(받아 둔 적 있음)'
} else {
    $warmPort = 8019   # 이미 떠 있는 음성 서비스(8000)와 부딪히지 않도록 다른 포트를 쓴다
    $log = Join-Path $env:TEMP 'jinsangstop-voice-warmup.log'
    $env:JINSANGSTOP_VOICE_PORT = "$warmPort"
    Remove-Item Env:HF_HUB_OFFLINE -ErrorAction SilentlyContinue
    $proc = Start-Process -FilePath $venvPython -ArgumentList @('-m', 'app.main') -WorkingDirectory $voiceRoot `
        -RedirectStandardError $log -RedirectStandardOutput "$log.out" -PassThru -WindowStyle Hidden
    Remove-Item Env:JINSANGSTOP_VOICE_PORT
    Write-Output "  음성 서비스를 잠시 띄워 모델을 받는다(처음이면 몇 분, 로그: $log)"
    $ready = $false
    $deadline = (Get-Date).AddMinutes(15)
    while ((Get-Date) -lt $deadline -and -not $proc.HasExited) {
        try {
            $res = Invoke-WebRequest -Uri "http://127.0.0.1:$warmPort/health" -UseBasicParsing -TimeoutSec 3
            if ($res.StatusCode -eq 200) { $ready = $true; break }
        } catch { }
        Start-Sleep -Seconds 3
    }
    if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force }
    if (-not $ready) { throw "음성 서비스가 준비되지 않았다 - $log 를 본다." }
    Set-Content -Path $voiceStamp -Value (Get-Date -Format o) -Encoding ascii
    Add-Result '음성 모델' '받음(헬스 체크 200 확인)'
}

# ══ 7. 프론트 · 백엔드 · MySQL ═══════════════════════════════════════════
Write-Step '7. 프론트 의존성'
$nodeModulesLock = Join-Path $frontendRoot 'node_modules\.package-lock.json'
$pkgLock = Join-Path $frontendRoot 'package-lock.json'
if ((Test-Path $nodeModulesLock) -and ((Get-Item $nodeModulesLock).LastWriteTime -ge (Get-Item $pkgLock).LastWriteTime) -and -not $Force) {
    Add-Result '프론트 의존성' '건너뜀(설치돼 있음)'
} else {
    Push-Location $frontendRoot
    try { Invoke-Native 'npm ci' { npm ci --no-audit --no-fund } } finally { Pop-Location }
    Add-Result '프론트 의존성' '설치함'
}

Write-Step '8. 백엔드 빌드'
$jar = Get-ChildItem (Join-Path $backendRoot 'build\libs') -Filter '*-SNAPSHOT.jar' -ErrorAction SilentlyContinue | Where-Object { $_.Name -notlike '*-plain.jar' }
if ($jar -and -not $Force) {
    Add-Result '백엔드 빌드' '건너뜀(빌드돼 있음)'
} else {
    # start-all.ps1은 bootRun으로 띄우지만, 의존성 내려받기를 여기서 미리 끝내 둔다.
    Push-Location $backendRoot
    try { Invoke-Native '백엔드 빌드' { .\gradlew.bat build -x test --console=plain -q } } finally { Pop-Location }
    Add-Result '백엔드 빌드' '빌드함'
}

Write-Step '9. MySQL 이미지'
if (-not (Test-Native { docker info })) {
    Add-Result 'MySQL 이미지' '건너뜀 - Docker Desktop이 꺼져 있다(start-all.ps1 전에 켠다)'
} else {
    if ((Test-Native { docker image inspect mysql:8.4 }) -and -not $Force) { Add-Result 'MySQL 이미지' '건너뜀(받아 둠)' }
    else { Invoke-Native 'MySQL 이미지 받기' { docker pull -q mysql:8.4 }; Add-Result 'MySQL 이미지' '받음' }
}

# ══ 끝 ═══════════════════════════════════════════════════════════════════
Write-Output ''
Write-Output '=== 요약 ==='
$summary | Format-Table -AutoSize | Out-String | Write-Output
Write-Output '준비 끝. 다음 순서로 띄운다:'
Write-Output '  1) Docker Desktop을 켠다'
Write-Output '  2) powershell -ExecutionPolicy Bypass -File scripts\start-all.ps1 -Demo -Smoke'
Write-Output '     (시연 계정 demo / demo-pass-1234, 브라우저는 http://localhost:5173)'
Write-Output ''
Write-Output '처음 한 번은 NVIDIA 제어판에서 CUDA 시스템 메모리 폴백을 끈다(README "시연 장비 실측" 절):'
Write-Output '  3D 설정 관리 → 전역 설정 → CUDA - 시스템 메모리 대체 정책 → 시스템 메모리 비대체 선호 → 적용'
