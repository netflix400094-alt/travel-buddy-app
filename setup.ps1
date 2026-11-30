# One-time setup: Python venv + deps, npm deps. Needs Python 3.11+ and Node 20+.
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root
if (-not (Test-Path "backend\.venv")) { python -m venv backend\.venv }
& backend\.venv\Scripts\python.exe -m pip install -q --upgrade pip
& backend\.venv\Scripts\python.exe -m pip install -q fastapi "uvicorn[standard]" httpx pydantic python-dotenv beautifulsoup4 lxml groq anthropic aiosqlite python-multipart holidays
Set-Location frontend
npm install
Set-Location $root
if (-not (Test-Path ".env")) { Copy-Item .env.example .env; Write-Host "Created .env — add GROQ_API_KEY for AI mode (optional)." }
Write-Host "Setup done. Run .\start.ps1"
