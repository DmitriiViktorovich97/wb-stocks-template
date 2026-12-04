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
    "CHATGPT_SESSION.md"
)

# Отчёт текущего раунда добавляется в архив, если он уже подготовлен.
if (Test-Path "ROUND_1_AI_SESSION.md") {
    $paths += "ROUND_1_AI_SESSION.md"
}

# Архив включает историю Git, но не локальные секреты и временные файлы.
$tarArgs = @(
    "-a", "-c", "-f", $archive,
    "--exclude=.env",
    "--exclude=.venv",
    "--exclude=__pycache__",
    "--exclude=*.pyc",
    "--exclude=logs",
    "--exclude=state.json"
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

if ($entries -notcontains ".git/HEAD") {
    Remove-Item $archive -Force
    throw "В архив не попала папка .git."
}
if ($entries -notcontains "README.md") {
    Remove-Item $archive -Force
    throw "В архив не попал README.md."
}
if ($entries -contains ".env") {
    Remove-Item $archive -Force
    throw "В архив ошибочно попал .env."
}

$size = (Get-Item $archive).Length
$sizeMb = [math]::Round($size / 1MB, 2)

if ($size -gt 20MB) {
    Remove-Item $archive -Force
    throw "Архив превышает лимит 20 МБ: $sizeMb МБ"
}

Write-Host "Архив создан: $archive"
Write-Host "Размер: $sizeMb МБ"
Write-Host "В архив включены исходники, тесты, README и история Git (.git)."
Write-Host "Локальные секреты, виртуальное окружение, логи и state.json исключены."
