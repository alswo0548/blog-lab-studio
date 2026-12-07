# 화면 검수용 스크린샷(테스트 서버 전용): Edge 헤드리스로 각 화면을 1920x1080 · 1366x768로 저장한다.
# 사용: 테스트 서버(BLOGLAB_DATA=data_test, BLOGLAB_PORT=8766)를 먼저 켠 뒤
#   powershell -ExecutionPolicy Bypass -File tools\screenshots.ps1
# 실제 작업 데이터(data/)나 8765 포트의 실사용 앱에는 접속하지 않는다.
param(
  [string]$Base = "http://127.0.0.1:8766",
  [string]$Out = (Join-Path $PSScriptRoot "..\docs\screenshots\v0.4.0")
)
$edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe", "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $edge) { Write-Error "Microsoft Edge를 찾을 수 없습니다."; exit 1 }
if ($Base -notmatch "^http://127\.0\.0\.1:8766") { Write-Error "테스트 서버(127.0.0.1:8766)만 촬영합니다."; exit 1 }
New-Item -ItemType Directory -Force $Out | Out-Null
$pages = [ordered]@{
  "01_home" = "#/"; "02_archive" = "#/archive"; "03_job_generate" = "#/job/1/generate"; "04_job_result" = "#/job/1/result";
  "05_job_finish" = "#/job/1/finish"; "06_music" = "#/music"; "07_storage" = "#/storage"; "08_gifs" = "#/gifs";
  "09_thumbs" = "#/thumbs"; "10_standards" = "#/standards"; "11_settings" = "#/settings"
}
foreach ($size in @(@(1920, 1080), @(1366, 768))) {
  foreach ($k in $pages.Keys) {
    $file = Join-Path (Resolve-Path $Out) ("{0}_{1}.png" -f $k, $size[0])
    $args = @("--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--user-data-dir=$env:TEMP\bloglab_edgeshot",
              "--window-size=$($size[0]),$($size[1])", "--virtual-time-budget=6000", "--screenshot=$file", "$Base/$($pages[$k])")
    Start-Process -FilePath $edge -ArgumentList $args -Wait -WindowStyle Hidden
    Write-Output ("{0} {1}" -f $file, (Test-Path $file))
  }
}
