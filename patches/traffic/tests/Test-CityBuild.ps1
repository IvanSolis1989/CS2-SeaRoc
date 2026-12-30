[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$GamePath,
    [Parameter(Mandatory)][string]$OrdinaryBridge,
    [Parameter(Mandatory)][string]$SeparateRootBridge,
    [Parameter(Mandatory)][string]$SameRootBridge,
    [Parameter(Mandatory)][string]$CityBridge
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
function Called-Methods($assembly, $type, $name) {
    Method-Body $assembly $type $name | Where-Object { $_.OpCode.Name -in 'call', 'callvirt', 'newobj' } |
        ForEach-Object { "$($_.Operand.DeclaringType.Name)::$($_.Operand.Name)" }
}
# Instructions without offsets, jumps by position; leaves out "m_Handlers.X();" for every X that matches.
function Method-Text($instructions, $without) {
    $kept = [Collections.Generic.List[object]]::new([object[]]@($instructions))
    foreach ($call in @($instructions | Where-Object { $_.OpCode.Name -eq 'callvirt' -and $_.Operand.Name -match $without })) {
        $first = $kept.IndexOf($call) - 2
        if ("$($kept[$first].OpCode.Name) $($kept[$first + 1].Operand.Name)" -ne 'ldarg.0 m_Handlers') { throw 'Unexpected call shape.' }
        $kept.RemoveRange($first, 3)
    }
    $lines = foreach ($instruction in $kept) {
        $operand = if ($instruction.Operand -is [Colossal.Mono.Cecil.Cil.Instruction]) { $kept.IndexOf($instruction.Operand) } else { $instruction.Operand }
        "$($instruction.OpCode.Name -replace '\.s$', '') $operand"
    }
    $lines -join "`n"
}
function Bridge-Methods($assembly) {
    $bodies = @{}
    $types = [Collections.Generic.Queue[object]]::new([object[]]$assembly.MainModule.Types)
    while ($types.Count) {
        $type = $types.Dequeue()
        foreach ($nested in $type.NestedTypes) { $types.Enqueue($nested) }
        foreach ($method in $type.Methods) {
            $bodies[$method.FullName] = if ($method.HasBody) { [string]::Join("`n", $method.Body.Instructions) } else { '' }
        }
    }
    $bodies
}

$ordinary = Read-Bridge $OrdinaryBridge
$separate = Read-Bridge $SeparateRootBridge
$same = Read-Bridge $SameRootBridge
$city = Read-Bridge $CityBridge
try {
    foreach ($build in @($ordinary, $separate, $same, $city)) {
        $expected = if ($build -eq $city) { 'ldc.i4.1,ret' } else { 'ldc.i4.0,ret' }
        if (((Method-Body $build 'CS2MCP.BridgeSystem' 'get_NextTrafficCityBuild').OpCode.Name -join ',') -ne $expected) {
            throw 'Only the explicitly compiled city build may select this mode.'
        }
    }
    if (((Method-Body $city 'CS2MCP.BridgeSystem' 'get_NextTrafficSameRootBuild').OpCode.Name -join ',') -ne 'ldc.i4.0,ret') {
        throw 'The city build must not carry the same-root route, save, load, camera or timed-run limits.'
    }

    $status = (Method-Body $city 'CS2MCP.BridgeSystem' 'get_TrafficTestProfileStatus' | Where-Object Operand | ForEach-Object { [string]$_.Operand }) -join "`n"
    if ($status -notmatch 'BridgeSystem::m_Server' -or $status -notmatch 'get_IsLoading' -or $status -notmatch 'get_CityLoaded' -or
        $status -match 'NextTrafficTestProfile::|SameRoot|EnvPath|LastInstigatorGuid') {
        throw 'City authority is a loaded city, no load in progress and a running bridge, without any profile file or save identity.'
    }

    $capabilities = @{}
    foreach ($entry in @{ ordinary = $ordinary; separate = $separate; same = $same; city = $city }.GetEnumerator()) {
        $capabilities[$entry.Key] = @(Method-Body $entry.Value 'CS2MCP.Mod' '.cctor' | Where-Object { $_.OpCode.Name -eq 'ldstr' -and
            $_.Operand -match '^nextTraffic(IsolatedProfile|DirectWrite|City)V1$' } | ForEach-Object Operand | Sort-Object) -join ','
    }
    if ($capabilities.ordinary -ne '' -or $capabilities.city -ne 'nextTrafficCityV1,nextTrafficDirectWriteV1' -or
        $capabilities.separate -ne 'nextTrafficDirectWriteV1,nextTrafficIsolatedProfileV1' -or $capabilities.same -ne $capabilities.separate) {
        throw "Unexpected traffic capabilities: $($capabilities | ConvertTo-Json -Compress)"
    }

    $gate = Method-Body $city 'CS2MCP.RequestHandlers' 'ReadNextTrafficWriteGate' | Where-Object { $_.Operand -match 'NextTrafficWriteGate::.ctor' }
    if ($gate.Previous.OpCode.Name -ne 'ldc.i4.0') {
        throw 'An unknown traffic outcome in the city may not stop the whole bridge.'
    }

    # Everything else a request, a load, a save or a frame can reach must be the ordinary build, instruction for instruction.
    # A limit written with these properties is the same IL in every build, so the comparison below cannot see it.
    $handlers = Bridge-Methods $city
    $allowedCallers = @{
        NextTrafficCityBuild = 'BridgeSystem::DescribeTrafficProfile,BridgeSystem::get_NextTrafficAllowsFullEdits'
        NextTrafficAllowsFullEdits = 'RequestHandlers::PlanNextLaneEdit,RequestHandlers::ReadNextTrafficSignals,RequestHandlers::StartNextTlePhaseDifference'
    }
    foreach ($property in $allowedCallers.Keys) {
        $callers = @($handlers.Keys | Where-Object { $handlers[$_] -match "::get_$property\(" } |
            ForEach-Object { $_ -replace '^\S+ CS2MCP\.', '' -replace '\(.*$', '' } | Sort-Object) -join ','
        if ($callers -cne $allowedCallers[$property]) {
            throw "Only traffic code may tell the city build apart; $property is read by $callers."
        }
    }

    # The methods other requests and frames share: exactly these calls more than in the ordinary build.
    $shared = @{
        'BridgeSystem::OnUpdate' = 'RequestHandlers::DropNextTrafficDirectRunWithScene,RequestHandlers::PumpNextTlePhaseChange'
        'RequestHandlers::VerifyQueuedTrafficSave' = 'InvalidOperationException::.ctor,NextTrafficWriteGate::BlocksRoute,RequestHandlers::ReadNextTrafficWriteGate'
    }
    foreach ($method in $shared.Keys) {
        $type, $name = $method -split '::'
        $missing = [Collections.Generic.List[string]]@(Called-Methods $ordinary "CS2MCP.$type" $name)
        $added = @(Called-Methods $city "CS2MCP.$type" $name | Where-Object { !$missing.Remove($_) } | Sort-Object) -join ','
        if ($missing.Count -or $added -cne $shared[$method]) {
            throw "$method may only add $($shared[$method]); it adds [$added] and drops [$($missing -join ',')]."
        }
    }
    $frame = Method-Text (Method-Body $city 'CS2MCP.BridgeSystem' 'OnUpdate') '^(PumpNextTlePhaseChange|DropNextTrafficDirectRunWithScene)$'
    if ($frame -cne (Method-Text (Method-Body $ordinary 'CS2MCP.BridgeSystem' 'OnUpdate') '^$')) {
        throw 'Apart from those two calls, a frame of the city build must be a frame of the ordinary build.'
    }

    # The source tests run the shared operation code itself; the handlers must really go through it.
    foreach ($route in @(
            @('CS2MCP\.RequestHandlers', 'stfld \S+ CS2MCP\.NextTrafficOperations::Busy', 3, 'Only a preview sets the slot itself: taken once, given back when it reports or never starts.'),
            @('::RunNextTrafficOperation\(', 'NextTrafficOperations::Run\(', 1, 'Writes, undo and refresh share one write slot.'),
            @('::AdvanceNextTrafficDirectRun\(', 'NextTrafficOperations::Fail\(', 1, 'A lane operation that throws is still answered.'),
            @('<StartNextTrafficApply>', 'NextTrafficOperations::Applied\(', 1, 'A write registers its undo record.'),
            @('::FinishNextTlePhase\(', 'StatusWithoutReceipt\(|::BeginNextTleRestore\(', 2, 'A TLE write without a receipt is put back.'))) {
        $methods, $call, $expected, $rule = $route
        $found = @($handlers.Keys | Where-Object { $_ -match $methods } | ForEach-Object { [regex]::Matches($handlers[$_], $call) }).Count
        if ($found -ne $expected) { throw "$rule Found $found instead of ${expected}: $call" }
    }

    $before = Bridge-Methods $ordinary
    $after = Bridge-Methods $city
    $changed = @($after.Keys | Where-Object { $before[$_] -cne $after[$_] }) + @($before.Keys | Where-Object { !$after.ContainsKey($_) })
    $names = @($changed | ForEach-Object { $_ -replace '^\S+ CS2MCP\.', '' -replace '\(.*$', '' } | Sort-Object -Unique)
    $allowed = 'BridgeSystem::get_NextTrafficCityBuild', 'BridgeSystem::get_TrafficTestProfileStatus', 'BridgeSystem::OnUpdate',
        'BridgeSystem::ReadNextTlePublishedStage', 'BridgeSystem::SubmitNextTlePhaseStage', 'Mod::.cctor', 'Mod::OnLoad',
        'NextTrafficDirectWriteSystem::.ctor', 'NextTrafficDirectWriteSystem::OnUpdate',
        'NextTrafficTlePublishedSystem::.ctor', 'NextTrafficTlePublishedSystem::OnUpdate', 'NextTrafficTleStages::Register',
        'NextTrafficTleSubmitSystem::.ctor', 'NextTrafficTleSubmitSystem::OnUpdate',
        'RequestHandlers::HasNextTleStageHooks', 'RequestHandlers::StartNextTrafficDirectRun', 'RequestHandlers::VerifyQueuedTrafficSave'
    $difference = Compare-Object $allowed $names
    if ($before.Count -lt 1000 -or $difference) {
        throw "The city build differs from the ordinary build outside the traffic writer: $($difference | Out-String)"
    }
    "PASS 9 compiled city-build checks; $($after.Count - $changed.Count) other methods equal the ordinary build. No game or user save was loaded."
} finally {
    $ordinary.Dispose()
    $separate.Dispose()
    $same.Dispose()
    $city.Dispose()
}
