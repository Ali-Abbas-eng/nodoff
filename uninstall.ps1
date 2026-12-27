# Removes Drowse for the current user: the app, its tools, the speech model and the local AI's
# model, settings, history, sign-ins, and the Proton and TMDB keys it kept.
& {
    # DROWSE_INSTALL and DROWSE_NODOFF point it at a test copy, as they do for the installer.
    $trial = [bool]$env:DROWSE_INSTALL
    $base = [IO.Path]::GetFullPath($(if ($trial) { $env:DROWSE_INSTALL } else { Join-Path $env:LOCALAPPDATA 'Drowse' })).TrimEnd('\')
    $nodoff = if ($env:DROWSE_NODOFF) { [IO.Path]::GetFullPath($env:DROWSE_NODOFF).TrimEnd('\') } elseif (-not $trial) { Join-Path $env:LOCALAPPDATA 'Nodoff' }

    # Everything that runs from the Drowse folder: the app, its service and the tools it started.
    $running = @(Get-CimInstance Win32_Process | Where-Object {
        $_.ExecutablePath -and $_.ExecutablePath.StartsWith("$base\", [StringComparison]::OrdinalIgnoreCase) })
    foreach ($process in $running) { Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue }
    if ($running) { Start-Sleep 1 }  # so Windows lets go of their files

    if (-not $trial) {
        foreach ($folder in 'Programs', 'Startup') {
            Remove-Item (Join-Path ([Environment]::GetFolderPath($folder)) 'Drowse.lnk') -ErrorAction SilentlyContinue
        }
        # What lets the extension's "switch to the app?" start Drowse, in each browser's place for it.
        foreach ($browser in 'Google\Chrome', 'Chromium', 'Microsoft\Edge', 'BraveSoftware\Brave-Browser', 'Vivaldi', 'Yandex\YandexBrowser') {
            Remove-Item "HKCU:\Software\$browser\NativeMessagingHosts\com.drowse.app" -Recurse -ErrorAction SilentlyContinue
        }
    }
    # The installer left Nodoff's extension folder leading to Drowse's. Remove the link itself, never
    # what it leads to, then the folders it was in, if nothing else is in them.
    if ($nodoff) {
        $link = Get-Item -LiteralPath "$nodoff\app\extension" -Force -ErrorAction SilentlyContinue
        if ($link -and $link.LinkType) { $link.Delete() }
        foreach ($folder in "$nodoff\app", $nodoff) {
            if ((Test-Path $folder) -and -not (Get-ChildItem $folder -Force)) { Remove-Item $folder }
        }
    }
    if (Test-Path $base) { Remove-Item $base -Recurse -Force }
    if (Test-Path $base) { Write-Host "Some of $base could not be removed. Close Drowse, then run this again." -ForegroundColor Yellow; return }
    Write-Host 'Drowse is gone. Remove the Drowse extension from your browser''s extensions page too.'
}
