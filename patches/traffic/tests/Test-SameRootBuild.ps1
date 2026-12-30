[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$GamePath,
    [Parameter(Mandatory)][string]$OrdinaryBridge,
    [Parameter(Mandatory)][string]$SeparateRootBridge,
    [Parameter(Mandatory)][string]$SameRootBridge
)

$ErrorActionPreference = 'Stop'
$managed = Join-Path $GamePath 'Cities2_Data/Managed'
[void][Reflection.Assembly]::LoadFrom((Resolve-Path -LiteralPath (Join-Path $managed 'Colossal.Mono.Cecil.dll')).Path)
function Read-Bridge($path) {
    [Colossal.Mono.Cecil.AssemblyDefinition]::ReadAssembly((Resolve-Path -LiteralPath $path).Path)
}
function Method-Body($assembly, $type, $name) {
    @($assembly.MainModule.GetType($type).Methods | Where-Object Name -eq $name)[0].Body.Instructions
}

$ordinary = Read-Bridge $OrdinaryBridge
$separate = Read-Bridge $SeparateRootBridge
$same = Read-Bridge $SameRootBridge
try {
    $ordinaryMode = Method-Body $ordinary 'CS2MCP.BridgeSystem' 'get_NextTrafficSameRootBuild'
    $separateMode = Method-Body $separate 'CS2MCP.BridgeSystem' 'get_NextTrafficSameRootBuild'
    $sameMode = Method-Body $same 'CS2MCP.BridgeSystem' 'get_NextTrafficSameRootBuild'
    if (($ordinaryMode.OpCode.Name -join ',') -ne 'ldc.i4.0,ret' -or
        ($separateMode.OpCode.Name -join ',') -ne 'ldc.i4.0,ret' -or
        ($sameMode.OpCode.Name -join ',') -ne 'ldc.i4.1,ret') {
        throw 'Only the explicitly compiled same-root build may select this mode.'
    }
    $statusSame = Method-Body $same 'CS2MCP.BridgeSystem' 'get_TrafficTestProfileStatus'
    $statusSeparate = Method-Body $separate 'CS2MCP.BridgeSystem' 'get_TrafficTestProfileStatus'
    if (!($statusSame | Where-Object { $_.Operand -match 'ReadNextTrafficSameRootStatus' }) -or
        ($statusSame | Where-Object { $_.Operand -match 'NextTrafficTestProfile::ReadStatus' }) -or
        !($statusSeparate | Where-Object { $_.Operand -match 'NextTrafficTestProfile::ReadStatus' })) {
        throw 'Schema-1 storage assignment cannot authorize the same-root artifact.'
    }
    $routing = Method-Body $same 'CS2MCP.RequestHandlers' 'Route'
    if (!($routing | Where-Object { $_.Operand -match 'AllowsSameRootTrafficRequest' })) {
        throw 'Same-root mode must guard ordinary routing before the profile is present.'
    }
    $save = Method-Body $same 'CS2MCP.RequestHandlers' 'SaveGame'
    $queuedSave = Method-Body $same 'CS2MCP.RequestHandlers' 'VerifyQueuedTrafficSave'
    if (!($save | Where-Object { $_.Operand -match 'CanWriteNextTrafficSave' }) -or
        !($queuedSave | Where-Object { $_.Operand -match 'CanWriteNextTrafficSave' })) {
        throw 'Both initial and actual queued write paths must recheck the physical save namespace.'
    }
    $restore = Method-Body $same 'CS2MCP.RequestHandlers' 'LoadGameSave'
    if (!($restore | Where-Object { $_.Operand -match 'TryReadNextTrafficOwnedSave' }) -or
        !($restore | Where-Object { $_.Operand -match 'SessionRules::RefuseLoad' })) {
        throw 'Recovery must bind the actual test checkpoint and retain original load checks.'
    }
    'PASS 5 compiled same-root protection checks. No game or user save was loaded.'
} finally {
    $ordinary.Dispose()
    $separate.Dispose()
    $same.Dispose()
}
