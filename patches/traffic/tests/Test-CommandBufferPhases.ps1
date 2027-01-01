# 游戏的命令缓冲系统只在 AllowBarrier<T> 与 T 之间允许 CreateCommandBuffer，其余时候抛
# "Trying to create EntityCommandBuffer when it's not allowed!"。这里从真实 Game.dll 读出每个阶段开放哪些缓冲，
# 再顺着桥里每个登记系统的 OnUpdate 和 OnStopRunning 往下走（连同它调到的游戏方法），逐个核对。
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$GamePath,
    [Parameter(Mandatory)][string[]]$Bridge,
    [switch]$Detail
)

$ErrorActionPreference = 'Stop'
$managed = Join-Path $GamePath 'Cities2_Data/Managed'
[void][Reflection.Assembly]::LoadFrom((Resolve-Path -LiteralPath (Join-Path $managed 'Colossal.Mono.Cecil.dll')).Path)
$resolver = [Colossal.Mono.Cecil.DefaultAssemblyResolver]::new()
$resolver.AddSearchDirectory($managed)
$reader = [Colossal.Mono.Cecil.ReaderParameters]::new()
$reader.AssemblyResolver = $resolver
function Read-Assembly($path) { [Colossal.Mono.Cecil.AssemblyDefinition]::ReadAssembly((Resolve-Path -LiteralPath $path).Path, $reader) }

$game = Read-Assembly (Join-Path $managed 'Game.dll')
$phaseNames = @{}
foreach ($field in $game.MainModule.GetType('Game.SystemUpdatePhase').Fields) {
    if ($field.HasConstant) { $phaseNames[[int]$field.Constant] = $field.Name }
}

