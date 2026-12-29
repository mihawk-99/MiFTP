# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

# Sign a private copy. A rehearsal never imports a root or writes to the release folder.

[CmdletBinding(DefaultParameterSetName = "Rehearsal")]
param(
    [Parameter(Mandatory)][string]$Binary,
    [Parameter(Mandatory, ParameterSetName = "Rehearsal")][switch]$Rehearse,
    [Parameter(Mandatory, ParameterSetName = "Publisher")][string]$PublisherOutput
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true
$inputFile = Get-Item -LiteralPath $Binary
if ($inputFile.Name -notmatch '^MiFTP-windows-(x86_64|arm64)\.exe$') {
    throw "Unexpected Windows package name"
}
$sdk = Join-Path ([Environment]::GetFolderPath('ProgramFilesX86')) 'Windows Kits\10\bin'
$tool = Get-ChildItem -Path "$sdk\10.*\x64\signtool.exe" -File |
    Sort-Object { [Version]$_.Directory.Parent.Name } -Descending | Select-Object -First 1
if (-not $tool) { throw "Install SignTool from the Windows SDK" }

function New-MiFTPRehearsalPfx([string]$Password) {
    $rsa = [System.Security.Cryptography.RSA]::Create(2048)
    try {
        $request = [System.Security.Cryptography.X509Certificates.CertificateRequest]::new(
            "CN=MiFTP temporary signing test", $rsa, [System.Security.Cryptography.HashAlgorithmName]::SHA256,
            [System.Security.Cryptography.RSASignaturePadding]::Pkcs1)
        $usage = [System.Security.Cryptography.OidCollection]::new()
        [void]$usage.Add([System.Security.Cryptography.Oid]::new("1.3.6.1.5.5.7.3.3"))
        $request.CertificateExtensions.Add(
            [System.Security.Cryptography.X509Certificates.X509EnhancedKeyUsageExtension]::new($usage, $true))
        $now = [DateTimeOffset]::UtcNow
        $test = $request.CreateSelfSigned($now.AddMinutes(-5), $now.AddHours(1))
        try { return ,$test.Export([System.Security.Cryptography.X509Certificates.X509ContentType]::Pfx, $Password) }
        finally { $test.Dispose() }
    }
    finally { $rsa.Dispose() }
}

function Test-MiFTPAuthenticode([string]$Path, [string]$Thumbprint) {
    # Verify the embedded signature even during a deliberately untrusted
    # rehearsal. Production also requires Windows trust and a timestamp.
    Add-Type -AssemblyName System.Security.Cryptography.Pkcs
    $bytes = [IO.File]::ReadAllBytes($Path)
    $pe = [BitConverter]::ToInt32($bytes, 0x3c)
    if ([BitConverter]::ToUInt16($bytes, $pe + 24) -ne 0x20b) { throw "Expected a PE32+ executable" }
    $securityTable = $pe + 24 + 112 + 8 * 4
    $start = [BitConverter]::ToInt32($bytes, $securityTable)
    $size = [BitConverter]::ToInt32($bytes, $securityTable + 4)
    if ($start -le 0 -or $size -le 8 -or ($start + $size) -ne $bytes.Length) {
        throw "Missing or incomplete Authenticode certificate table"
    }
    $payload = [byte[]]::new($size - 8)
    [Buffer]::BlockCopy($bytes, $start + 8, $payload, 0, $payload.Length)
    $message = [System.Security.Cryptography.Pkcs.SignedCms]::new()
    $message.Decode($payload)
    $message.CheckSignature($true)
    if ($message.SignerInfos.Count -ne 1 -or $message.SignerInfos[0].Certificate.Thumbprint -ne $Thumbprint) {
        throw "Unexpected Authenticode signer"
    }
    $result = Get-AuthenticodeSignature -LiteralPath $Path
    if ($result.SignerCertificate.Thumbprint -ne $Thumbprint -or $result.Status -eq "HashMismatch") {
        throw "Windows could not confirm the image signature"
    }
    if (-not $Rehearse) {
        & $tool.FullName verify /pa /all /tw $Path
        if ($result.Status -ne "Valid" -or -not $result.TimeStamperCertificate) {
            throw "A trusted publisher and timestamp are required"
        }
    }
}

if ($Rehearse) {
    $password = [Guid]::NewGuid().ToString("N")
    $pfx = New-MiFTPRehearsalPfx $password
}
else {
    if (-not $env:WINDOWS_CERT_PFX_BASE64 -or -not $env:WINDOWS_CERT_PASSWORD -or
        $env:WINDOWS_CERT_SHA256 -notmatch '^[A-Fa-f0-9]{64}$') { throw "Missing Windows publisher inputs" }
    $pfx = [Convert]::FromBase64String($env:WINDOWS_CERT_PFX_BASE64)
    $password = $env:WINDOWS_CERT_PASSWORD
    $env:WINDOWS_CERT_PFX_BASE64 = $null
    $env:WINDOWS_CERT_PASSWORD = $null
}

$folder = [IO.Directory]::CreateTempSubdirectory("miftp-sign-")
$copy = Join-Path $folder.FullName $inputFile.Name
try {
    $store = [System.Security.Cryptography.X509Certificates.X509Store]::new("My", "CurrentUser")
    $cert = $null
    $added = $false
    try {
        Copy-Item -LiteralPath $inputFile.FullName -Destination $copy
        $cert = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new(
            $pfx, $password, [System.Security.Cryptography.X509Certificates.X509KeyStorageFlags]::UserKeySet)
        if (-not $cert.HasPrivateKey) { throw "Missing signing key" }
        $hash = $cert.GetCertHashString([System.Security.Cryptography.HashAlgorithmName]::SHA256)
        if (-not $Rehearse -and $hash -ne $env:WINDOWS_CERT_SHA256) { throw "Wrong publisher certificate" }
        $store.Open([System.Security.Cryptography.X509Certificates.OpenFlags]::ReadWrite)
        if ($store.Certificates.Contains($cert)) { throw "Signing certificate already installed on runner" }
        $store.Add($cert)
        $added = $true
        $timestamp = @()
        if (-not $Rehearse) { $timestamp = @("/tr", "http://timestamp.digicert.com", "/td", "SHA256") }
        & $tool.FullName sign /fd SHA256 /sha1 $cert.Thumbprint @timestamp $copy
        Test-MiFTPAuthenticode $copy $cert.Thumbprint
    }
    finally {
        try {
            if ($added) { $store.Remove($cert) }
        }
        finally {
            $store.Dispose()
            if ($cert) { $cert.Dispose() }
            [Array]::Clear($pfx, 0, $pfx.Length)
            $password = $null
        }
    }
    if ($Rehearse) {
        # Exercise the signed image only after removing the disposable key.
        # The publisher path has a separate job without signing credentials.
        $python = (Get-Command python -CommandType Application | Select-Object -First 1).Source
        & $python (Join-Path $PSScriptRoot "portable_test.py") --native --secure $copy
        Write-Output "PASS $($inputFile.Name) signed launch, native desktop and secure transfer rehearsal"
    }
    else {
        [void][IO.Directory]::CreateDirectory($PublisherOutput)
        Copy-Item -LiteralPath $copy -Destination (Join-Path $PublisherOutput $inputFile.Name)
    }
}
finally {
    $folder.Delete($true)
}
