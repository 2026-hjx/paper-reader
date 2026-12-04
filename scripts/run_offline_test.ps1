<#
  Phase 4 — 离线端到端演练（不经过 DSH，只用本机 Python / Ollama / Piper）

  用法：
      powershell -ExecutionPolicy Bypass -File .\run_offline_test.ps1
      powershell -ExecutionPolicy Bypass -File .\run_offline_test.ps1 -Paper "D:\papers\x.pdf"
      powershell -ExecutionPolicy Bypass -File .\run_offline_test.ps1 -NoTts

  断开 Wi-Fi 后运行；脚本会先探测外网是否真的不可达，再跑完整管线，
  最后统计非回环的已建立 TCP 连接作为旁证。
#>
param(
  [string]$Paper = "",
  [switch]$NoTts
)

$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
chcp 65001 > $null
try {
  $OutputEncoding = New-Object System.Text.UTF8Encoding $false
  [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
} catch { }

$ProjectRoot = Split-Path $PSScriptRoot -Parent
$LogDir = Join-Path $ProjectRoot "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Log = Join-Path $LogDir ("offline_{0}.log" -f (Get-Date -Format "yyyyMMdd_HHmmss"))

# 没指定论文时用仓库自带的样例，避免写死个人路径
if (-not $Paper) {
  $sample = Join-Path $ProjectRoot "samples\sample_paper_text.pdf"
  if (-not (Test-Path $sample)) { $sample = Join-Path $ProjectRoot "samples\sample_paper.docx" }
  $Paper = $sample
}
if (-not (Test-Path $Paper)) { Write-Host "[FAIL] 找不到论文：$Paper" -ForegroundColor Red; exit 1 }

function Say($msg, $color = "Gray") {
  Write-Host $msg -ForegroundColor $color
  Add-Content -Path $Log -Value $msg -Encoding UTF8
}
function Head($msg) {
  Write-Host ""
  Write-Host "=== $msg ===" -ForegroundColor Cyan
  Add-Content -Path $Log -Value "" -Encoding UTF8
  Add-Content -Path $Log -Value "=== $msg ===" -Encoding UTF8
}

Head "0. 找到 Node 运行时"
$node = $null
$nodeVer = $null

$candidates = @()
$cmd = Get-Command node -CommandType Application -ErrorAction SilentlyContinue
if ($cmd) { $candidates += @($cmd).Source }
$whereOut = & cmd /c "where node 2>nul"
if ($whereOut) { $candidates += $whereOut }
$runtimeRoot = Join-Path $env:USERPROFILE ".dsh\dsh-runtimes"
Get-ChildItem $runtimeRoot -Directory -ErrorAction SilentlyContinue |
  ForEach-Object { Join-Path $_.FullName "dependencies\node\bin\node.exe" } |
  Where-Object { Test-Path $_ } |
  ForEach-Object { $candidates += $_ }

foreach ($candidate in ($candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -Unique)) {
  $probe = & $candidate -v 2>$null
  if ($probe -match '^v\d+\.') {
    $node = $candidate
    $nodeVer = $probe.Trim()
    break
  }
}
if (-not $node) {
  Say "[FAIL] 找不到可用的 node.exe（PATH 与 %USERPROFILE%\.dsh\dsh-runtimes 都没有）" "Red"
  exit 1
}
Say "node: $node" "Green"
Say "版本: $nodeVer"

Head "1. 确认真的断网了"
$online = $false
try {
  $null = Invoke-WebRequest "https://www.baidu.com" -TimeoutSec 5 -UseBasicParsing -ErrorAction Stop
  $online = $true
} catch {
  $online = $false
}
if ($online) {
  Say "[WARN] 仍能访问互联网 —— 这次运行不能作为断网证据，请先关闭 Wi-Fi / 拔网线" "Yellow"
} else {
  Say "[ OK ] 外网不可达：断网演练前提成立" "Green"
}

Head "2. 跑完整本地管线"
$nodeArgs = @((Join-Path $PSScriptRoot "offline_e2e.mjs"), "--paper", $Paper)
if ($NoTts) { $nodeArgs += "--no-tts" }
& $node @nodeArgs 2>&1 | Tee-Object -FilePath $Log -Append
$pipelineExit = $LASTEXITCODE

Head "3. 断网旁证：非回环的已建立连接"
$established = Get-NetTCPConnection -State Established -ErrorAction SilentlyContinue |
  Where-Object { $_.RemoteAddress -notin @("127.0.0.1", "::1", "0.0.0.0", "::") }
if (-not $established) {
  Say "[ OK ] 没有任何非回环的已建立 TCP 连接" "Green"
} else {
  $rows = $established | ForEach-Object {
    $procName = (Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName
    "{0}:{1} <- {2} (pid {3})" -f $_.RemoteAddress, $_.RemotePort, $procName, $_.OwningProcess
  }
  $rows | ForEach-Object { Say "  $_" "Yellow" }
  $suspect = $established | ForEach-Object {
    (Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName
  } | Where-Object { $_ -in @("node", "ollama", "python", "piper") }
  if ($suspect) {
    Say "[WARN] 上面有本管线进程的连接（node/ollama/python/piper），请人工确认" "Yellow"
  } else {
    Say "[ OK ] 非回环连接不属于本管线的任何进程" "Green"
  }
}

Head "4. 产物"
$latestWav = Get-ChildItem "D:\paper-reader-audio" -Filter *.wav -ErrorAction SilentlyContinue |
  Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($latestWav) {
  Say ("音频: {0} ({1:N0} KB, {2})" -f $latestWav.FullName, ($latestWav.Length / 1KB), $latestWav.LastWriteTime) "Green"
} else {
  Say "没有找到 wav 产物" "Yellow"
}
Say "日志: $Log"

Head "5. 结论"
if ($pipelineExit -eq 0 -and -not $online) {
  Write-Host "OFFLINE DRILL: PASS — 断网状态下，解析 / 翻译 / 术语 / 摘要 / 朗读 全部完成" -ForegroundColor Green
  exit 0
}
if ($pipelineExit -eq 0 -and $online) {
  Write-Host "OFFLINE DRILL: INCONCLUSIVE — 管线通过，但运行期间仍有外网，请断网重跑" -ForegroundColor Yellow
  exit 2
}
Write-Host "OFFLINE DRILL: FAIL — 管线退出码 $pipelineExit，详见日志" -ForegroundColor Red
exit 1
