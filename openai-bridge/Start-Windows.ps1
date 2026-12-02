param(
    [ValidateSet("Menu", "Check", "Voice", "Bridge", "Test")]
    [string]$Mode = "Menu"
)

$ErrorActionPreference = "Stop"
$venv = Join-Path $PSScriptRoot ".venv"
$python = Join-Path $venv "Scripts\python.exe"
$versionCheck = "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)"

function Test-Interpreter($path, [string[]]$leading) {
    if (-not $path -or -not (Test-Path -LiteralPath $path -PathType Leaf)) { return $false }
    try {
        & $path @leading -c $versionCheck 2>$null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Find-Interpreter {
    $candidates = @()
    if ($env:XIAOAI_PYTHON) {
        $candidates += @{ Path = $env:XIAOAI_PYTHON; Prefix = @() }
    }
    foreach ($name in @("python.exe", "py.exe")) {
        $command = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue
        if (-not $command) { continue }
        if ($name -eq "python.exe" -and $command.Source -like "*\Microsoft\WindowsApps\python.exe") { continue }
        $prefix = @()
        if ($name -eq "py.exe") { $prefix = @("-3") }
        $candidates += @{ Path = $command.Source; Prefix = $prefix }
    }
    foreach ($hive in @("HKCU:\Software", "HKLM:\Software", "HKLM:\Software\WOW6432Node")) {
        $tags = Get-ChildItem -LiteralPath "$hive\Python\PythonCore" -ErrorAction SilentlyContinue
        foreach ($tag in $tags) {
            $install = Get-Item -LiteralPath (Join-Path $tag.PSPath "InstallPath") -ErrorAction SilentlyContinue
            if ($install) {
                $exe = $install.GetValue("ExecutablePath")
                if (-not $exe -and $install.GetValue("")) { $exe = Join-Path ($install.GetValue("")) "python.exe" }
                if ($exe) { $candidates += @{ Path = $exe; Prefix = @() } }
            }
        }
    }
    foreach ($candidate in $candidates) {
        if (Test-Interpreter $candidate.Path $candidate.Prefix) { return $candidate }
    }
}

try {
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        $base = Find-Interpreter
        if (-not $base) {
            Write-Host "Install Python 3.13 (Windows 64-bit installer), then reopen this launcher."
            Write-Host "https://www.python.org/downloads/windows/"
            exit 1
        }
        Write-Host "Creating the local Python environment..."
        $baseExe = $base.Path
        $prefix = $base.Prefix
        & $baseExe @prefix -m venv $venv
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    if (-not (Test-Interpreter $python @())) {
        Write-Host "The local .venv cannot start. Rename the .venv folder beside this launcher and reopen it."
        exit 1
    }
    & $python -X utf8 (Join-Path $PSScriptRoot "windows_start.py") $Mode
    exit $LASTEXITCODE
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
