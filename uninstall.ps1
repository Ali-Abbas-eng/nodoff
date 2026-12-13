# Removes Nodoff, its speech model, settings and history for the current user.
& {
    $base = Join-Path $env:LOCALAPPDATA 'Nodoff'
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf("$base\app", [StringComparison]::OrdinalIgnoreCase) -ge 0 } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep 1
    foreach ($folder in 'Startup', 'Programs') {
        Remove-Item (Join-Path ([Environment]::GetFolderPath($folder)) 'Nodoff.lnk') -ErrorAction SilentlyContinue
    }
    if (Test-Path $base) { Remove-Item $base -Recurse -Force }
    Write-Host 'Nodoff is gone. Remove "Nodoff for Netflix" from your browser''s extensions page too.'
}
