param(
    [Parameter(Mandatory = $true)][string]$Evidence,
    [Parameter(Mandatory = $true)][ValidateSet('X64', 'Arm64')][string]$Architecture
)
$ErrorActionPreference = 'Stop'
# Independent expected byte witnesses; never infer expectations from probe output.
function Get-Digest([byte[]]$Bytes) {
    return [Convert]::ToHexString([System.Security.Cryptography.SHA256]::HashData($Bytes))
}
$payload = [byte[]]::new(65543)
for ($i = 0; $i -lt $payload.Length; $i++) {
    $payload[$i] = [byte](($i * 31 + 7) -band 255)
}
$first = Get-Digest $payload
$second = Get-Digest ([byte[]]@(1, 2, 3))
$winner = Get-Digest ([byte[]]@(7, 8))
$expected = @(
    "file|prepared|$first"
    "pack-sha256|prepared|$first|$second"
    "pack-blake3|prepared|$first|$second"
    "collision|reconciliation|$winner"
    'wrong-descriptor|reconciliation|retained'
    'same-byte-replacement|reconciliation|distinct-object'
    'cancel-before-parent-flush|reconciliation|retained'
    'native-open-missing|rejected|no-ownership'
    "v1-sha256-portable|raw+zstd|$first|$second|copy=2|locations=4|reject=4"
    "v1-blake3-portable|raw+zstd|$first|$second|copy=2|locations=4|reject=4"
    "v1-sha256-optin|raw+zstd|$first|$second|copy=2|locations=4|reject=4"
    "v1-blake3-optin|raw+zstd|$first|$second|copy=2|locations=4|reject=4"
)
foreach ($mode in @('jit', 'aot')) {
    $actual = @(Get-Content -LiteralPath (Join-Path $Evidence "$mode.txt"))
    if ($actual.Count -ne $expected.Count) { throw "$mode case count differs" }
    for ($i = 0; $i -lt $expected.Count; $i++) {
        if ($actual[$i] -cne $expected[$i]) { throw "$mode case $i differs" }
    }
    $log = @(Get-Content -LiteralPath (Join-Path $Evidence "$mode.log"))
    $dynamic = if ($mode -eq 'jit') { 'True' } else { 'False' }
    $header = "mode=$mode; architecture=$Architecture; dynamic=$dynamic"
    if (@($log | Where-Object { $_ -ceq $header }).Count -ne 1) { throw "$mode runtime mode or ABI differs" }
    foreach ($suite in @('sha256', 'blake3')) {
        if (@($log | Where-Object { $_ -cmatch "^pack-$suite; physical-sha256=[0-9A-F]{64}$" }).Count -ne 1) {
            throw "$mode physical digest witness missing for $suite"
        }
        foreach ($selector in @('portable', 'optin')) {
            $backend = if ($selector -eq 'portable') { 'portable' } elseif ($Architecture -eq 'X64') { '(portable|sse42-x64)' } else { '(portable|arm64-crc)' }
            $pattern = "^v1-$suite-$selector; crc=$backend; physical-sha256=[0-9A-F]{64}; copy-sha256=[0-9A-F]{64}$"
            if (@($log | Where-Object { $_ -cmatch $pattern }).Count -ne 1) {
                throw "$mode v1 digest or CRC backend witness missing for $suite $selector"
            }
        }
    }
    if (@($log | Where-Object { $_ -cmatch '^native-open; operation=(open|CreateFileW); domain=(errno|Win32); error=[23]$' }).Count -ne 1) {
        throw "$mode native error witness missing"
    }
}
if ((Get-FileHash -LiteralPath (Join-Path $Evidence 'jit.txt')).Hash -cne
    (Get-FileHash -LiteralPath (Join-Path $Evidence 'aot.txt')).Hash) {
    throw 'JIT/AOT normalized evidence bytes differ'
}
Write-Host "PASS: 12/12 exact expected cases in each runtime; identical normalized evidence on $Architecture."
