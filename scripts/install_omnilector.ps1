<#
  paper-reader / Phase 0 installer
  在【普通 PowerShell 窗口】里执行（不要在 DSH 会话内执行）：
      powershell -ExecutionPolicy Bypass -File .\install_omnilector.ps1

  作用：建项目 venv -> 装 omnilector[office,layout] -> 下载中文离线 OCR 模型 -> 自检
  日志：paper-reader\logs\install_<时间戳>.log
#>
param(
  [string]$ProjectRoot = (Split-Path $PSScriptRoot -Parent),
  [string]$Python = $(if ($env:PAPER_READER_PYTHON) { $env:PAPER_READER_PYTHON } else { "D:\python\python.exe" }),
  [string]$Extras = "omnilector[office,layout]"
)

$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"

$logDir = Join-Path $ProjectRoot "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir ("install_{0}.log" -f (Get-Date -Format "yyyyMMdd_HHmmss"))
$script:fail = 0

function Say($msg, $color = "Gray") {
  $line = "[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $msg
  Write-Host $line -ForegroundColor $color
  Add-Content -Path $log -Value $line -Encoding UTF8
}
function Step($n, $msg) {
  Write-Host ""
  Write-Host "=== [$n] $msg ===" -ForegroundColor Cyan
  Add-Content -Path $log -Value "=== [$n] $msg ===" -Encoding UTF8
}
function Fail($msg) { Say "[FAIL] $msg" "Red"; $script:fail++ }

Say "project root : $ProjectRoot"
Say "python       : $Python"
Say "log file     : $log"

Step 1 "检查基础 Python"
if (-not (Test-Path $Python)) { Fail "找不到 $Python，请用 -Python 指定解释器"; exit 1 }
$pv = (& $Python -c "import sys;print('.'.join(map(str,sys.version_info[:3])))") 2>&1
Say "python version: $pv" "Green"
if (-not (Test-Path (Join-Path $ProjectRoot ".venv\Scripts\python.exe"))) {
  Step 2 "创建 venv：$ProjectRoot\.venv"
  & $Python -m venv (Join-Path $ProjectRoot ".venv") 2>&1 | Tee-Object -Append $log
  if (Test-Path (Join-Path $ProjectRoot ".venv\Scripts\python.exe")) { Say "venv 创建成功" "Green" } else { Fail "venv 创建失败"; exit 1 }
} else {
  Step 2 "venv 已存在，跳过创建"
}

$venvPy = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

Step 3 "升级 pip / setuptools / wheel"
& $venvPy -m pip install --upgrade pip setuptools wheel 2>&1 | Tee-Object -Append $log | Select-Object -Last 5

Step 4 "安装 $Extras（首次会下载约 200-400 MB 依赖）"
& $venvPy -m pip install $Extras 2>&1 | Tee-Object -Append $log | Select-Object -Last 15
if ($LASTEXITCODE -ne 0) {
  Say "带 layout 的安装失败，退回到 omnilector[office]（保留 OCR，仅缺版面/表格增强）" "Yellow"
  & $venvPy -m pip install "omnilector[office]" 2>&1 | Tee-Object -Append $log | Select-Object -Last 15
  if ($LASTEXITCODE -ne 0) { Fail "omnilector 安装失败，见 $log"; exit 1 }
}

Step 5 "依赖一致性检查"
& $venvPy -m pip check 2>&1 | Tee-Object -Append $log | Select-Object -Last 10

Step 6 "下载中文离线模型（唯一需要联网的一步）"
$cli = Join-Path $ProjectRoot ".venv\Scripts\omnilector.exe"
if (Test-Path $cli) { & $cli download --lang zh 2>&1 | Tee-Object -Append $log | Select-Object -Last 15 }
else { & $venvPy -m omnilector download --lang zh 2>&1 | Tee-Object -Append $log | Select-Object -Last 15 }
if ($LASTEXITCODE -ne 0) { Say "模型下载返回非 0，稍后可用同一命令重试" "Yellow" }

Step 7 "Probe 自检"
& $venvPy (Join-Path $ProjectRoot "scripts\check_omnilector.py") 2>&1 | Tee-Object -Append $log
$probeOk = ($LASTEXITCODE -eq 0)

Step 8 "冒烟转换（用 samples 里第一份文档，若有）"
$sample = Get-ChildItem (Join-Path $ProjectRoot "samples") -File -Recurse -ErrorAction SilentlyContinue |
  Where-Object { $_.Extension -in ".pdf", ".docx", ".png", ".jpg", ".jpeg" } | Select-Object -First 1
if ($sample) { & $venvPy (Join-Path $ProjectRoot "scripts\check_omnilector.py") $sample.FullName 2>&1 | Tee-Object -Append $log }
else { Say "samples 里没有文档，跳过（稍后可用同样命令手测）" "Yellow" }

Write-Host ""
if ($probeOk -and $script:fail -eq 0) {
  Write-Host "PHASE 0 INSTALL: GREEN" -ForegroundColor Green
  Write-Host "日志：$log"
  Write-Host "下一步：把上面 Step 7 的输出贴回对话，或直接说『装好了』。" -ForegroundColor Green
  exit 0
} else {
  Write-Host "PHASE 0 INSTALL: RED（FAIL=$script:fail）" -ForegroundColor Red
  Write-Host "日志：$log" -ForegroundColor Red
  exit 1
}
