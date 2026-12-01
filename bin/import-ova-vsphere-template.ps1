#!/usr/bin/pwsh
# bin/import-ova-vsphere-template.ps1
# vim: set tabstop=4 shiftwidth=4 expandtab:

<#
.SYNOPSIS
    Imports an OVA or reuses one already in the Content Library and converts it into a vSphere template.

.DESCRIPTION
    This script connects to a vCenter Server, imports the specified OVA into a
    Content Library, deploys a temporary VM from that library item, and converts
    the VM to a vSphere template in the requested inventory folder.

    The deployment step selects an available ESXi host in the inventory
    folder's datacenter and converts the VM to a template in that folder.

    This is the `vSphere Template` branch derived from the `vSphere OVA` branch.
    The template name is expected to follow the `-base.tmpl` convention, such
    as `centos10s-base.tmpl`.
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$library,

    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$ova,

    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$templateName,

    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$folder,

    [string]$vCenterServer,
    [string]$vmHost,
    [string]$vCenterUser,
    [SecureString]$vCenterPassword,
    [switch]$UseExistingLibraryItem,
    [ValidatePattern('^[0-9a-fA-F]{40}$')]
    [string]$ExpectedOvaSha1
)

# Fail before writing markers or reporting success on any PowerCLI error.
$ErrorActionPreference = 'Stop'

# True when a library item's Description records this SHA1. The hash may sit
# anywhere as a whole token, so whitespace or formatting that vCenter adds does
# not defeat the check. Keep in step with import-ova-vsphere.ps1.
function Test-DescriptionSha1([string]$Description, [string]$Sha1) {
    $Description -match "(?i)(^|[^0-9a-f])$Sha1([^0-9a-f]|$)"
}

if (-not $vCenterServer) { $vCenterServer = $env:vcenter_hostname }
if (-not $vCenterUser) { $vCenterUser = $env:vcenter_username }
if (-not $vCenterPassword -and $env:vcenter_password) {
    $vCenterPassword = ConvertTo-SecureString $env:vcenter_password -AsPlainText -Force
}
# The playbooks pass the password on stdin so it never appears in ps.
if (-not $vCenterPassword -and $env:vcenter_password_stdin) {
    $stdinPassword = [Console]::In.ReadLine()
    if ($stdinPassword) {
        $vCenterPassword = ConvertTo-SecureString $stdinPassword -AsPlainText -Force
    }
}

if (-not $vCenterServer -or -not $vCenterUser -or -not $vCenterPassword) {
    Write-Error "vCenter connection parameters not provided."
    exit 1
}

if (-not $UseExistingLibraryItem -and -not (Test-Path $ova)) {
    Write-Error "OVA file '$ova' not found."
    exit 1
}

try {
    $credential = New-Object System.Management.Automation.PSCredential ($vCenterUser, $vCenterPassword)
}
catch {
    Write-Error "Failed to create credential object: $_"
    exit 1
}

$PSDefaultParameterValues = @{
    "Connect-VIServer:Server"     = $vCenterServer
    "Connect-VIServer:Credential" = $credential
}

try {
    Connect-VIServer -ErrorAction Stop | Out-Null
}
catch {
    Write-Error "Failed to connect to vCenter Server '$vCenterServer': $_"
    exit 1
}

