$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$archive = Join-Path $root "wb-stocks-submission.zip"
if (Test-Path $archive) {
    Remove-Item $archive -Force
}

$tar = Get-Command tar.exe -ErrorAction SilentlyContinue
if (-not $tar) {
    throw "tar.exe was not found. Use a Windows version with the built-in tar command."
}

$required = @("README.md", "AI_SESSION_ROUND_2.md", ".git/HEAD")
foreach ($item in $required) {
    if (-not (Test-Path $item)) {
        throw "Required archive file is missing: $item"
    }
}

$paths = @(
    ".git",
    "README.md",
    ".env.example",
    ".gitignore",
    "main.py",
    "requirements.txt",
    "app",
    "tests",
    "data",
    "build_submission.ps1",
    "CHATGPT_SESSION.md",
    "AI_SESSION_ROUND_2.md"
)

# Include Git history, but exclude secrets and local runtime state.
$tarArgs = @(
    "-a", "-c", "-f", $archive,
    "--exclude=.env",
    "--exclude=.venv",
    "--exclude=__pycache__",
    "--exclude=*.pyc",
    "--exclude=logs",
    "--exclude=state.json",
    "--exclude=marking_state.json",
    "--exclude=*.tmp"
) + $paths

& $tar.Source @tarArgs
if ($LASTEXITCODE -ne 0) {
    throw "Failed to create ZIP archive with tar.exe."
}

$entries = & $tar.Source "-tf" $archive
if ($LASTEXITCODE -ne 0) {
    Remove-Item $archive -Force
    throw "Failed to inspect ZIP archive."
}

foreach ($item in @(".git/HEAD", "README.md", "AI_SESSION_ROUND_2.md")) {
    if ($entries -notcontains $item) {
        Remove-Item $archive -Force
        throw "Required file is missing from archive: $item"
    }
}

foreach ($forbidden in @(".env", "state.json", "marking_state.json")) {
    if ($entries -contains $forbidden) {
        Remove-Item $archive -Force
        throw "Local/private file was included in archive: $forbidden"
    }
}

$size = (Get-Item $archive).Length
$sizeMb = [math]::Round($size / 1MB, 2)
if ($size -gt 20MB) {
    Remove-Item $archive -Force
    throw "Archive exceeds 20 MB: $sizeMb MB"
}

Write-Host "Archive created: $archive"
Write-Host "Size: $sizeMb MB"
Write-Host "Included: source, tests, task data, README, AI session report, Git history."
Write-Host "Excluded: .env, virtual environment, logs, runtime state."
