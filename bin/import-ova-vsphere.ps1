#!/usr/bin/pwsh
# bin/import-ova-vsphere.ps1
# vim: set tabstop=4 shiftwidth=4 expandtab:

<#
.SYNOPSIS
    Imports an OVA file into a vSphere Content Library.

.DESCRIPTION
    This script connects to a vCenter Server, validates the OVA file, and imports it into the specified Content Library.
    If an item with the same name already exists, it is removed before importing the new one.
    The script calculates a SHA1 hash of the OVA file and includes it in the item notes for integrity verification.

.PARAMETER library
    The name of the Content Library where the OVA will be imported.

.PARAMETER ova
    The path to the OVA file to import.

.PARAMETER vCenterServer
    The hostname or IP address of the vCenter Server. Can be provided via environment variable 'vcenter_hostname'.

.PARAMETER vCenterUser
    The username for vCenter authentication. Can be provided via environment variable 'vcenter_username'.

.PARAMETER vCenterPassword
    The password for vCenter authentication. Can be provided via environment variable 'vcenter_password', or on stdin
    when 'vcenter_password_stdin' is set.

.EXAMPLE
    .\import-ova-vsphere.ps1 -library "MyLibrary" -ova "C:\path\to\file.ova"

.EXAMPLE
    $env:vcenter_hostname = "vcenter.example.com"
    $env:vcenter_username = "admin"
    $env:vcenter_password = "password"
    .\import-ova-vsphere.ps1 -library "MyLibrary" -ova "file.ova"

.NOTES
    Requires VMware PowerCLI module to be installed.
    Ensure you have appropriate permissions on the vCenter Server and Content Library.
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$library,

    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$ova,

    [string]$vCenterServer,
    [string]$vCenterUser,
    [SecureString]$vCenterPassword,
    [ValidatePattern('^[0-9a-fA-F]{40}$')]
    [string]$ExpectedOvaSha1
)

# Fail before writing markers or reporting success on any PowerCLI error.
$ErrorActionPreference = 'Stop'

# True when a library item's Description records this SHA1. The hash may sit
# anywhere as a whole token, so whitespace or formatting that vCenter adds does
# not defeat the check. Keep in step with import-ova-vsphere-template.ps1.
function Test-DescriptionSha1([string]$Description, [string]$Sha1) {
    $Description -match "(?i)(^|[^0-9a-f])$Sha1([^0-9a-f]|$)"
}

# Use command line parameters if provided, otherwise fall back to environment variables
if (-not $vCenterServer) { $vCenterServer = $env:vcenter_hostname }
if (-not $vCenterUser) { $vCenterUser = $env:vcenter_username }
if (-not $vCenterPassword) {
    if ($env:vcenter_password) {
        $vCenterPassword = ConvertTo-SecureString $env:vcenter_password -AsPlainText -Force
    }
    elseif ($env:vcenter_password_stdin) {
        # The playbooks pass the password on stdin so it never appears in ps.
        $stdinPassword = [Console]::In.ReadLine()
        if ($stdinPassword) {
            $vCenterPassword = ConvertTo-SecureString $stdinPassword -AsPlainText -Force
        }
    }
}

# Validate required parameters
if (-not $vCenterServer -or -not $vCenterUser -or -not $vCenterPassword) {
    Write-Error "vCenter connection parameters not provided. Please provide via command line or environment variables (vcenter_hostname, vcenter_username, vcenter_password)"
    exit 1
}

# Validate OVA file exists
if (-not (Test-Path $ova)) {
    Write-Error "OVA file '$ova' not found."
    exit 1
}

# Create secure credential object
try {
    $credential = New-Object System.Management.Automation.PSCredential ($vCenterUser, $vCenterPassword)
}
catch {
    Write-Error "Failed to create credential object: $_"
    exit 1
}

# Set default parameter values for VMware cmdlets
$PSDefaultParameterValues = @{
    "Connect-VIServer:Server"     = $vCenterServer
    "Connect-VIServer:Credential" = $credential
}

Write-Host "Attempting to connect to vCenter Server '$vCenterServer' as user '$vCenterUser'..."

try {
    Connect-VIServer -ErrorAction Stop
    Write-Host "Successfully connected to vCenter Server '$vCenterServer'."
}
catch {
    Write-Error "Failed to connect to vCenter Server '$vCenterServer' as user '$vCenterUser': $_"
    exit 1
}

