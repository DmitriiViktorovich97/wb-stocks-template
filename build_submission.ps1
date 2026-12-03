$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$archive = Join-Path $root "wb-stocks-submission.zip"
if (Test-Path $archive) {
    Remove-Item $archive -Force
}

$paths = @(
    "README.md",
    ".env.example",
    ".gitignore",
    "main.py",
    "requirements.txt",
    "app",
    "tests",
    "data"
)

git archive --format=zip --output="$archive" HEAD @paths
if ($LASTEXITCODE -ne 0) {
    throw "Не удалось создать ZIP через git archive."
}

$size = (Get-Item $archive).Length
$sizeMb = [math]::Round($size / 1MB, 2)

if ($size -gt 20MB) {
    Remove-Item $archive -Force
    throw "Архив превышает лимит 20 МБ: $sizeMb МБ"
}

Write-Host "Архив создан: $archive"
Write-Host "Размер: $sizeMb МБ"
Write-Host "В архив включены только исходники, тесты, README, пример настроек и CSV."
Write-Host ".git, .env, .venv, логи и state.json не включаются."
