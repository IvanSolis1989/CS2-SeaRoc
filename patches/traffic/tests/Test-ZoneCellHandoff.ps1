# 按格划区的清单记着当前城市的区块实体，出错、读档换城、被别的工具打断后都不能留给下一次。
# 这里直接跑编译出的桥：交接和清理只动托管字段，不需要游戏世界；真正建临时区块仍要实机验证。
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
$builderType = $assembly.GetType('CS2MCP.BridgeZoneCellPreviewSystem', $true)
$changeType = $assembly.GetType('CS2MCP.BridgeToolSystem+ZoneBlockChanges', $true)
$requestType = $assembly.GetType('CS2MCP.BridgeRequest', $true)
$previewType = $assembly.GetType('CS2MCP.BridgePreview', $true)

function New-Blank($type) { [Runtime.CompilerServices.RuntimeHelpers]::GetUninitializedObject($type) }
function Set-Field($target, $name, $value) { $target.GetType().GetField($name, $flags).SetValue($target, $value) }
function Get-Field($target, $name) { , $target.GetType().GetField($name, $flags).GetValue($target) }
function Invoke-Method($target, $name, [object[]]$with = @()) {
    try { , $target.GetType().GetMethod($name, $flags).Invoke($target, $with) }
    catch [Reflection.TargetInvocationException] { throw $_.Exception.InnerException }
}
function Assert-That([bool]$condition, [string]$name) { if (-not $condition) { throw "FAIL: $name" }; "PASS: $name" }

# 已经走完 CreateDefinitions 的工具：清单交出，等同一帧的 Modification1 来取。
function New-Tool([int]$blocks, [bool]$preview) {
    $tool = New-Blank $toolType
    $view = New-Blank $previewType
    $previewType.GetProperty('Active').SetValue($view, $preview)
    Set-Field $tool 'm_Preview' $view
    Set-Field $tool 'm_ToolSystem' (New-Blank $toolType.GetField('m_ToolSystem', $flags).FieldType)
    Set-Field $tool 'm_PendingRequest' ([Activator]::CreateInstance($requestType))
    Set-Field $tool 'm_PendingZoneCells' ([Array]::CreateInstance($changeType, $blocks))
    Set-Field $tool 'm_Stage' ([Enum]::Parse($toolType.GetField('m_Stage', $flags).FieldType, 'Apply'))
    [void](Invoke-Method $tool 'CreateZoneDefinition')
    $tool
}
function Assert-Empty($tool, $name) {
    $left = 'm_PendingZoneCells', 'm_DueZoneCells', 'm_ZoneCellsFailure', 'm_PendingRequest' | Where-Object { $null -ne (Get-Field $tool $_) }
    Assert-That (-not $left -and "$(Get-Field $tool 'm_Stage')" -eq 'Idle') "$name$(if ($left) { ": $left" })"
}

$tool = New-Tool 2 $false
Assert-That ((Invoke-Method $tool 'TakeDueZoneCells').Length -eq 2) 'the list is handed over whole'
Assert-That ($null -eq (Invoke-Method $tool 'TakeDueZoneCells')) 'the list can be taken only once'
[void](Invoke-Method $tool 'ThrowIfZoneCellsFailed')

# 那一步没跑：报错，清单也不留到下一帧。
$tool = New-Tool 1 $false
$message = try { [void](Invoke-Method $tool 'ThrowIfZoneCellsFailed') } catch { $_.Exception.Message }
Assert-That ($message -like '*skipped the zone preview step*') 'a skipped step is reported'
Assert-That ($null -eq (Invoke-Method $tool 'TakeDueZoneCells')) 'a skipped list is not built one frame later'

# 建临时区块抛错（这里没有给命令缓冲系统）：清单已取走，原异常交回工具。
$tool = New-Tool 0 $false
$builder = New-Blank $builderType
Set-Field $builder 'm_Tool' $tool
[void](Invoke-Method $builder 'OnUpdate')
Assert-That ($null -eq (Get-Field $tool 'm_DueZoneCells')) 'a failed build leaves no list'
$failure = try { [void](Invoke-Method $tool 'ThrowIfZoneCellsFailed') } catch { $_.Exception }
while ($failure -and $failure -isnot [NullReferenceException]) { $failure = $failure.InnerException }
Assert-That ($null -ne $failure) 'the original build error reaches the tool'

foreach ($preview in $false, $true) {
    $kind = if ($preview) { 'preview' } else { 'formal' }
    foreach ($case in @(@('OnGameLoaded', 'the city changed*'), @('OnStopRunning', $(if ($preview) { 'preview_interrupted*' } else { '*interrupted by another tool*' })))) {
        $tool = New-Tool 1 $preview
        $request = Get-Field $tool 'm_PendingRequest'
        $with = if ($case[0] -eq 'OnGameLoaded') { @([Activator]::CreateInstance($toolType.GetMethod('OnGameLoaded', $flags).GetParameters()[0].ParameterType)) } else { @() }
        try { [void](Invoke-Method $tool $case[0] $with) }
        catch {
            # 桥先清理再调游戏基类；基类要动信息视图和输入，离线没有，只放过它抛的。
            $raised = $_.Exception
            while ($raised.InnerException) { $raised = $raised.InnerException }
            if ($case[0] -ne 'OnStopRunning' -or $raised.TargetSite.DeclaringType.FullName -ne 'Game.Tools.ToolBaseSystem') { throw }
        }
        $reply = $requestType.GetProperty('CompletedReply', $flags).GetValue($request)
        Assert-That ($reply.Status -eq 409 -and ([Text.Encoding]::UTF8.GetString($reply.Body) | ConvertFrom-Json).error -like $case[1]) "$kind $($case[0]) answers 409"
        Assert-Empty $tool "$kind $($case[0]) leaves nothing for the next request"
    }
}