# updateSystem.UpdateXxx<System[, Other]>(phase)，按出现次序；Key 就是游戏排序用的 m_AddIndex。
function Registrations($methods) {
    $index = 0
    foreach ($method in $methods) {
        foreach ($instruction in $method.Body.Instructions) {
            $called = $instruction.Operand
            if ($called -isnot [Colossal.Mono.Cecil.GenericInstanceMethod] -or $called.DeclaringType.FullName -ne 'Game.UpdateSystem' `
                -or $called.Name -notin 'UpdateAt', 'UpdateBefore', 'UpdateAfter') { continue }
            $load = $instruction.Previous
            $value = if ($load.OpCode.Name -match '^ldc\.i4\.(\d)$') { [int]$Matches[1] } elseif ($load.OpCode.Name -like 'ldc.i4*') { [int]$load.Operand } `
                else { throw "Unreadable phase in $($method.FullName)." }
            $types = @($called.GenericArguments)
            $index++
            [pscustomobject]@{
                System = $types[0]; Name = $types[0].FullName; Phase = $phaseNames[$value]; Kind = $called.Name
                Other = if ($types.Count -gt 1) { $types[1].FullName } else { $null }
                Key = $index + $(if ($types.Count -gt 1) { 0 } elseif ($called.Name -eq 'UpdateBefore') { -1000000 } elseif ($called.Name -eq 'UpdateAfter') { 1000000 } else { 0 })
            }
        }
    }
}

$order = @(Registrations $game.MainModule.GetType('Game.Common.SystemOrder').Methods)
$open = @{}   # 缓冲系统 -> 可用阶段
foreach ($allow in $order | Where-Object Name -like 'Game.AllowBarrier*') {
    $barrier = $allow.System.GenericArguments[0].FullName
    $play = @($order | Where-Object { $_.Name -eq $barrier -and $_.Phase -eq $allow.Phase })
    if ($play.Count -ne 1) { throw "Unexpected registration of $barrier." }
    if ($allow.Key -lt $play[0].Key) { $open[$barrier] = @($allow.Phase); continue }
    # EndFrameBarrier 在 MainLoop 开头回放，中途才重新开放，此后跑的 UIUpdate 可用。
    $ui = @($order | Where-Object { $_.Name -eq 'Game.UI.UIUpdateSystem' -and $_.Phase -eq $allow.Phase })
    $open[$barrier] = if ($ui.Count -eq 1 -and $ui[0].Key -gt $allow.Key) { @('UIUpdate') } else { @() }
}
if ("$($open['Game.Common.ModificationBarrier1'])" -ne 'Modification1' -or "$($open['Game.Tools.ToolOutputBarrier'])" -ne 'ToolUpdate') {
    throw 'The game no longer opens ModificationBarrier1 in Modification1 and ToolOutputBarrier in ToolUpdate.'
}

function Receiver($method, $instruction) {
    $load = $instruction.Previous
    $type = if ($load.OpCode.Name -in 'ldfld', 'ldsfld') { $load.Operand.FieldType }
        elseif ($load.Operand -is [Colossal.Mono.Cecil.GenericInstanceMethod]) { $load.Operand.GenericArguments[0] }
        elseif ($load.OpCode.Name -match '^ldarg\.(\d)$') { $method.Parameters[[int]$Matches[1] - [int]$method.HasThis].ParameterType }
        elseif ($load.OpCode.Name -like 'ldarg*') { $load.Operand.ParameterType }
        elseif ($load.OpCode.Name -match '^ldloc\.(\d)$') { $method.Body.Variables[[int]$Matches[1]].VariableType }
        elseif ($load.OpCode.Name -like 'ldloc*') { $load.Operand.VariableType }
    if ($type) { $type.FullName } else { "unknown receiver in $($method.FullName)" }
}

$facts = @{}   # 方法 -> 直接建的缓冲、往下调的方法
function Facts($method) {
    $known = $facts[$method.FullName]
    if ($known) { return $known }
    $barriers = [Collections.Generic.List[string]]::new(); $calls = [Collections.Generic.List[object]]::new()
    if ($method.HasBody) {
        foreach ($instruction in $method.Body.Instructions) {
            $called = $instruction.Operand
            if ($called -isnot [Colossal.Mono.Cecil.MethodReference]) { continue }
            if ($called.Name -eq 'CreateCommandBuffer' -and $called.DeclaringType.Name -like '*BufferSystem') { $barriers.Add((Receiver $method $instruction)); continue }
            if ($called.DeclaringType.FullName -eq 'Game.UpdateSystem') { continue }
            $scope = $called.DeclaringType.GetElementType().Scope.Name -replace '\.dll$', ''
            if ($scope -notin 'Game', 'CS2MCP') { continue }
            $target = $called.Resolve()
            if ($target) { $calls.Add($target) }
        }
    }
    $facts[$method.FullName] = [pscustomobject]@{ Barriers = $barriers; Calls = $calls }
    $facts[$method.FullName]
}

$failures = [Collections.Generic.List[string]]::new()
foreach ($path in $Bridge) {
    $assembly = Read-Assembly $path
    $facts.Clear()
    $methods = foreach ($type in $assembly.MainModule.GetTypes()) { $type.Methods | Where-Object HasBody }
    $systems = @(Registrations $methods)
    if ($systems.Name -notcontains 'CS2MCP.BridgeToolSystem') { throw "No bridge system registrations in $path." }
    $checked = 0
    foreach ($system in $systems) {
        $queue = [Collections.Generic.Queue[object]]::new(); $seen = [Collections.Generic.HashSet[string]]::new()
        foreach ($method in $system.System.Resolve().Methods | Where-Object Name -in 'OnUpdate', 'OnStopRunning') { $queue.Enqueue(@($method, $method.Name)) }
        while ($queue.Count) {
            $method, $trail = $queue.Dequeue()
            if (-not $seen.Add($method.FullName)) { continue }
            $fact = Facts $method
            foreach ($barrier in $fact.Barriers) {
                $checked++
                # 不带参照系统的 UpdateAfter 排在阶段末尾，也在缓冲回放之后。
                $late = $system.Phase -ne 'UIUpdate' -and $system.Kind -eq 'UpdateAfter' -and $system.Other -in $null, $barrier
                $allowed = $open[$barrier] -contains $system.Phase -and -not $late
                if ($Detail) { "$($system.Name.Substring(7))`t$($system.Phase)`t$barrier`t$allowed`t$trail" }
                if (-not $allowed) { $failures.Add("$($system.Name) at $($system.Phase): $barrier is closed there ($trail)") }
            }
            foreach ($next in $fact.Calls) { $queue.Enqueue(@($next, "$trail > $($next.DeclaringType.Name).$($next.Name)")) }
        }
    }
    if ($checked -eq 0) { throw "No command buffer was found in $path; the check has lost its subject." }
    "$(Split-Path -Leaf $path): $($systems.Count) systems, $checked command buffer uses"
    $assembly.Dispose()
}
if ($failures.Count) { throw "Command buffers created while closed:`n$(($failures | Select-Object -Unique) -join "`n")" }
'Command buffer phase checks passed.'
