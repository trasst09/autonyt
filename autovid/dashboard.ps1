# Launches the AutoVid dashboard at http://localhost:5000
Push-Location $PSScriptRoot
try {
    Start-Process "http://localhost:5000"
    & ".\.venv\Scripts\python.exe" ".\dashboard.py"
} finally {
    Pop-Location
}
