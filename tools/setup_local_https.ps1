param([switch]$TrustCurrentUser, [switch]$VerifyOnly, [switch]$Renew)
$ErrorActionPreference = 'Stop'
$repoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$privateRoot = [IO.Path]::GetFullPath((Join-Path $repoRoot '.local-operations\day21'))
if (-not $privateRoot.StartsWith($repoRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) { throw 'Local setup path escaped project.' }
$names = @('server.key.pem','server.cert.pem','ca.cert.pem','csrf.key','browser.env','tls-info.json')
if ($Renew -and $VerifyOnly) { throw 'Choose either -Renew or -VerifyOnly.' }
if ($Renew) {
    # Set the old files aside instead of deleting them, so a failed renewal is recoverable.
    $existing = @($names | Where-Object { Test-Path -LiteralPath (Join-Path $privateRoot $_) })
    if ($existing.Count -gt 0) {
        $retired = Join-Path $privateRoot ('retired-' + [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ'))
        [void][IO.Directory]::CreateDirectory($retired)
        foreach ($name in $existing) { Move-Item -LiteralPath (Join-Path $privateRoot $name) -Destination (Join-Path $retired $name) }
    }
}
$present = @($names | Where-Object { Test-Path -LiteralPath (Join-Path $privateRoot $_) })
if ($present.Count -ne 0 -and $present.Count -ne $names.Count) { throw 'Partial local HTTPS configuration exists; it was not overwritten.' }
if ($VerifyOnly -and $present.Count -ne $names.Count) { throw 'Local HTTPS configuration is missing.' }
if ($present.Count -eq 0) {
    [void][IO.Directory]::CreateDirectory($privateRoot)
    # Private material is readable only by this Windows identity and SYSTEM.
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetAccessRuleProtection($true, $false)
    $inherit = [Security.AccessControl.InheritanceFlags]'ContainerInherit,ObjectInherit'
    $propagation = [Security.AccessControl.PropagationFlags]::None
    $allow = [Security.AccessControl.AccessControlType]::Allow
    $userSid = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $systemSid = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($userSid, 'FullControl', $inherit, $propagation, $allow))
    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($systemSid, 'FullControl', $inherit, $propagation, $allow))
    # Set-Acl also rewrites the audit section and needs elevation when the folder already exists.
    [IO.FileSystemAclExtensions]::SetAccessControl([IO.DirectoryInfo]::new($privateRoot), $acl)
    $caKey = [Security.Cryptography.RSA]::Create(3072)
    $serverKey = [Security.Cryptography.RSA]::Create(3072)
    try {
        $hash = [Security.Cryptography.HashAlgorithmName]::SHA256
        $padding = [Security.Cryptography.RSASignaturePadding]::Pkcs1
        $caRequest = [Security.Cryptography.X509Certificates.CertificateRequest]::new('CN=StockTracker V2 local development CA', $caKey, $hash, $padding)
        $caRequest.CertificateExtensions.Add([Security.Cryptography.X509Certificates.X509BasicConstraintsExtension]::new($true,$false,0,$true))
        $caUsage = [Security.Cryptography.X509Certificates.X509KeyUsageFlags]::KeyCertSign -bor [Security.Cryptography.X509Certificates.X509KeyUsageFlags]::CrlSign
        $caRequest.CertificateExtensions.Add([Security.Cryptography.X509Certificates.X509KeyUsageExtension]::new($caUsage,$true))
        $caRequest.CertificateExtensions.Add([Security.Cryptography.X509Certificates.X509SubjectKeyIdentifierExtension]::new($caRequest.PublicKey,$false))
        $start = [DateTimeOffset]::UtcNow.AddMinutes(-5)
        $end = [DateTimeOffset]::UtcNow.AddDays(30)
        $caCertificate = $caRequest.CreateSelfSigned($start,$end)
        try {
            $serverRequest = [Security.Cryptography.X509Certificates.CertificateRequest]::new('CN=localhost', $serverKey, $hash, $padding)
            $serverRequest.CertificateExtensions.Add([Security.Cryptography.X509Certificates.X509BasicConstraintsExtension]::new($false,$false,0,$true))
            $usage = [Security.Cryptography.X509Certificates.X509KeyUsageFlags]::DigitalSignature -bor [Security.Cryptography.X509Certificates.X509KeyUsageFlags]::KeyEncipherment
            $serverRequest.CertificateExtensions.Add([Security.Cryptography.X509Certificates.X509KeyUsageExtension]::new($usage,$true))
            $oids = [Security.Cryptography.OidCollection]::new()
            [void]$oids.Add([Security.Cryptography.Oid]::new('1.3.6.1.5.5.7.3.1'))
            $serverRequest.CertificateExtensions.Add([Security.Cryptography.X509Certificates.X509EnhancedKeyUsageExtension]::new($oids,$true))
            $san = [Security.Cryptography.X509Certificates.SubjectAlternativeNameBuilder]::new()
            $san.AddDnsName('localhost')
            $san.AddIpAddress([Net.IPAddress]::Parse('127.0.0.1'))
            $san.AddIpAddress([Net.IPAddress]::Parse('::1'))
            $serverRequest.CertificateExtensions.Add($san.Build())
            $serial = [Security.Cryptography.RandomNumberGenerator]::GetBytes(16)
            $serial[0] = $serial[0] -band 0x7f
            $serverCertificate = $serverRequest.Create($caCertificate,$start,$end.AddMinutes(-1),$serial)
            try {
                [IO.File]::WriteAllText((Join-Path $privateRoot 'server.key.pem'),$serverKey.ExportPkcs8PrivateKeyPem())
                [IO.File]::WriteAllText((Join-Path $privateRoot 'server.cert.pem'),$serverCertificate.ExportCertificatePem())
                [IO.File]::WriteAllText((Join-Path $privateRoot 'ca.cert.pem'),$caCertificate.ExportCertificatePem())
                [IO.File]::WriteAllBytes((Join-Path $privateRoot 'csrf.key'),[Security.Cryptography.RandomNumberGenerator]::GetBytes(64))
                $keyPath = Join-Path $privateRoot 'csrf.key'
                $configText = 'BROWSER_ORIGIN=https://localhost:5173' + [char]10 + "BROWSER_CSRF_KEY_FILE=$keyPath" + [char]10
                [IO.File]::WriteAllText((Join-Path $privateRoot 'browser.env'),$configText)
                $info = @{ ca_thumbprint=$caCertificate.Thumbprint; expires_utc=$end.UtcDateTime.ToString('o'); origin='https://localhost:5173'; hosts=@('localhost','127.0.0.1','::1') } | ConvertTo-Json
                [IO.File]::WriteAllText((Join-Path $privateRoot 'tls-info.json'),$info)
            } finally { $serverCertificate.Dispose() }
        } finally { $caCertificate.Dispose() }
    } finally { $caKey.Dispose(); $serverKey.Dispose() }
    # CA private key was never exported and is discarded, preventing later issuance.
}
$publicCa = [Security.Cryptography.X509Certificates.X509Certificate2]::CreateFromPem([IO.File]::ReadAllText((Join-Path $privateRoot 'ca.cert.pem')))
$leaf = [Security.Cryptography.X509Certificates.X509Certificate2]::CreateFromPem([IO.File]::ReadAllText((Join-Path $privateRoot 'server.cert.pem')))
try {
    $store = [Security.Cryptography.X509Certificates.X509Store]::new('Root','CurrentUser')
    try {
        $store.Open([Security.Cryptography.X509Certificates.OpenFlags]::ReadWrite)
        if ($TrustCurrentUser) { $store.Add($publicCa) }
        $trusted = $store.Certificates.Find([Security.Cryptography.X509Certificates.X509FindType]::FindByThumbprint,$publicCa.Thumbprint,$false).Count -eq 1
    } finally { $store.Close(); $store.Dispose() }
    $chain = [Security.Cryptography.X509Certificates.X509Chain]::new()
    try {
        $chain.ChainPolicy.TrustMode = [Security.Cryptography.X509Certificates.X509ChainTrustMode]::CustomRootTrust
        [void]$chain.ChainPolicy.CustomTrustStore.Add($publicCa)
        $chain.ChainPolicy.RevocationMode = [Security.Cryptography.X509Certificates.X509RevocationMode]::NoCheck
        if (-not $chain.Build($leaf)) { throw 'Local certificate chain validation failed.' }
    } finally { $chain.Dispose() }
    if (($TrustCurrentUser -or $VerifyOnly) -and -not $trusted) { throw 'Local CA is not trusted in CurrentUser Root.' }
    if ([IO.File]::ReadAllBytes((Join-Path $privateRoot 'csrf.key')).Length -ne 64) { throw 'Local CSRF key has invalid size.' }
    Write-Output "Local HTTPS certificate chain valid. CurrentUser CA trust: $trusted."
    Write-Output 'Origin: https://localhost:5173. Private material remains ignored and was not printed.'
    Write-Output ('Local CA thumbprint (public): ' + $publicCa.Thumbprint)
} finally { $publicCa.Dispose(); $leaf.Dispose() }
