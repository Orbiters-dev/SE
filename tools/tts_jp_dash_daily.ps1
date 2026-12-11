# TikTok Shop JP ops dashboard daily refresh (metamong /tiktokshop)
# Task Scheduler TTS_JP_Dash_Daily -> silent_run.vbs -> this file (no window)
# collect (shop API videos) -> build (shop daily + tracker tab + seed) -> vercel --prod
# NOTE: keep this file ASCII-only. Windows PowerShell 5.1 reads BOM-less .ps1 as cp949.
$env:PYTHONIOENCODING = 'utf-8'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Set-Location 'C:\Users\orbit\Desktop\SE'
$py = 'C:\Users\orbit\AppData\Local\Programs\Python\Python314\python.exe'
$log = 'C:\Users\orbit\Desktop\SE\.tmp\tts_api\dash_daily.log'
function Write-Log($s) { $s | Out-File -FilePath $log -Append -Encoding utf8 }

"===== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') START" | Out-File -FilePath $log -Encoding utf8
& $py 'tools\tts_jp_gmvmax_collect.py' 2>&1 | ForEach-Object { Write-Log "$_" }
if ($LASTEXITCODE -ne 0) { Write-Log "COLLECT FAILED (exit $LASTEXITCODE) - build/deploy skipped"; exit 1 }
& $py 'tools\tts_jp_dash_build.py' --write-sheet --update-app 2>&1 | ForEach-Object { Write-Log "$_" }
$rc = $LASTEXITCODE
Write-Log "===== $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') END (exit $rc)"
exit $rc
