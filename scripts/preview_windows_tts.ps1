<#
  对比用：用 Windows 自带 SAPI 语音合成同一段文字，产出 wav 供 A/B 试听。

  用法：
    powershell -ExecutionPolicy Bypass -File .\preview_windows_tts.ps1 -TextFile .\_tts_out.txt
    powershell -ExecutionPolicy Bypass -File .\preview_windows_tts.ps1 -Text "要读的中文"

  说明：只列出 SAPI5 语音（如 Microsoft Huihui）。OneCore 的 Kangkang / Yaoyao
  不通过 System.Speech 暴露；"Xiaoxiao Online" 之类在线音色需要联网，本项目不采用。
#>
param(
  [string]$Text = "",
  [string]$TextFile = "",
  [string]$Voice = "",
  [string]$OutDir = "D:\paper-reader-audio"
)

$ErrorActionPreference = "Continue"
Add-Type -AssemblyName System.Speech

$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$installed = @($synth.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo })
Write-Host "== 已安装的 SAPI5 语音 ==" -ForegroundColor Cyan
foreach ($info in $installed) {
  Write-Host ("  {0}  [{1}]  {2}" -f $info.Name, $info.Culture.Name, $info.Gender)
}

$zhVoices = @($installed | Where-Object { $_.Culture.Name -like "zh*" })
if (-not $zhVoices) { Write-Host "[FAIL] 没有中文 SAPI 语音" -ForegroundColor Red; exit 1 }
if (-not $Voice) { $Voice = $zhVoices[0].Name }

if ($TextFile) {
  if (-not (Test-Path $TextFile)) { Write-Host "[FAIL] 找不到 $TextFile" -ForegroundColor Red; exit 1 }
  $Text = Get-Content -Path $TextFile -Raw -Encoding UTF8
}
if (-not $Text) { Write-Host "[FAIL] 需要 -Text 或 -TextFile" -ForegroundColor Red; exit 1 }

# 去掉预览文件里的说明行，只读正文
$Text = ($Text -split "`n" | Where-Object { $_ -and $_ -notmatch '^(sentences=|----|text sent)' }) -join "。"

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$safeVoice = ($Voice -replace '[^a-zA-Z0-9]', '')
$Out = Join-Path $OutDir ("windows-sapi-{0}-{1}.wav" -f $safeVoice, (Get-Date -Format "yyyyMMdd-HHmmss"))

$synth.SelectVoice($Voice)
$synth.Rate = 0
$synth.Volume = 100
$synth.SetOutputToWaveFile($Out)
$started = Get-Date
$synth.Speak($Text)
$synth.Dispose()
$elapsed = ((Get-Date) - $started).TotalSeconds

if (Test-Path $Out) {
  $size = (Get-Item $Out).Length
  Write-Host ("[ok] {0}  {1:N0} KB  合成 {2:N1}s  {3}" -f $Voice, ($size / 1KB), $elapsed, $Out) -ForegroundColor Green
  Write-Host "  对比：同一段文字用 Piper 生成的文件在 $OutDir\preview-*.wav"
} else {
  Write-Host "[FAIL] 没有生成音频" -ForegroundColor Red
  exit 1
}
