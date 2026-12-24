$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    $csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    if (-not (Test-Path -LiteralPath $csc)) {
        throw "csc.exe not found: $csc"
    }
    # Build the Chinese file name from code points so this script is pure ASCII
    # and behaves identically in Windows PowerShell 5.1 and PowerShell 7.
    $exeName = [string]::Join('', [char[]](0x73AF, 0x5E26, 0x6597, 0x724C, 0x81EA, 0x52A8, 0x8BB0, 0x724C, 0x5668))
    $outFile = $exeName + '.exe'
    & $csc -nologo -target:winexe -codepage:65001 -optimize+ `
        '-win32icon:assets\app_icon.ico' `
        "-out:$outFile" `
        '-r:System.Windows.Forms.dll' `
        'launcher\Launcher.cs'
    if ($LASTEXITCODE -ne 0) { throw "compile failed: $LASTEXITCODE" }
    Write-Host "Built: $outFile"
} finally {
    Pop-Location
}
