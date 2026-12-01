#!/usr/bin/pwsh
# tests/vsphere-mocks.ps1
# vim: set tabstop=4 shiftwidth=4 expandtab:

# Exercise the real import helpers with local stand-ins for every PowerCLI call.
param(
    [string]$Script,
    [string]$Ova,
    [string]$Server,
    [string]$FailAt = '',
    [switch]$Existing,
    [string]$Description = '',
    [string]$ExpectedOvaSha1 = '',
    [switch]$UseExistingLibraryItem,
    [ValidateSet('', 'other-folder', 'unrelated', 'owned')]
    [string]$VmCollision = '',
    [switch]$ExistingTemplate,
    [switch]$DropNotes
)

function Connect-VIServer { [CmdletBinding()] param($Server, $Credential) }
function Disconnect-VIServer { [CmdletBinding()] param($Confirm) }
function Get-ContentLibrary {
    [CmdletBinding()] param($Name)
    [pscustomobject]@{ Name = $Name }
}
function Get-ContentLibraryItem {
    [CmdletBinding()] param($ContentLibrary, $Name)
    if ($Existing) { [pscustomobject]@{ Name = $Name; Description = $Description; ItemType = 'OVA' } }
}
function Remove-ContentLibraryItem {
    [CmdletBinding()] param($ContentLibraryItem, $Confirm)
}
function New-ContentLibraryItem {
    [CmdletBinding()] param($ContentLibrary, $Name, $DisableOvfCertificateChecks, $Files, $ItemType, $Notes, $Confirm)
    Add-Content -LiteralPath "$Ova.uploads" -Value $Server
    if ($FailAt -eq 'upload') { Write-Error 'simulated upload failure'; return }
    $kept = if ($DropNotes) { '' } else { $Notes }
    [pscustomobject]@{ Name = $Name; Description = $kept }
}
function Set-ContentLibraryItem {
    [CmdletBinding()] param($ContentLibraryItem, $Notes)
    $kept = if ($DropNotes) { '' } else { $Notes }
    [pscustomobject]@{ Name = $ContentLibraryItem.Name; Description = $kept }
}
function Get-Folder {
    [CmdletBinding()] param($Name, $Type)
    # Like vCenter: the folder sits under the datacenter's hidden 'vm' folder.
    [pscustomobject]@{
        Name = $Name
        ExtensionData = [pscustomobject]@{ Parent = [pscustomobject]@{ Type = 'Folder'; Value = 'group-v1' } }
    }
}
function Get-View {
    [CmdletBinding()] param($Id, $Property)
    if ($Id.Type -ne 'Folder') { Write-Error "Get-View mock: unexpected $($Id.Type)"; return }
    [pscustomobject]@{ Parent = [pscustomobject]@{ Type = 'Datacenter'; Value = 'datacenter-1' } }
}
function Get-VIObjectByVIView {
    [CmdletBinding()] param($MORef)
    if ($MORef.Type -ne 'Datacenter') { Write-Error "Get-VIObjectByVIView mock: unexpected $($MORef.Type)"; return }
    [pscustomobject]@{ Name = 'Datacenter' }
}
function Get-VMHost {
    [CmdletBinding()] param($Name, $Location)
    [pscustomobject]@{
        Name = $Name
        ConnectionState = 'Connected'
        ExtensionData = @{ Runtime = @{ InMaintenanceMode = $false } }
    }
}
function Get-Template {
    [CmdletBinding()] param($Name, $Location, [switch]$NoRecursion)
    if ($ExistingTemplate -and $Location.Name -eq 'Templates') { [pscustomobject]@{ Name = $Name } }
}
function Remove-Template {
    [CmdletBinding()] param($Template, [switch]$DeletePermanently, $Confirm)
    Write-Host "MOCK REMOVE TEMPLATE: $($Template.Name)"
}
function Get-VM {
    [CmdletBinding()] param($Name, $Location, [switch]$NoRecursion)
    if ($VmCollision -eq 'other-folder' -and $Location.Name -ne 'Templates') {
        [pscustomobject]@{ Name = $Name; PowerState = 'PoweredOff'; Notes = 'Application VM' }
    }
    if ($VmCollision -in 'unrelated', 'owned' -and $Location.Name -eq 'Templates') {
        $notes = if ($VmCollision -eq 'owned') { 'DIB7 template staging: SharedLibrary/test-template' } else { 'Application VM' }
        [pscustomobject]@{ Name = $Name; PowerState = 'PoweredOff'; Notes = $notes }
    }
}
function Remove-VM {
    [CmdletBinding()] param($VM, [switch]$DeletePermanently, $Confirm)
    Write-Host "MOCK REMOVE: $($VM.Notes)"
}
function New-VM {
    [CmdletBinding()] param($Name, $VMHost, $ContentLibraryItem, $Location, $Notes)
    if ($ContentLibraryItem -and $PSBoundParameters.ContainsKey('Notes')) {
        Write-Error 'Notes parameter is not applicable when deploying an OVF Template.'; return
    }
    if ($FailAt -eq 'placement' -or $Location.Name -ne 'Templates') {
        Write-Error 'simulated placement failure'; return
    }
    Write-Host "MOCK NEW VM: $Name"
    [pscustomobject]@{ Name = $Name }
}
function Set-VM {
    [CmdletBinding()] param($VM, $Notes, $Confirm, [switch]$ToTemplate, $Name)
    if ($ToTemplate -and $FailAt -eq 'template') { Write-Error 'simulated template failure'; return }
    if ($Notes -and $FailAt -eq 'notes') { Write-Error 'simulated notes failure'; return }
    if ($ToTemplate) { Write-Host "MOCK TO TEMPLATE: $($VM.Name) -> $Name" }
    $VM
}
$env:vcenter_hostname = $Server
$env:vcenter_username = 'test-user'
$env:vcenter_password = 'test-password'
$arguments = @{ library = 'SharedLibrary'; ova = $Ova }
if ($Script -like '*-template.ps1') {
    $arguments.templateName = 'test-template'
    $arguments.folder = 'Templates'
    if ($UseExistingLibraryItem) { $arguments.UseExistingLibraryItem = $true }
}
if ($ExpectedOvaSha1) { $arguments.ExpectedOvaSha1 = $ExpectedOvaSha1 }
& $Script @arguments

