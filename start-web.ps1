# Startet die Web-Oberfläche (http://127.0.0.1:5050)
Set-Location -Path $PSScriptRoot
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Error "uv ist nicht installiert (https://docs.astral.sh/uv/)."
    exit 1
}
uv sync
uv run webapp.py
