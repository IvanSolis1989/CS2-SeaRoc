[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$GamePath,
    [Parameter(Mandatory)][string]$OrdinaryBridge,
    [Parameter(Mandatory)][string]$ExperimentalBridge
)

$ErrorActionPreference = 'Stop'
$managed = Join-Path $GamePath 'Cities2_Data/Managed'
[void][Reflection.Assembly]::LoadFrom((Resolve-Path -LiteralPath (Join-Path $managed 'Colossal.Mono.Cecil.dll')).Path)

function Get-BridgeAssembly([string]$referencePath) {
    [Colossal.Mono.Cecil.AssemblyDefinition]::ReadAssembly((Resolve-Path -LiteralPath $referencePath).Path)
}

function Get-BridgeMethod($assembly, [string]$typeName, [string]$methodName) {
    $matching = @($assembly.MainModule.GetType($typeName).Methods | Where-Object Name -eq $methodName)
    if ($matching.Count -ne 1) { throw "Expected one bridge method $typeName.$methodName" }
    return $matching[0]
}

$ordinary = Get-BridgeAssembly $OrdinaryBridge
$experimental = Get-BridgeAssembly $ExperimentalBridge
try {
    $normalGate = Get-BridgeMethod $ordinary 'CS2MCP.BridgeSystem' 'get_TrafficTestProfileStatus'
    $testGate = Get-BridgeMethod $experimental 'CS2MCP.BridgeSystem' 'get_TrafficTestProfileStatus'
    if (($normalGate.Body.Instructions.OpCode.Name -join ',') -ne 'ldc.i4.0,ret' -or
        !($testGate.Body.Instructions | Where-Object { $_.Operand -match 'NextTrafficTestProfile::ReadStatus' })) {
        throw 'Only the experimental build may read a profile to activate new traffic writes.'
    }
    $normalLoad = Get-BridgeMethod $ordinary 'CS2MCP.Mod' 'OnLoad'
    $testLoad = Get-BridgeMethod $experimental 'CS2MCP.Mod' 'OnLoad'
    if ($ordinary.MainModule.GetType('CS2MCP.NextTrafficDirectWriteSystem') -or
        !($testLoad.Body.Instructions | Where-Object { $_.Operand -match 'UpdateBefore<CS2MCP.NextTrafficDirectWriteSystem,Game.Tools.ToolOutputSystem>' })) {
        throw 'Only the experimental build may contain and schedule the direct lane writer, before lanes are regenerated.'
    }
    $normalUpdate = Get-BridgeMethod $ordinary 'CS2MCP.BridgeSystem' 'OnUpdate'
    $testUpdate = Get-BridgeMethod $experimental 'CS2MCP.BridgeSystem' 'OnUpdate'
    if (($normalUpdate.Body.Instructions | Where-Object { $_.Operand -match 'PumpNextTlePhaseChange' }) -or
        !($testUpdate.Body.Instructions | Where-Object { $_.Operand -match 'PumpNextTlePhaseChange' })) {
        throw 'Only the experimental build may pump the additional signal phase work.'
    }
    $normalRouteGate = Get-BridgeMethod $ordinary 'CS2MCP.RequestHandlers' 'ReadNextTrafficWriteGate'
    $testRouteGate = Get-BridgeMethod $experimental 'CS2MCP.RequestHandlers' 'ReadNextTrafficWriteGate'
    $route = Get-BridgeMethod $experimental 'CS2MCP.RequestHandlers' 'Route'
    function Get-RecoveryFlag($method) {
        ($method.Body.Instructions | Where-Object { $_.Operand -match 'NextTrafficWriteGate::.ctor' }).Previous.OpCode.Name
    }
    if ((Get-RecoveryFlag $normalRouteGate) -ne 'ldc.i4.0' -or (Get-RecoveryFlag $testRouteGate) -ne 'ldc.i4.1' -or
        !($route.Body.Instructions | Where-Object { $_.Operand -match 'NextTrafficWriteGate::BlocksRoute' })) {
        throw 'Only the experimental build may load a save out of an unknown traffic outcome.'
    }
    $testSaveGuard = Get-BridgeMethod $experimental 'CS2MCP.RequestHandlers' 'VerifyQueuedTrafficSave'
    $normalSaveGuard = Get-BridgeMethod $ordinary 'CS2MCP.RequestHandlers' 'VerifyQueuedTrafficSave'
    $saveStateMachine = $experimental.MainModule.GetType('CS2MCP.RequestHandlers').NestedTypes |
        Where-Object Name -like '<RunSave>d__*'
    $queuedSave = $saveStateMachine.Methods | Where-Object Name -eq 'MoveNext'
    $saveRelevant = @($queuedSave.Body.Instructions | Where-Object {
        $_.Operand -match 'VerifyQueuedTrafficSave|GameManager::Save\('
    } | ForEach-Object { [string]$_.Operand })
    if (($normalSaveGuard.Body.Instructions | Where-Object { $_.Operand -match 'NextTrafficWriteGate::BlocksRoute' }) -or
        !($testSaveGuard.Body.Instructions | Where-Object { $_.Operand -match 'NextTrafficWriteGate::BlocksRoute' }) -or
        $saveRelevant.Count -ne 3 -or $saveRelevant[0] -notmatch 'VerifyQueuedTrafficSave' -or
        $saveRelevant[1] -notmatch 'VerifyQueuedTrafficSave' -or $saveRelevant[2] -notmatch 'GameManager::Save\(') {
        throw 'The isolated queued save must check the live fence before starting and again before native saving.'
    }
    $load = Get-BridgeMethod $experimental 'CS2MCP.RequestHandlers' 'LoadGameSave'
    if (!($load.Body.Instructions | Where-Object { $_.Operand -match 'CanLoadThroughNextTrafficFence' }) -or
        !($load.Body.Instructions | Where-Object { $_.Operand -match 'SessionRules::RefuseLoad' })) {
        throw 'Recovery loading must preserve the original save/identity checks.'
    }
    $studyStages = Get-BridgeMethod $experimental 'CS2MCP.NextTrafficTleStages' 'Register'
    if (($normalLoad.Body.Instructions | Where-Object { $_.Operand -match 'NextTrafficTleStages::Register' }) -or
        !($testLoad.Body.Instructions | Where-Object { $_.Operand -match 'NextTrafficTleStages::Register' }) -or
        !($studyStages.Body.Instructions | Where-Object { $_.Operand -match 'UpdateAfter.*ModificationBarrier4\W' }) -or
        !($studyStages.Body.Instructions | Where-Object { $_.Operand -match 'UpdateAfter.*ModificationBarrier4B' })) {
        throw 'Only experimental startup may register the two actual TLE native modification stages.'
    }
    'PASS 7 compiled-isolation checks. Assemblies were inspected as data, without game execution.'
} finally {
    $ordinary.Dispose()
    $experimental.Dispose()
}
