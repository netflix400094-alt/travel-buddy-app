# Starts Travel Buddy: FastAPI backend on :8000 and Vite frontend on :5173 (proxying /api).
# First run:  .\setup.ps1
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Start-Process -FilePath "$root\backend\.venv\Scripts\python.exe" -ArgumentList "-m uvicorn app.main:app --host 127.0.0.1 --port 8000 --app-dir backend" -WorkingDirectory $root
Start-Process -FilePath "npm" -ArgumentList "run dev -- --host 127.0.0.1 --port 5173" -WorkingDirectory "$root\frontend"
Start-Sleep -Seconds 3
Start-Process "http://127.0.0.1:5173"
Write-Host "Backend  → http://127.0.0.1:8000/api/health"
Write-Host "Frontend → http://127.0.0.1:5173"
