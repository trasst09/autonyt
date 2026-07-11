# Runs AutoVid in its bundled Python 3.10 venv (created by setup, includes RVC).
# Usage:  .\run.ps1 --topic "economics" --count 3
Push-Location $PSScriptRoot
try {
    & ".\.venv\Scripts\python.exe" ".\main.py" @args
} finally {
    Pop-Location
}
