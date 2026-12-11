param([switch]$Portable, [switch]$CheckMiMo, [switch]$ConfigureMiMo)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if ($Portable) { $python = Join-Path $root 'runtime\python.exe' }
$backend = Join-Path $root 'backend'
if (-not (Test-Path -LiteralPath $python)) {
    Write-Host 'Python environment is missing. Follow the install steps in README.md first.'
    exit 1
}
# Reuse an injected secret or the credential belonging to this Windows user.
if (-not $env:MODEL_MODE) { $env:MODEL_MODE = 'mimo' }
if ($env:MODEL_MODE -eq 'mimo' -or $CheckMiMo -or $ConfigureMiMo) {
    $credential = Join-Path $root 'data\mimo.credential'
    $save = $false
    Add-Type -AssemblyName System.Security
    if (-not $ConfigureMiMo -and -not $env:MIMO_API_KEY -and (Test-Path -LiteralPath $credential)) {
        try {
            $bytes = [Security.Cryptography.ProtectedData]::Unprotect(
                [IO.File]::ReadAllBytes($credential), $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
            try { $env:MIMO_API_KEY = [Text.Encoding]::UTF8.GetString($bytes) }
            finally { [Array]::Clear($bytes, 0, $bytes.Length) }
        } catch { Write-Host 'The saved credential cannot be opened for this Windows user.' }
    }
    if ($ConfigureMiMo -or -not $env:MIMO_API_KEY) {
        if ([Console]::IsInputRedirected) { throw 'Set MIMO_API_KEY in the Worker environment before starting.' }
        $secret = Read-Host 'MiMo API key (stored for this Windows account)' -AsSecureString
        $env:MIMO_API_KEY = [Net.NetworkCredential]::new('', $secret).Password.Trim()
        if (-not $env:MIMO_API_KEY) { throw 'MiMo API key is required.' }
        $save = $true
    }
    if ($save -or $CheckMiMo) {
        Push-Location $backend
        try {
            if ($Portable) { & $python (Join-Path $root 'portable_start.py') --check-mimo }
            else { & $python -m app.check_mimo }
            if ($LASTEXITCODE -ne 0) { exit 1 }
        } finally { Pop-Location }
    }
    if ($save) {
        [IO.Directory]::CreateDirectory((Split-Path $credential)) | Out-Null
        $bytes = [Text.Encoding]::UTF8.GetBytes($env:MIMO_API_KEY)
        try {
            [IO.File]::WriteAllBytes($credential, [Security.Cryptography.ProtectedData]::Protect(
                $bytes, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser))
        } finally { [Array]::Clear($bytes, 0, $bytes.Length) }
    }
    if ($CheckMiMo -or $ConfigureMiMo) { exit 0 }
}
if ($Portable) {
    $env:DB_PATH = Join-Path $root 'data\app.db'
    & $python (Join-Path $root 'portable_start.py')
    exit $LASTEXITCODE
}
try {
    $probe = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 8000)
    $probe.Start()
    $probe.Stop()
} catch {
    Write-Host 'Port 8000 is in use. Stop the existing service first, then try again.'
    exit 1
}
Push-Location $backend
try {
    & $python -m app.seed
    if ($LASTEXITCODE -ne 0) { throw 'Database initialization failed.' }
    $workerKey = $env:MIMO_API_KEY
    Remove-Item Env:MIMO_API_KEY -ErrorAction SilentlyContinue
    $api = Start-Process -FilePath $python -ArgumentList '-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8000' -WorkingDirectory $backend -WindowStyle Hidden -PassThru
    if ($workerKey) { $env:MIMO_API_KEY = $workerKey }
    $worker = Start-Process -FilePath $python -ArgumentList '-m','app.worker' -WorkingDirectory $backend -WindowStyle Hidden -PassThru
    Remove-Item Env:MIMO_API_KEY -ErrorAction SilentlyContinue
    $collector = Start-Process -FilePath $python -ArgumentList '-m','app.collector' -WorkingDirectory $backend -WindowStyle Hidden -PassThru
    $ready = $false
    for ($i = 0; $i -lt 60; $i++) {
        if ($api.HasExited -or $worker.HasExited -or $collector.HasExited) { throw 'A required service exited during startup.' }
        try {
            $client = [Net.Sockets.TcpClient]::new()
            $client.Connect('127.0.0.1', 8000)
            $client.Close()
            $ready = $true
            break
        } catch { Start-Sleep -Milliseconds 250 }
    }
    if (-not $ready) { throw 'The application did not start in time.' }
    Write-Host 'Zhanxun is running at http://127.0.0.1:8000'
    Write-Host 'To stop it, close the API, Worker and collector processes or restart the computer.'
    Start-Process 'http://127.0.0.1:8000'
} catch {
    Write-Host ('Startup failed: ' + $_.Exception.Message)
    if ($api -and -not $api.HasExited) { Stop-Process -Id $api.Id }
    if ($collector -and -not $collector.HasExited) { Stop-Process -Id $collector.Id }
    if ($worker -and -not $worker.HasExited) { Stop-Process -Id $worker.Id }
    exit 1
} finally {
    Pop-Location
}