try {
    if ($UseExistingLibraryItem) {
        $ovaName = [System.IO.Path]::GetFileNameWithoutExtension($ova)
        $ovaFile = "$ovaName.ova"
        $contentLibrary = Get-ContentLibrary -Name $library -ErrorAction Stop
        $itemMatches = @(Get-ContentLibraryItem -ContentLibrary $contentLibrary -Name $ovaName -ErrorAction Stop |
            Where-Object Name -eq $ovaName)
        if ($itemMatches.Count -ne 1) {
            throw "Expected exactly one library item named '$ovaName', found $($itemMatches.Count)."
        }
        $importedItem = $itemMatches[0]
        $itemType = [string]$importedItem.ItemType
        if ($itemType -and $itemType -notmatch "(?i)^(ova|ovf)$") {
            throw "Content library item '$ovaName' has unsupported type '$itemType'."
        }
        if ($ExpectedOvaSha1 -and -not (Test-DescriptionSha1 ([string]$importedItem.Description) $ExpectedOvaSha1)) {
            throw "Content library item '$ovaName' does not record catalog SHA1 $ExpectedOvaSha1. Re-import the intended OVA before creating the template."
        }
    }
    else {
    $ovaPath = (Resolve-Path $ova).Path
    $ovaFile = Split-Path -Path $ovaPath -Leaf
    $ovaName = $ovaFile -replace '\.ova$', ''

    $contentLibrary = Get-ContentLibrary -Name $library -ErrorAction Stop

    # Gate the upload on content, not on existence.  The OVA name is stable
    # across rebuilds (image_name is "<host>-base", with no version or
    # timestamp), so "an item exists" says nothing about whether it matches the
    # OVA just built -- but its recorded SHA1 does.  Same "<sha1>  <name>" note
    # format as import-ova-vsphere.ps1.
    $sha1 = (Get-FileHash -Algorithm SHA1 $ovaPath).Hash.ToLower()
    $expectedNotes = "$sha1  $ovaName"

    # Local record of what was last imported, used as a fallback in case vCenter
    # does not persist the -Notes value into the item's Description.  Keyed by
    # vCenter and library so an upload to another target cannot satisfy it.
    $markerPath = "$ovaPath.imported"
    $expectedMarker = "$sha1  $($vCenterServer.ToLowerInvariant())  $library"

    $existingItem = Get-ContentLibraryItem -ContentLibrary $contentLibrary -Name $ovaName -ErrorAction SilentlyContinue

    # PowerCLI surfaces the -Notes value as the item's Description; there is no
    # Notes property on ContentLibraryItem, so reading .Notes would always be
    # $null and force a needless re-upload every run.
    $recordedNotes = if ($existingItem) { [string]$existingItem.Description } else { '' }
    $notesMatch = Test-DescriptionSha1 $recordedNotes $sha1

    $markerMatch = $false
    if (Test-Path -LiteralPath $markerPath) {
        $markerContent = [string](Get-Content -LiteralPath $markerPath -Raw -ErrorAction SilentlyContinue)
        $markerMatch = ($markerContent.Trim() -eq $expectedMarker)
    }

    # Require the item to actually still be in the library.  A marker on its own
    # is not enough -- the item may have been removed out of band, in which case
    # the upload has to happen regardless of what was recorded locally.
    if ($existingItem -and ($notesMatch -or $markerMatch)) {
        Write-Host "Content library item '$ovaName' already matches this OVA (SHA1 $sha1); skipping upload."
        $importedItem = $existingItem
    }
    else {
        if ($existingItem) {
            # Logged at Host level: the Ansible task runs with no_log, so this is
            # only visible when the script is run directly, which is exactly when
            # you are trying to work out why it re-uploaded.
            Write-Host "Content library item '$ovaName' does not match this OVA; re-importing."
            Write-Host "  expected SHA1 : '$sha1'"
            Write-Host "  recorded notes: '$recordedNotes'"
            Remove-ContentLibraryItem -ContentLibraryItem $existingItem -Confirm:$false -ErrorAction Stop
        }

        # Splatted, as in import-ova-vsphere.ps1.  DisableOvfCertificateChecks is
        # a switch: writing "-DisableOvfCertificateChecks $true" would set the
        # switch and then try to bind $true positionally, which fails with "A
        # positional parameter cannot be found that accepts argument 'True'".
        # A hashtable binds switches correctly.
        $importParams = @{
            ContentLibrary              = $contentLibrary
            Name                        = $ovaName
            DisableOvfCertificateChecks = $true
            Files                       = $ovaPath
            ItemType                    = 'OVA'
            Notes                       = $expectedNotes
            Confirm                     = $false
        }

        $importedItem = New-ContentLibraryItem @importParams
    }

    # Record what is now in the library, so the next run can skip the upload even
    # if vCenter did not preserve the description.  Written on both paths so the
    # marker self-populates for items imported before this was added.  Failure to
    # write is not fatal -- it only costs one needless upload next time.
    Set-Content -LiteralPath $markerPath -Value $expectedMarker -NoNewline -ErrorAction SilentlyContinue

    }
    $folderMatches = @(Get-Folder -Name $folder -Type VM -ErrorAction Stop | Where-Object Name -eq $folder)
    if ($folderMatches.Count -ne 1) {
        throw "Expected exactly one inventory folder named '$folder', found $($folderMatches.Count). Pass a unique folder name."
    }
    $folderObj = $folderMatches[0]
    # Get-Datacenter -RelatedObject does not accept a Folder, so walk the
    # folder's parents up to its datacenter.
    $parentRef = $folderObj.ExtensionData.Parent
    while ($parentRef -and $parentRef.Type -ne 'Datacenter') {
        $parentRef = (Get-View -Id $parentRef -Property Parent -ErrorAction Stop).Parent
    }
    if (-not $parentRef) {
        throw "Could not find the datacenter that contains folder '$folder'."
    }
    $datacenter = Get-VIObjectByVIView -MORef $parentRef -ErrorAction Stop

    if ($vmHost) {
        $vmHostMatches = @(Get-VMHost -Location $datacenter -Name $vmHost -ErrorAction Stop | Where-Object Name -eq $vmHost)
    }
    else {
        $vmHostMatches = @(Get-VMHost -Location $datacenter)
    }
    $vmHostObj = $vmHostMatches | Where-Object {
        $_.ConnectionState -eq "Connected" -and -not $_.ExtensionData.Runtime.InMaintenanceMode
    } | Select-Object -First 1

    if (-not $vmHostObj) {
        throw "No connected ESXi host outside maintenance mode is available in the target folder's datacenter."
    }

    # Deploy under a staging name and replace the old template only once the new
    # VM exists, so a failed deployment leaves the current template in place.
    # Mark ownership at creation time so a retry can distinguish an interrupted
    # deployment from an unrelated VM with the same name. A leftover can carry
    # either name: the staging name, or the template name if the final
    # rename-and-convert step failed or a run predates staging names.
    $stagingName = "$templateName-staging"
    $ownershipNote = "DIB7 template staging: $library/$templateName"
    $vmMatches = @(foreach ($candidateName in $stagingName, $templateName) {
            Get-VM -Name $candidateName -Location $folderObj -NoRecursion -ErrorAction SilentlyContinue |
                Where-Object Name -eq $candidateName
        })
    foreach ($match in $vmMatches) {
        $firstNote = ([string]$match.Notes -split '\r?\n', 2)[0]
        if ($firstNote -cne $ownershipNote -or $match.PowerState -ne 'PoweredOff') {
            throw "VM '$($match.Name)' already exists in '$folder' and is not an inactive DIB7 staging VM."
        }
    }
    foreach ($staleVM in $vmMatches) {
        Remove-VM -VM $staleVM -DeletePermanently -Confirm:$false -ErrorAction Stop | Out-Null
    }

    # New-VM rejects -Notes when deploying a content library item, so the
    # ownership note goes on with Set-VM straight after.
    $vm = New-VM `
        -Name $stagingName `
        -VMHost $vmHostObj `
        -Location $folderObj `
        -ContentLibraryItem $importedItem `
        -ErrorAction Stop

    # Include a timestamp in local time so the template's Notes preserve when it was created.
    $createdAt = Get-Date -Format "yyyy-MM-dd HH:mm:ss zzz"
    $sourceNote = if ($UseExistingLibraryItem) {
        if ($ExpectedOvaSha1) { "SHA1 $ExpectedOvaSha1" } else { "reused existing content library item" }
    }
    else {
        "SHA1 $sha1"
    }
    try {
        $vm = Set-VM -VM $vm -Notes "$ownershipNote`nTemplate created from $ovaFile ($sourceNote) at $createdAt" -Confirm:$false -ErrorAction Stop
    }
    catch {
        # Without the ownership note a retry would refuse to touch this VM, so
        # remove it now rather than leave it blocking the next run.
        Remove-VM -VM $vm -DeletePermanently -Confirm:$false -ErrorAction SilentlyContinue | Out-Null
        throw
    }

    # -DeletePermanently is required.  Without it Remove-Template only
    # unregisters the template from inventory and leaves its datastore folder
    # behind; vSphere then cannot reuse that folder name for the replacement and
    # appends _1, _2, ... instead.  That is what accumulated the
    # centos10s-base.tmpl_9 style directories on the datastore.  With staging,
    # the datastore folder keeps the staging name and alternates between
    # "<name>-staging" and "<name>-staging_1", since the old template still
    # holds one of them while the new VM deploys.
    #
    # Names are unique only per folder, so look only where this template will
    # live. A vCenter-wide lookup would also delete same-named templates in
    # other folders or datacenters.
    $existingTemplate = Get-Template -Name $templateName -Location $folderObj -NoRecursion -ErrorAction SilentlyContinue |
        Where-Object Name -eq $templateName
    if ($existingTemplate) {
        Write-Verbose "Removing existing template '$templateName' and its datastore files."
        Remove-Template -Template $existingTemplate -DeletePermanently -Confirm:$false -ErrorAction Stop | Out-Null
    }

    # Rename and convert in one call. If it fails, the staging VM keeps its
    # ownership note and the next run removes it.
    Set-VM -VM $vm -ToTemplate -Name $templateName -Confirm:$false | Out-Null

    Write-Host "Successfully created vSphere template '$templateName' in folder '$folder' from OVA '$ovaFile'."
}
catch {
    Write-Error "An error occurred during vSphere template creation: $_"
    exit 1
}
finally {
    try {
        Disconnect-VIServer -Confirm:$false -ErrorAction SilentlyContinue | Out-Null
    }
    catch {
        Write-Warning "Failed to disconnect from vCenter Server: $_"
    }
}

