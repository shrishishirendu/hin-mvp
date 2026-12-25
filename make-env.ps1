# Prepares .env for this computer: fresh random keys on first run, and a free web port. Synthetic data only.
Set-Location -Path $PSScriptRoot
if (-not (Test-Path ".env")) {
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    $a = New-Object byte[] 32; $rng.GetBytes($a)
    $jwt = -join ($a | ForEach-Object { $_.ToString("x2") })
    $b = New-Object byte[] 32; $rng.GetBytes($b)
    $audio = [Convert]::ToBase64String($b).Replace('+', '-').Replace('/', '_')
    "HIN_JWT_SECRET=$jwt`r`nHIN_AUDIO_KEY=$audio`r`nHIN_DB_PASSWORD=hin-local-only`r`nANTHROPIC_API_KEY=`r`n" | Set-Content -Path ".env" -Encoding ascii -NoNewline
    Write-Host "Created .env with new keys."
}
$lines = Get-Content ".env"
if (-not ($lines | Where-Object { $_ -match '^HIN_PORT=' })) {
    $busy = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | ForEach-Object { $_.LocalPort })
    $port = @(8080, 8090, 8180, 8280, 8380, 8480) | Where-Object { $busy -notcontains $_ } | Select-Object -First 1
    if (-not $port) { $port = 8580 }
    Add-Content -Path ".env" -Value "HIN_PORT=$port" -Encoding ascii
    Write-Host "Using port $port (saved in .env as HIN_PORT)."
}
if (-not ((Get-Content ".env") | Where-Object { $_ -match '^ANTHROPIC_API_KEY=' })) {
    Add-Content -Path ".env" -Value "ANTHROPIC_API_KEY=" -Encoding ascii
}