try {
    # Resolve and validate OVA path
    $ovaPath = (Resolve-Path $ova).Path
    Write-Verbose "OVA file path: $ovaPath"

    $ovaFile = Split-Path -Path $ovaPath -Leaf
    Write-Verbose "OVA file name: $ovaFile"

    $ovaName = $ovaFile -replace '\.ova$', ''
    Write-Verbose "Content Library item name: $ovaName"

    # Calculate SHA1 hash for integrity verification
    $sha1Hash = Get-FileHash -Algorithm SHA1 $ovaPath
    $sha1 = $sha1Hash.Hash.ToLowerInvariant()
    if ($ExpectedOvaSha1 -and $sha1 -ne $ExpectedOvaSha1) {
        throw "Local OVA '$ovaPath' changed after its checksum was recorded. Retry the import."
    }
    $notes = "$sha1  $ovaName"
    Write-Verbose "SHA1 hash calculated: $($sha1Hash.Hash.ToLower())"

    # Check if content library exists
    try {
        $contentLibrary = Get-ContentLibrary -Name $library -ErrorAction Stop
        Write-Verbose "Content Library '$library' found."
    }
    catch {
        Write-Error "Content Library '$library' not found: $_"
        exit 1
    }

    # Skip a byte-identical item already in the library. The local marker is a
    # fallback because vCenter may normalize or omit the Notes description.
    # Include vCenter as well as library; legacy unscoped markers do not match.
    $markerPath = "$ovaPath.imported"
    $expectedMarker = "$($sha1Hash.Hash.ToLower())  $($vCenterServer.ToLowerInvariant())  $library"
    $itemMatches = @(Get-ContentLibraryItem -ContentLibrary $contentLibrary -Name $ovaName -ErrorAction SilentlyContinue |
        Where-Object Name -eq $ovaName)
    if ($itemMatches.Count -gt 1) {
        throw "Found multiple library items named '$ovaName'. Select a library with a unique item name."
    }
    $existingItem = $itemMatches | Select-Object -First 1
    $recordedNotes = if ($existingItem) { [string]$existingItem.Description } else { '' }
    $notesMatch = Test-DescriptionSha1 $recordedNotes $sha1
    $markerMatch = $false
    if (Test-Path -LiteralPath $markerPath) {
        $markerContent = [string](Get-Content -LiteralPath $markerPath -Raw -ErrorAction SilentlyContinue)
        $markerMatch = ($markerContent.Trim() -eq $expectedMarker)
    }

    # A local marker cannot establish the identity of a current remote item
    # for a catalog entry. Keep it as a fallback for direct, uncataloged runs.
    if ($existingItem -and ($notesMatch -or ($markerMatch -and -not $ExpectedOvaSha1))) {
        Write-Host "Content library item '$ovaName' already matches this OVA (SHA1 $($sha1Hash.Hash.ToLower())); skipping upload."
        Set-Content -LiteralPath $markerPath -Value $expectedMarker -NoNewline -ErrorAction SilentlyContinue
        return
    }

    if ($existingItem) {
        Write-Verbose "Existing item '$ovaName' does not match this OVA. Removing..."
        Remove-ContentLibraryItem -ContentLibraryItem $existingItem -Confirm:$false -ErrorAction Stop
    }

    # Import the OVA file
    $params = @{
        ContentLibrary              = $contentLibrary
        Name                        = $ovaName
        DisableOvfCertificateChecks = $true
        Files                       = $ovaPath
        ItemType                    = 'OVA'
        Notes                       = $notes
        Confirm                     = $false
    }

    Write-Verbose "Importing OVA file into Content Library..."
    $importedItem = New-ContentLibraryItem @params
    # A cataloged run is verified later by the template stage against this
    # Description, so it must hold the SHA1. Retry once, then fail here with the
    # cause instead of failing every later template run.
    if ($ExpectedOvaSha1 -and -not (Test-DescriptionSha1 ([string]$importedItem.Description) $sha1)) {
        $importedItem = Set-ContentLibraryItem -ContentLibraryItem $importedItem -Notes $notes -ErrorAction Stop
        if (-not (Test-DescriptionSha1 ([string]$importedItem.Description) $sha1)) {
            throw "vCenter did not keep SHA1 $sha1 in the Description of library item '$ovaName' (now '$($importedItem.Description)'). The template stage cannot verify the item without it."
        }
    }
    Set-Content -LiteralPath $markerPath -Value $expectedMarker -NoNewline -ErrorAction SilentlyContinue
    Write-Host "Successfully imported OVA '$ovaFile' as '$ovaName' into Content Library '$library'."
}
catch {
    Write-Error "An error occurred during OVA import: $_"
    exit 1
}
finally {
    # Disconnect from vCenter Server
    try {
        Disconnect-VIServer -Confirm:$false -ErrorAction SilentlyContinue
        Write-Verbose "Disconnected from vCenter Server."
    }
    catch {
        Write-Warning "Failed to disconnect from vCenter Server: $_"
    }
}

