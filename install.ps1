# Install Lumi for the current Windows user. Use -ZipPath with a local release ZIP and SHA256SUMS.txt.
param([switch]$Uninstall, [switch]$RemoveData, [string]$ZipPath, [switch]$NoLaunch)

& {
    # These two blocks also form the standalone uninstaller, so it works offline.
    $common = {
        $ErrorActionPreference = 'Stop'
        foreach ($v in 'LOCALAPPDATA', 'APPDATA', 'TEMP', 'SystemRoot') {
            $val = [Environment]::GetEnvironmentVariable($v)
            if ([string]::IsNullOrWhiteSpace($val) -or $val -notmatch '^[A-Za-z]:\\') {
                throw "Environment variable $v must be an absolute path."
            }
        }
        function Assert-NotLink($path) {
            if ((Test-Path -LiteralPath $path) -and ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw "Refusing to use linked path: $path"
            }
        }
        $dir = Join-Path $env:LOCALAPPDATA 'Programs\Lumi'
        Assert-NotLink (Split-Path $dir)
        Assert-NotLink $dir
        $exe = Join-Path $dir 'Lumi.exe'
        $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Lumi'
        $links = 'Programs', 'DesktopDirectory' | ForEach-Object {
            Join-Path ([Environment]::GetFolderPath($_)) 'Lumi.lnk'
        }
        if ((Test-Path -LiteralPath $dir) -and !(Test-Path -LiteralPath "$dir\uninstall.ps1")) {
            throw "Please uninstall the existing copy at $dir first."
        }
        function Stop-Lumi {
            Get-Process -Name Lumi -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe } |
                ForEach-Object {
                    if (!$_.CloseMainWindow() -or !$_.WaitForExit(5000)) { $_.Kill(); $_.WaitForExit() }
                }
        }
    }
    $remove = {
        Stop-Lumi
        Set-Location -LiteralPath $env:TEMP
        [Environment]::CurrentDirectory = $env:TEMP
        $targets = @($dir, $key) + $links
        if ($RemoveData) {
            $data = @((Join-Path $env:APPDATA 'Lumi'), (Join-Path $env:LOCALAPPDATA 'Lumi'))
            foreach ($d in $data) { Assert-NotLink $d }
            $targets += $data
        }
        foreach ($item in $targets) {
            if (Test-Path -LiteralPath $item) { Remove-Item -LiteralPath $item -Recurse -Force }
        }
        $run = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
        if (Test-Path -LiteralPath $run) {
            Remove-ItemProperty -LiteralPath $run -Name 'Lumi' -ErrorAction SilentlyContinue
        }
        Write-Host 'Lumi uninstalled.'
    }
    . $common
    if ($Uninstall) { & $remove; return }

    $ProgressPreference = 'SilentlyContinue'
    $temp = Join-Path (Split-Path $dir) ("Lumi-" + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $temp -Force | Out-Null
    try {
        if (!$ZipPath) {
            $tls = [Net.SecurityProtocolType]::Tls12
            if ([Enum]::GetNames([Net.SecurityProtocolType]) -contains 'Tls13') {
                $tls = $tls -bor [Net.SecurityProtocolType]::Tls13
            }
            [Net.ServicePointManager]::SecurityProtocol = $tls
            Write-Host 'Downloading the latest Lumi release...'
            $base = 'https://github.com/johnbobthescob/lumi/releases/latest/download'
            foreach ($name in 'Lumi-windows-x64.zip', 'SHA256SUMS.txt') {
                Invoke-WebRequest "$base/$name" -UseBasicParsing -OutFile "$temp\$name"
            }
            $ZipPath = "$temp\Lumi-windows-x64.zip"
        }
        $zip = (Get-Item -LiteralPath $ZipPath).FullName
        $sums = Get-Content -LiteralPath (Join-Path (Split-Path $zip) 'SHA256SUMS.txt')
        $hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash
        if (!($sums -match "^$hash\s+\*?Lumi-windows-x64\.zip$")) { throw 'Checksum failed. Installation stopped.' }
        Write-Host 'Checksum verified. Installing Lumi...'
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::ExtractToDirectory($zip, $temp)
        $version = (Get-Content -LiteralPath "$temp\Lumi\VERSION" -Raw).Trim()
        if (!$version -or !(Test-Path -LiteralPath "$temp\Lumi\Lumi.exe")) { throw 'Incomplete Lumi package.' }
        @('param([switch]$RemoveData)', $common.ToString(), $remove.ToString()) |
            Set-Content -LiteralPath "$temp\Lumi\uninstall.ps1" -Encoding UTF8

        Stop-Lumi
        if (Test-Path -LiteralPath $dir) { Move-Item -LiteralPath $dir -Destination "$temp\previous" }
        Move-Item -LiteralPath "$temp\Lumi" -Destination $dir
        $shell = New-Object -ComObject WScript.Shell
        foreach ($link in $links) {
            $shortcut = $shell.CreateShortcut($link)
            $shortcut.TargetPath = $exe
            $shortcut.WorkingDirectory = $dir
            $shortcut.Save()
        }
        New-Item -Path $key -Force | Out-Null
        $ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
        $properties = @{
            DisplayName = 'Lumi'; DisplayVersion = $version; Publisher = 'Lumi contributors'
            DisplayIcon = $exe; InstallLocation = $dir
            UninstallString = """$ps"" -NoProfile -ExecutionPolicy Bypass -File ""$dir\uninstall.ps1"""
        }
        foreach ($name in $properties.Keys) { Set-ItemProperty -LiteralPath $key -Name $name -Value $properties[$name] }
        Write-Host "Lumi $version is ready."
        if (!$NoLaunch) { Start-Process -FilePath $exe -WorkingDirectory $dir }
    } finally {
        if ((Test-Path -LiteralPath "$temp\previous") -and !(Test-Path -LiteralPath $dir)) {
            Move-Item -LiteralPath "$temp\previous" -Destination $dir
        }
        Remove-Item -LiteralPath $temp -Recurse -Force
    }
}
