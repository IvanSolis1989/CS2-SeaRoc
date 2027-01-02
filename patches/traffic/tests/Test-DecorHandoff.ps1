# 一批装饰记着当前城市的实体：被别的工具打断、读档换城、中途出错，都要回执，并且不留给下一次。
# 做法同 Test-ZoneCellHandoff.ps1：直接跑编译出的桥，只动托管字段，不需要游戏世界；真正生成和应用仍要实机验证。
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$GamePath,
    [Parameter(Mandatory)][string]$Bridge
)

$ErrorActionPreference = 'Stop'
$managed = Join-Path $GamePath 'Cities2_Data/Managed'
$assembly = [Reflection.Assembly]::LoadFrom((Resolve-Path -LiteralPath $Bridge).Path)
foreach ($name in $assembly.GetReferencedAssemblies().Name -notmatch '^(mscorlib|netstandard|System)') {
    $path = Join-Path $managed "$name.dll"
    if (Test-Path -LiteralPath $path) { [void][Reflection.Assembly]::LoadFrom($path) }
}
$flags = [Reflection.BindingFlags]'Instance,Public,NonPublic'
$toolType = $assembly.GetType('CS2MCP.BridgeToolSystem', $true)
$targetType = $assembly.GetType('CS2MCP.BridgeToolSystem+DecorTarget', $true)
$requestType = $assembly.GetType('CS2MCP.BridgeRequest', $true)
$previewType = $assembly.GetType('CS2MCP.BridgePreview', $true)

function New-Blank($type) { [Runtime.CompilerServices.RuntimeHelpers]::GetUninitializedObject($type) }
function Set-Field($target, $name, $value) { $target.GetType().GetField($name, $flags).SetValue($target, $value) }
function Get-Field($target, $name) { , $target.GetType().GetField($name, $flags).GetValue($target) }
function Set-Enum($tool, $name, $value) { Set-Field $tool $name ([Enum]::Parse($toolType.GetField($name, $flags).FieldType, $value)) }
function Invoke-Method($target, $name, [object[]]$with = @()) {
    try { , $target.GetType().GetMethod($name, $flags).Invoke($target, $with) }
    catch [Reflection.TargetInvocationException] { throw $_.Exception.InnerException }
}
function Assert-That([bool]$condition, [string]$name) { if (-not $condition) { throw "FAIL: $name" }; "PASS: $name" }

function New-Tool([string]$kind, [string]$stage, [bool]$preview) {
    $tool = New-Blank $toolType
    $view = New-Blank $previewType
    $previewType.GetProperty('Active').SetValue($view, $preview)
    Set-Field $tool 'm_Preview' $view
    Set-Field $tool 'm_ToolSystem' (New-Blank $toolType.GetField('m_ToolSystem', $flags).FieldType)
    Set-Field $tool 'm_PendingRequest' ([Activator]::CreateInstance($requestType))
    $item = [Activator]::CreateInstance($assembly.GetType('CS2MCP.DecorItem', $true))
    Set-Field $item 'Op' 'B1'
    $target = [Activator]::CreateInstance($targetType)
    Set-Field $target 'Item' $item
    $targets = [Array]::CreateInstance($targetType, 1)
    $targets.SetValue($target, 0)
    Set-Field $tool 'm_PendingDecor' $targets
    Set-Enum $tool 'm_PendingKind' $kind
    Set-Enum $tool 'm_Stage' $stage
    $tool
}
function Read-Reply($request) {
    $reply = $requestType.GetProperty('CompletedReply', $flags).GetValue($request)
    if ($reply) { [pscustomobject]@{ Status = $reply.Status; Body = [Text.Encoding]::UTF8.GetString($reply.Body) | ConvertFrom-Json } }
}
function Invoke-Interruption($tool, $name) {
    $with = if ($name -eq 'OnGameLoaded') { @([Activator]::CreateInstance($toolType.GetMethod('OnGameLoaded', $flags).GetParameters()[0].ParameterType)) } else { @() }
    try { [void](Invoke-Method $tool $name $with) }
    catch {
        # 桥先回执、清理，再调游戏基类；只放过基类因离线而抛的。
        $raised = $_.Exception
        while ($raised.InnerException) { $raised = $raised.InnerException }
        if ($name -ne 'OnStopRunning' -or $raised.TargetSite.DeclaringType.FullName -ne 'Game.Tools.ToolBaseSystem') { throw }
    }
}
function Assert-Empty($tool, $name) {
    $left = 'm_PendingDecor', 'm_DecorScene', 'm_DecorFailure', 'm_PendingRequest' | Where-Object { $null -ne (Get-Field $tool $_) }
    Assert-That (-not $left -and -not (Get-Field $tool 'm_DecorApplied') -and "$(Get-Field $tool 'm_Stage')" -eq 'Idle') "$name leaves nothing for the next request$(if ($left) { ": $left" })"
}

foreach ($kind in 'Decor', 'DecorRemove') {
    foreach ($preview in $false, $true) {
        foreach ($case in @(@('OnGameLoaded', 'the city changed*'), @('OnStopRunning', $(if ($preview) { 'preview_interrupted*' } else { '*before the batch was applied; nothing was changed' })))) {
            $name = "$kind $(if ($preview) { 'preview' } else { 'formal' }) $($case[0])"
            $tool = New-Tool $kind 'Apply' $preview
            $request = Get-Field $tool 'm_PendingRequest'
            Invoke-Interruption $tool $case[0]
            $reply = Read-Reply $request
            Assert-That ($reply.Status -eq 409 -and $reply.Body.error -like $case[1]) "$name answers 409"
            Assert-Empty $tool $name
        }
    }

    # 已经应用、还没核对就被打断：不能说没动过，也不能说已核对。
    $tool = New-Tool $kind 'Finish' $false
    Set-Field $tool 'm_DecorApplied' $true
    $request = Get-Field $tool 'm_PendingRequest'
    Invoke-Interruption $tool 'OnStopRunning'
    $reply = Read-Reply $request
    $state = if ($kind -eq 'Decor') { 'present' } else { 'gone' }
    Assert-That ($reply.Status -eq 200 -and $reply.Body.complete -eq $false -and $reply.Body.verifyError -and $reply.Body.ops[0].op -eq 'B1' -and
        $null -eq $reply.Body.ops[0].$state) "$kind applied but unread is reported as applied and unconfirmed"
    Assert-Empty $tool "$kind applied then interrupted"

    # 写定义时出错：下一帧清场时回执，并说明什么都没动。
    $tool = New-Tool $kind 'Apply' $false
    Set-Field $tool 'm_DecorFailure' ([InvalidOperationException]::new('boom'))
    $refusal = Invoke-Method $tool 'RefuseDecor'
    Assert-That ($refusal.Status -eq 409 -and [Text.Encoding]::UTF8.GetString($refusal.Body) -like '*boom; nothing was changed*DECOR_NOT_APPLIED*') "$kind failing while writing definitions answers 409 and says nothing was changed"
}
