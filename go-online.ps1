# Put Travel Buddy on the internet so it opens on your phone (free, no account needed).
#
# Uses a Cloudflare "quick tunnel": your PC keeps running the app and Cloudflare gives it a public
# https address like https://some-words.trycloudflare.com. The address changes each time you run this,
# and works while this window and the PC stay on. For a permanent address see README "Hosting".
#
# Run:  powershell -ExecutionPolicy Bypass -File go-online.ps1

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
Set-Location $root
$envFile = Join-Path $root '.env'

# 1) passcode: anyone with the link must type it (local use on this PC never needs it)
$hasCode = (Test-Path $envFile) -and (Select-String -Path $envFile -Pattern '^APP_PASSCODE=.+' -Quiet)
if (-not $hasCode) {
    Write-Host "Choose a passcode for opening the app from your phone (at least 6 characters):" -ForegroundColor Yellow
    do { $code = Read-Host 'Passcode' } while ($code.Length -lt 6)
    Add-Content -Path $envFile -Value "`n# Passcode for opening the app over the internet (not needed on this PC)`nAPP_PASSCODE=$code" -Encoding utf8
    Write-Host "Saved to .env (APP_PASSCODE). Change it there any time." -ForegroundColor Green
}

# 2) cloudflared (official Cloudflare binary from GitHub)
$cf = Join-Path $root 'tools\cloudflared.exe'
if (-not (Test-Path $cf)) {
    New-Item -ItemType Directory -Force (Join-Path $root 'tools') | Out-Null
    Write-Host 'Downloading cloudflared from github.com/cloudflare/cloudflared ...'
    Invoke-WebRequest 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe' -OutFile $cf
}

# 3) backend (restart so it picks up the passcode)
$py = Join-Path $root 'backend\.venv\Scripts\python.exe'
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -match 'uvicorn' -and $_.CommandLine -match 'app.main:app' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Process -FilePath $py -ArgumentList '-m', 'uvicorn', 'app.main:app', '--app-dir', 'backend', '--host', '127.0.0.1', '--port', '8000' -WorkingDirectory $root -WindowStyle Minimized
Start-Sleep -Seconds 4

# 4) tunnel: prints the public address
Write-Host "`nStarting the tunnel. Look for the https://....trycloudflare.com address below," -ForegroundColor Cyan
Write-Host "open it on your phone, enter the passcode, then use the browser menu > 'Install app' / 'Add to Home screen'.`n" -ForegroundColor Cyan
& $cf tunnel --no-autoupdate --url http://127.0.0.1:8000
