<#
.SYNOPSIS
    Install or uninstall the standalone Handoff CLI (handoff.exe) for the current Windows user.

.EXAMPLE
    irm https://raw.githubusercontent.com/kyoron2/handoff-browser/main/scripts/install.ps1 | iex

.EXAMPLE
    .\scripts\install.ps1 -Version v2.0.0

.EXAMPLE
    .\scripts\install.ps1 -LocalArchive .\dist\handoff-cli-windows-x64.zip

.EXAMPLE
    .\scripts\install.ps1 -Uninstall
#>

[CmdletBinding()]
param(
    [string]$Version = "",
    [string]$LocalArchive = "",
    [string]$InstallDir = "",
    [switch]$Uninstall,
    [switch]$PurgeData
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Invoke-HandoffCliInstall {
    param(
        [string]$Version,
        [string]$LocalArchive,
        [string]$InstallDir,
        [switch]$Uninstall,
        [switch]$PurgeData
    )

    $Repo = "kyoron2/handoff-browser"
    $AssetName = "handoff-cli-windows-x64.zip"
    $ChecksumsName = "SHA256SUMS.txt"

    if ($PurgeData -and -not $Uninstall) {
        throw "-PurgeData can only be used together with -Uninstall."
    }
    if ($Uninstall -and ($Version -or $LocalArchive)) {
        throw "-Uninstall cannot be combined with -Version or -LocalArchive."
    }

    if (-not $env:LOCALAPPDATA) {
        throw "LOCALAPPDATA environment variable is not set."
    }

    if ([string]::IsNullOrWhiteSpace($InstallDir)) {
        $TargetDir = Join-Path $env:LOCALAPPDATA "Programs\HandoffCLI"
    } else {
        $TargetDir = [System.IO.Path]::GetFullPath($InstallDir)
    }
    $TargetDir = $TargetDir.TrimEnd('\')

    function Assert-SafeTargetPath {
        param([string]$PathToCheck, [string]$Label)
        if ([string]::IsNullOrWhiteSpace($PathToCheck)) {
            throw "Refusing to modify an empty $Label path."
        }
        $Full = [System.IO.Path]::GetFullPath($PathToCheck).TrimEnd('\')
        $Root = [System.IO.Path]::GetPathRoot($Full).TrimEnd('\')
        $Forbidden = @($Root)
        foreach ($envPath in @(
            $env:USERPROFILE,
            $env:LOCALAPPDATA,
            $env:APPDATA,
            $env:SystemRoot,
            $env:ProgramFiles,
            ${env:ProgramFiles(x86)}
        )) {
            if (-not [string]::IsNullOrWhiteSpace($envPath)) {
                $Forbidden += [System.IO.Path]::GetFullPath($envPath).TrimEnd('\')
            }
        }
        foreach ($f in $Forbidden) {
            if ($Full.Equals($f, [System.StringComparison]::OrdinalIgnoreCase)) {
                throw "Refusing to modify protected directory as ${Label}: $Full"
            }
        }
    }

    function Normalize-PathEntry {
        param([string]$Entry)
        if ([string]::IsNullOrWhiteSpace($Entry)) {
            return ""
        }
        return $Entry.Trim().TrimEnd('\')
    }

    function Send-EnvironmentChangeBroadcast {
        if (-not ("HandoffWin32Env" -as [type])) {
            try {
                Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class HandoffWin32Env {
    [DllImport("user32.dll", SetLastError = true, CharSet = CharSet.Auto)]
    public static extern IntPtr SendMessageTimeout(
        IntPtr hWnd, uint Msg, UIntPtr wParam, string lParam,
        uint fuFlags, uint uTimeout, out UIntPtr lpdwResult);
}
"@ | Out-Null
            } catch {
                return
            }
        }
        try {
            $result = [UIntPtr]::Zero
            [void][HandoffWin32Env]::SendMessageTimeout(
                [IntPtr]0xffff,
                0x001A, # WM_SETTINGCHANGE
                [UIntPtr]::Zero,
                "Environment",
                0x0002,
                5000,
                [ref]$result
            )
        } catch {
            # Non-fatal: new shells still read HKCU\Environment\Path directly.
        }
    }

    function Update-UserPath {
        param(
            [string]$Dir,
            [ValidateSet("Add", "Remove")]
            [string]$Action
        )
        $NormalizedTarget = Normalize-PathEntry $Dir
        $EnvKey = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey("Environment", $true)
        if ($null -eq $EnvKey) {
            throw "Failed to open HKCU\Environment for writing."
        }
        try {
            $ExistingRaw = [string]$EnvKey.GetValue(
                "Path",
                "",
                [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames
            )
            $ValueKind = [Microsoft.Win32.RegistryValueKind]::ExpandString
            if ($EnvKey.GetValueNames() -contains "Path") {
                $CurrentKind = $EnvKey.GetValueKind("Path")
                if ($CurrentKind -eq [Microsoft.Win32.RegistryValueKind]::String -or
                    $CurrentKind -eq [Microsoft.Win32.RegistryValueKind]::ExpandString) {
                    $ValueKind = $CurrentKind
                }
            }

            $Parts = @()
            if (-not [string]::IsNullOrEmpty($ExistingRaw)) {
                foreach ($item in $ExistingRaw.Split(';')) {
                    if (-not [string]::IsNullOrWhiteSpace($item)) {
                        $Parts += $item
                    }
                }
            }

            $Filtered = @()
            $Found = $false
            foreach ($p in $Parts) {
                if ((Normalize-PathEntry $p).Equals($NormalizedTarget, [System.StringComparison]::OrdinalIgnoreCase)) {
                    $Found = $true
                    if ($Action -eq "Add") {
                        $Filtered += $p
                    }
                } else {
                    $Filtered += $p
                }
            }

            $Changed = $false
            if ($Action -eq "Add" -and -not $Found) {
                $Filtered += $NormalizedTarget
                $Changed = $true
            } elseif ($Action -eq "Remove" -and $Found) {
                $Changed = $true
            }

            if ($Changed) {
                $NewRaw = ($Filtered -join ';')
                $EnvKey.SetValue("Path", $NewRaw, $ValueKind)
                Send-EnvironmentChangeBroadcast
            }
        } finally {
            $EnvKey.Close()
        }

        # Sync current PowerShell session PATH so `handoff` works immediately.
        $SessionParts = @()
        $SessionFound = $false
        if (-not [string]::IsNullOrEmpty($env:Path)) {
            foreach ($sp in $env:Path.Split(';')) {
                if (-not [string]::IsNullOrWhiteSpace($sp)) {
                    if ((Normalize-PathEntry $sp).Equals($NormalizedTarget, [System.StringComparison]::OrdinalIgnoreCase)) {
                        $SessionFound = $true
                        if ($Action -eq "Add") {
                            $SessionParts += $sp
                        }
                    } else {
                        $SessionParts += $sp
                    }
                }
            }
        }
        if ($Action -eq "Add" -and -not $SessionFound) {
            $SessionParts += $NormalizedTarget
        }
        $env:Path = ($SessionParts -join ';')
    }

    function Get-ExpectedSha256FromFile {
        param(
            [string]$ChecksumFilePath,
            [string]$TargetFileName
        )
        $Lines = Get-Content -LiteralPath $ChecksumFilePath -Encoding UTF8
        foreach ($line in $Lines) {
            $trimmed = $line.Trim()
            if ([string]::IsNullOrWhiteSpace($trimmed) -or $trimmed.StartsWith("#")) {
                continue
            }
            if ($trimmed -match '^([0-9a-fA-F]{64})\s+\*?(.+)$') {
                $hash = $Matches[1].ToLowerInvariant()
                $fname = $Matches[2].Trim()
                if ($fname.StartsWith("./") -or $fname.StartsWith(".\")) {
                    $fname = $fname.Substring(2)
                }
                if ($fname.Equals($TargetFileName, [System.StringComparison]::OrdinalIgnoreCase)) {
                    return $hash
                }
            }
        }
        return ""
    }

    function Assert-Sha256Match {
        param(
            [string]$FilePath,
            [string]$ExpectedHash,
            [string]$SourceLabel
        )
        if ([string]::IsNullOrWhiteSpace($ExpectedHash)) {
            throw "SHA256 entry for '$([System.IO.Path]::GetFileName($FilePath))' not found in $SourceLabel."
        }
        $ActualHash = (Get-FileHash -LiteralPath $FilePath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($ActualHash -ne $ExpectedHash.ToLowerInvariant()) {
            throw "SHA256 mismatch for $FilePath.`n  Expected: $ExpectedHash`n  Actual  : $ActualHash"
        }
        Write-Host "SHA256 verified ($($ActualHash.Substring(0, 12))...)." -ForegroundColor Green
    }

    Assert-SafeTargetPath -PathToCheck $TargetDir -Label "InstallDir"

    if ($Uninstall) {
        if (Test-Path -LiteralPath $TargetDir) {
            Write-Host "Removing Handoff CLI from: $TargetDir"
            Remove-Item -LiteralPath $TargetDir -Recurse -Force
        } else {
            Write-Host "Handoff CLI directory not found (already removed): $TargetDir"
        }
        Update-UserPath -Dir $TargetDir -Action "Remove"
        Write-Host "Removed Handoff CLI from user PATH."

        if ($PurgeData) {
            $DataDir = Join-Path $env:LOCALAPPDATA "Handoff\data"
            Assert-SafeTargetPath -PathToCheck $DataDir -Label "DataDir"
            if (Test-Path -LiteralPath $DataDir) {
                Write-Host "Purging Handoff local data directory: $DataDir"
                Remove-Item -LiteralPath $DataDir -Recurse -Force
            } else {
                Write-Host "Local data directory not found: $DataDir"
            }
        } else {
            Write-Host "Local data preserved at: $(Join-Path $env:LOCALAPPDATA 'Handoff\data')"
        }

        Write-Host "Handoff CLI uninstall complete." -ForegroundColor Green
        return
    }

    $Arch = $env:PROCESSOR_ARCHITEW6432
    if ([string]::IsNullOrWhiteSpace($Arch)) {
        $Arch = $env:PROCESSOR_ARCHITECTURE
    }
    if ($Arch -notin @("AMD64", "x64", "X64")) {
        throw "Unsupported Windows architecture '$Arch'. Currently only windows-x64 release bundles are published."
    }

    $PrevProgress = $ProgressPreference
    $ProgressPreference = "SilentlyContinue"
    $TempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("handoff-cli-install-" + [Guid]::NewGuid().ToString("N"))
    $StagingDir = ""
    $BackupDir = ""
    $Swapped = $false

    try {
        New-Item -ItemType Directory -Path $TempRoot -Force | Out-Null

        if (-not [string]::IsNullOrWhiteSpace($LocalArchive)) {
            $ResolvedArchive = (Resolve-Path -LiteralPath $LocalArchive).Path
            if (-not (Test-Path -LiteralPath $ResolvedArchive -PathType Leaf)) {
                throw "Local archive file not found: $LocalArchive"
            }
            $ArchivePath = $ResolvedArchive
            $ArchiveBaseName = [System.IO.Path]::GetFileName($ArchivePath)
            Write-Host "Installing Handoff CLI from local archive: $ArchivePath"

            $SiblingSha = "$ArchivePath.sha256"
            $SiblingSums = Join-Path ([System.IO.Path]::GetDirectoryName($ArchivePath)) $ChecksumsName
            if (Test-Path -LiteralPath $SiblingSha -PathType Leaf) {
                $Expected = Get-ExpectedSha256FromFile -ChecksumFilePath $SiblingSha -TargetFileName $ArchiveBaseName
                Assert-Sha256Match -FilePath $ArchivePath -ExpectedHash $Expected -SourceLabel $SiblingSha
            } elseif (Test-Path -LiteralPath $SiblingSums -PathType Leaf) {
                $Expected = Get-ExpectedSha256FromFile -ChecksumFilePath $SiblingSums -TargetFileName $ArchiveBaseName
                if (-not [string]::IsNullOrWhiteSpace($Expected)) {
                    Assert-Sha256Match -FilePath $ArchivePath -ExpectedHash $Expected -SourceLabel $SiblingSums
                } else {
                    Write-Warning "No matching entry for '$ArchiveBaseName' in $SiblingSums; continuing without checksum verification."
                }
            } else {
                Write-Warning "No sibling .sha256 or SHA256SUMS.txt found for local archive; continuing without checksum verification."
            }
        } else {
            try {
                [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
            } catch {
                # Continue with system default TLS configuration.
            }

            if ([string]::IsNullOrWhiteSpace($Version)) {
                $BaseUrl = "https://github.com/$Repo/releases/latest/download"
                Write-Host "Downloading latest Handoff CLI ($AssetName) from GitHub Releases..."
            } else {
                $Tag = $Version.Trim()
                if (-not $Tag.StartsWith("v")) {
                    $Tag = "v$Tag"
                }
                $BaseUrl = "https://github.com/$Repo/releases/download/$Tag"
                Write-Host "Downloading Handoff CLI $Tag ($AssetName) from GitHub Releases..."
            }

            $ArchivePath = Join-Path $TempRoot $AssetName
            $SumsPath = Join-Path $TempRoot $ChecksumsName

            Invoke-WebRequest -Uri "$BaseUrl/$AssetName" -OutFile $ArchivePath -UseBasicParsing
            Invoke-WebRequest -Uri "$BaseUrl/$ChecksumsName" -OutFile $SumsPath -UseBasicParsing

            $Expected = Get-ExpectedSha256FromFile -ChecksumFilePath $SumsPath -TargetFileName $AssetName
            Assert-Sha256Match -FilePath $ArchivePath -ExpectedHash $Expected -SourceLabel $ChecksumsName
        }

        $ParentDir = [System.IO.Path]::GetDirectoryName($TargetDir)
        if (-not (Test-Path -LiteralPath $ParentDir)) {
            New-Item -ItemType Directory -Path $ParentDir -Force | Out-Null
        }

        $StagingDir = Join-Path $ParentDir (".handoff-cli-staging-" + [Guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $StagingDir -Force | Out-Null

        Write-Host "Extracting archive..."
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [System.IO.Compression.ZipFile]::ExtractToDirectory($ArchivePath, $StagingDir)

        $PayloadDir = $StagingDir
        if (-not (Test-Path -LiteralPath (Join-Path $PayloadDir "handoff.exe") -PathType Leaf)) {
            $SubDirs = @(Get-ChildItem -LiteralPath $StagingDir -Directory)
            if ($SubDirs.Count -eq 1 -and (Test-Path -LiteralPath (Join-Path $SubDirs[0].FullName "handoff.exe") -PathType Leaf)) {
                $PayloadDir = $SubDirs[0].FullName
            } else {
                throw "Archive layout invalid: handoff.exe was not found in the extracted bundle."
            }
        }

        if (Test-Path -LiteralPath $TargetDir) {
            $BackupDir = Join-Path $ParentDir (".handoff-cli-old-" + [Guid]::NewGuid().ToString("N"))
            try {
                Move-Item -LiteralPath $TargetDir -Destination $BackupDir
            } catch {
                throw "Failed to replace existing installation at $TargetDir. Close any running handoff process and retry. Details: $($_.Exception.Message)"
            }
        }

        try {
            Move-Item -LiteralPath $PayloadDir -Destination $TargetDir
            $Swapped = $true
        } catch {
            if ($BackupDir -and (Test-Path -LiteralPath $BackupDir) -and -not (Test-Path -LiteralPath $TargetDir)) {
                try {
                    Move-Item -LiteralPath $BackupDir -Destination $TargetDir
                } catch {
                    # Surface original error below.
                }
            }
            throw "Failed to move extracted files into ${TargetDir}: $($_.Exception.Message)"
        }

        if ($BackupDir -and (Test-Path -LiteralPath $BackupDir)) {
            try {
                Remove-Item -LiteralPath $BackupDir -Recurse -Force
            } catch {
                Write-Warning "Could not remove previous backup folder $BackupDir (you may delete it manually later)."
            }
        }

        Update-UserPath -Dir $TargetDir -Action "Add"

        $InstalledExe = Join-Path $TargetDir "handoff.exe"
        $InstalledVer = ""
        try {
            $VerOutput = & $InstalledExe --version 2>$null
            if ($LASTEXITCODE -eq 0 -and $VerOutput) {
                $InstalledVer = ($VerOutput | Out-String).Trim()
            }
        } catch {
            # Version echo is informational only.
        }

        Write-Host ""
        Write-Host "Handoff CLI installed successfully!" -ForegroundColor Green
        Write-Host "  Location : $InstalledExe"
        if ($InstalledVer) {
            Write-Host "  Version  : $InstalledVer"
        }
        Write-Host "  Data Dir : $(Join-Path $env:LOCALAPPDATA 'Handoff\data')"
        Write-Host "  PATH     : Added to user PATH (current session updated)"
        Write-Host ""
        Write-Host "Try these commands in any directory:"
        Write-Host "  handoff doctor"
        Write-Host "  handoff ls"
        Write-Host "  handoff install-mcp --prompt"
        Write-Host "  handoff web"
    } finally {
        $ProgressPreference = $PrevProgress
        if ($TempRoot -and (Test-Path -LiteralPath $TempRoot)) {
            Remove-Item -LiteralPath $TempRoot -Recurse -Force -ErrorAction SilentlyContinue
        }
        if ($StagingDir -and -not $Swapped -and (Test-Path -LiteralPath $StagingDir)) {
            Remove-Item -LiteralPath $StagingDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

Invoke-HandoffCliInstall `
    -Version $Version `
    -LocalArchive $LocalArchive `
    -InstallDir $InstallDir `
    -Uninstall:$Uninstall `
    -PurgeData:$PurgeData
