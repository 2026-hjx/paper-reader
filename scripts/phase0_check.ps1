<#
  paper-reader / Phase 0 environment self-check
  Run in a normal PowerShell window (NOT inside the DSH sandbox):
      powershell -ExecutionPolicy Bypass -File .\phase0_check.ps1
  Optional: -Sample "D:\papers\example.pdf" to also test a real conversion.
#>
param(
  [string]$Sample = "",
  [string]$PyPiper = $(if ($env:PAPER_READER_PIPER_DIR) { $env:PAPER_READER_PIPER_DIR } else { "D:\piper_windows_amd64\piper" }),
  [string]$OllamaUrl = "http://127.0.0.1:11434",
  [string]$Model = "qwen2.5:7b"
)

$ErrorActionPreference = "Continue"
$script:fail = 0
$script:warn = 0

function Ok($m)   { Write-Host "[ OK ] $m" -ForegroundColor Green }
function Bad($m)  { Write-Host "[FAIL] $m" -ForegroundColor Red;    $script:fail++ }
function Warn($m) { Write-Host "[WARN] $m" -ForegroundColor Yellow; $script:warn++ }
function Head($m) { Write-Host "`n== $m ==" -ForegroundColor Cyan }

Head "Python"
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) { Bad "python not found on PATH" } else {
  $ver = (& python -c "import sys;print('.'.join(map(str,sys.version_info[:3])))") 2>$null
  Ok "interpreter: $py  ($ver)"
  $minor = [int]((& python -c "import sys;print(sys.version_info[1])"))
  if ($minor -lt 10) { Bad "omnilector needs Python >= 3.10" }
  if ($minor -ge 14) { Warn "Python 3.$minor is very new; rapid-layout / rapid-table may lack wheels" }
  $pipv = (& python -m pip -V) 2>&1
  if ($LASTEXITCODE -eq 0) { Ok "pip: $pipv" } else { Bad "pip unavailable" }
  $site = (& python -c "import site;print(';'.join(site.getsitepackages()))")
  Write-Host "       site-packages: $site"
}

Head "omnilector"
$probe = Join-Path $PSScriptRoot "check_omnilector.py"
if (Test-Path $probe) {
  if ($Sample) { & python $probe $Sample } else { & python $probe }
  if ($LASTEXITCODE -ne 0) { Bad "omnilector probe reported NOT READY" }
} else { Warn "check_omnilector.py not found next to this script" }

$cli = (Get-Command omnilector -ErrorAction SilentlyContinue).Source
if ($cli) { Ok "CLI: $cli" } else { Warn "omnilector CLI not on PATH (python -m omnilector may still work)" }

Head "Ollama (local endpoint only)"
try {
  $v = (Invoke-RestMethod "$OllamaUrl/api/version" -TimeoutSec 4)
  Ok "server $OllamaUrl -> $($v.version)"
  $tags = (Invoke-RestMethod "$OllamaUrl/api/tags" -TimeoutSec 4).models
  if ($tags) { $tags | ForEach-Object { Write-Host ("       {0}  {1:N1} GB  {2} {3}" -f $_.name, ($_.size/1GB), $_.details.parameter_size, $_.details.quantization_level) } }
  $hit = $tags | Where-Object { $_.name -eq $Model }
  if ($hit) { Ok "model present: $Model" } else { Bad "model missing: $Model (ollama pull $Model)" }
  $big = $tags | Where-Object { [double]($_.details.parameter_size -replace '[A-Za-z]','') -ge 13 }
  if ($big) { Warn ("models >=13B present (forbidden for this project): " + (($big | ForEach-Object name) -join ', ')) } else { Ok "no >=13B model installed" }
} catch { Bad "Ollama not reachable at $OllamaUrl : $($_.Exception.Message)" }

