$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$archive = Join-Path $root "wb-stocks-submission.zip"
if (Test-Path $archive) {
    Remove-Item $archive -Force
}

$tar = Get-Command tar.exe -ErrorAction SilentlyContinue
if (-not $tar) {
    throw "Не найден tar.exe. Используйте актуальную Windows с встроенной командой tar."
}

$required = @("README.md", "AI_SESSION_ROUND_2.md", ".git/HEAD")
foreach ($item in $required) {
    if (-not (Test-Path $item)) {
        throw "Для архива не найден обязательный файл: $item"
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

# История Git включена для проверки хода разработки. Локальные секреты
# и runtime-состояние не должны попасть в архив.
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
    throw "Не удалось создать ZIP через tar.exe."
}

$entries = & $tar.Source "-tf" $archive
if ($LASTEXITCODE -ne 0) {
    Remove-Item $archive -Force
    throw "Не удалось проверить содержимое ZIP."
}

foreach ($item in @(".git/HEAD", "README.md", "AI_SESSION_ROUND_2.md")) {
    if ($entries -notcontains $item) {
        Remove-Item $archive -Force
        throw "В архив не попал обязательный файл: $item"
    }
}
foreach ($forbidden in @(".env", "state.json", "marking_state.json")) {
    if ($entries -contains $forbidden) {
        Remove-Item $archive -Force
        throw "В архив ошибочно попал локальный файл: $forbidden"
    }
}

$size = (Get-Item $archive).Length
$sizeMb = [math]::Round($size / 1MB, 2)
if ($size -gt 20MB) {
    Remove-Item $archive -Force
    throw "Архив превышает лимит 20 МБ: $sizeMb МБ"
}

Write-Host "Архив создан: $archive"
Write-Host "Размер: $sizeMb МБ"
Write-Host "Включены исходники, тесты, данные задания, README, AI session и история Git."
Write-Host "Исключены .env, виртуальное окружение, логи и runtime-состояние."