$ollamaExe = (Get-Command ollama -ErrorAction SilentlyContinue).Source
if (-not $ollamaExe) {
  $cand = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
  if (Test-Path $cand) { $ollamaExe = $cand; Warn "ollama not on PATH; using $cand (consider adding its folder to PATH)" }
  else { Warn "ollama.exe not found on PATH or in %LOCALAPPDATA%\Programs\Ollama" }
}
if ($ollamaExe) {
  $ps = (& $ollamaExe ps 2>&1) -join "`n"
  Write-Host "       loaded models: $($ps.Trim())"
}
$noCloudUser = [Environment]::GetEnvironmentVariable("OLLAMA_NO_CLOUD", "User")
$noCloudMachine = [Environment]::GetEnvironmentVariable("OLLAMA_NO_CLOUD", "Machine")
if ($noCloudUser -eq "1" -or $noCloudMachine -eq "1") { Ok "OLLAMA_NO_CLOUD=1 (user=$noCloudUser machine=$noCloudMachine)" }
else { Warn "OLLAMA_NO_CLOUD not set at user/machine scope (expect 1); UI Cloud toggle must also be off" }

Head "Piper TTS"
$exe = Join-Path $PyPiper "piper.exe"
$onnx = Join-Path $PyPiper "zh_CN-huayan-medium.onnx"
if (Test-Path $exe)  { Ok "piper.exe" }  else { Bad "missing $exe" }
if (Test-Path $onnx) { Ok "voice: zh_CN-huayan-medium.onnx ($([math]::Round((Get-Item $onnx).Length/1MB,1)) MB)" } else { Bad "missing $onnx" }
if ((Test-Path $exe) -and (Test-Path $onnx)) {
  $tmpTxt = Join-Path $env:TEMP "pr_p0.txt"
  $tmpWav = Join-Path $env:TEMP "pr_p0.wav"
  [IO.File]::WriteAllText($tmpTxt, "这是一次本地语音合成自检。", [Text.UTF8Encoding]::new($false))
  & cmd /c "`"$exe`" -m `"$onnx`" -f `"$tmpWav`" < `"$tmpTxt`" 2>nul" | Out-Null
  if ((Test-Path $tmpWav) -and (Get-Item $tmpWav).Length -gt 1000) { Ok "synthesis ok: $([math]::Round((Get-Item $tmpWav).Length/1KB,1)) KB -> $tmpWav" }
  else { Bad "piper produced no audio" }
  Remove-Item $tmpTxt, $tmpWav -Force -ErrorAction SilentlyContinue
}

Head "GPU"
$smi = (Get-Command nvidia-smi -ErrorAction SilentlyContinue).Source
if ($smi) { (& nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader) | ForEach-Object { Ok $_ } }
else { Warn "nvidia-smi not found (CPU fallback for OCR still works)" }

Head "DSH / Node runtime"
foreach ($n in "DSH_PROFILE","DSH_PROFILE_DIR","DSH_HOME") {
  $val = [Environment]::GetEnvironmentVariable($n, "Process")
  if (-not $val) { $val = [Environment]::GetEnvironmentVariable($n, "User") }
  if ($val) { Ok "$n = $val" } else { Warn "$n not visible in this window (fine when run outside DSH)" }
}

Head "Network (must be offline-ready, not offline-now)"
try { Invoke-WebRequest "https://pypi.org" -TimeoutSec 5 -UseBasicParsing | Out-Null; Warn "internet reachable: install models/omnilector BEFORE the disconnect drill" }
catch { Ok "no internet from this shell" }

Head "Result"
Write-Host ("FAIL={0}  WARN={1}" -f $script:fail, $script:warn) -ForegroundColor ($(if ($script:fail) { "Red" } else { "Green" }))
if ($script:fail -eq 0) { Write-Host "PHASE 0 ENVIRONMENT: GREEN" -ForegroundColor Green } else { Write-Host "PHASE 0 ENVIRONMENT: RED" -ForegroundColor Red }
exit $script:fail
