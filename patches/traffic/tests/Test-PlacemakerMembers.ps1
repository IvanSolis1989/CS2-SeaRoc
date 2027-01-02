# 桥靠反射驱动 Placemaker，它一更新成员就可能变。这里用编译出的桥自己的核对表，对着本机装的 Placemaker.dll 逐个核对。
# 先在没加载 Placemaker 的情况下跑一遍：桥不引用它，找不到时只是没有这项能力；作业占用时其他写路由和看门狗真的让开。
# 没给路径或文件不在就只做前半。做法同 Test-DecorHandoff.ps1：只动托管字段，不需要游戏世界。
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$GamePath,
    [Parameter(Mandatory)][string]$Bridge,
    [string]$Placemaker
)

$ErrorActionPreference = 'Stop'
$managed = Join-Path $GamePath 'Cities2_Data/Managed'
$folders = @($managed) + @(if ($Placemaker) { Split-Path -Parent $Placemaker })
$resolve = [ResolveEventHandler] {
    param($from, $asked)
    $name = ([Reflection.AssemblyName]$asked.Name).Name
    # 它和桥一样不该被悄悄加载：谁在前半段要它，就是桥有了硬引用。
    if ($name -eq 'Placemaker') { return $null }
    # 这里只用 .NET 调用：命令自己也会触发解析，会无穷递归。
    foreach ($folder in $folders) {
        $path = [IO.Path]::Combine($folder, "$name.dll")
        if ([IO.File]::Exists($path)) { return [Reflection.Assembly]::LoadFrom($path) }
    }
}
[AppDomain]::CurrentDomain.add_AssemblyResolve($resolve)
$static = [Reflection.BindingFlags]'Static,Public,NonPublic'
$instance = [Reflection.BindingFlags]'Instance,Public,NonPublic'
try {
    $assembly = [Reflection.Assembly]::LoadFrom((Resolve-Path -LiteralPath $Bridge).Path)
    if ($assembly.GetReferencedAssemblies().Name -contains 'Placemaker') { throw 'The bridge may not reference Placemaker.' }
    $types = $assembly.GetTypes()
    $mentions = foreach ($type in $types) {
        foreach ($field in $type.GetFields($static -bor $instance)) { if ($field.FieldType.Assembly.GetName().Name -eq 'Placemaker') { "$type.$($field.Name)" } }
    }
    if ($mentions) { throw "Bridge fields typed by Placemaker: $mentions" }
    $locator = $assembly.GetType('CS2MCP.PlacemakerLocator', $true)
    if ($locator.GetMethod('Find', $static).Invoke($null, @()).Count -ne 0 -or $locator.GetProperty('Usable', $static).GetValue($null)) { throw 'Without the mod there is nothing to find.' }
    "PASS without Placemaker: $($types.Count) bridge types load, none refers to it, the capability is off"

    function New-Blank($type) { [Runtime.CompilerServices.RuntimeHelpers]::GetUninitializedObject($type) }
    function Set-Field($target, $name, $value) { $target.GetType().GetField($name, $instance).SetValue($target, $value) }
    function Get-Field($target, $name) { , $target.GetType().GetField($name, $instance).GetValue($target) }
    $system = New-Blank $assembly.GetType('CS2MCP.BridgeSystem', $true)
    $handlers = $assembly.GetType('CS2MCP.RequestHandlers', $true).GetConstructors()[0].Invoke(@($system))
    $jobs = Get-Field $handlers 'm_PlacemakerJobs'
    $jobType = $assembly.GetType('CS2MCP.PlacemakerJobs+Job', $true)
    function Ask($path, $method = 'POST') {
        $request = [Activator]::CreateInstance($assembly.GetType('CS2MCP.BridgeRequest', $true))
        $request.Path = $path
        $request.Method = $method
        # 放行的请求会继续走到需要游戏世界的地方并抛错，这里只看它有没有被作业挡下。
        try { $reply = $handlers.Handle($request) } catch { return 'passed on' }
        if ($null -eq $reply) { return 'passed on' }
        $said = [Text.Encoding]::UTF8.GetString($reply.Body) | ConvertFrom-Json
        if ($said.PSObject.Properties['code']) { $said.code } else { "$($said.error)" }
    }
    $writes = '/build/place', '/build/preview/place', '/build/batch', '/build/preview/batch', '/build/grid', '/build/terraform', '/build/decor/batch', '/game/save', '/game/load', '/game/new',
        '/sim/control', '/sim/run', '/transit/lines/create', '/city/taxes/set'
    if ($writes | Where-Object { (Ask $_) -eq 'PLACEMAKER_BUSY' }) { throw 'Nothing may be refused while no job is open.' }
    Set-Field $jobs 'm_Job' (New-Blank $jobType)
    # 同根测试档本来就只认交通那几条路由，用它自己的拒绝码。
    $open = $writes | Where-Object { (Ask $_) -notin 'PLACEMAKER_BUSY', 'TRAFFIC_SAME_ROOT_SCOPE_REQUIRED' }
    if ($open) { throw "An open job lets these writes through: $open" }
    $shut = @('/camera/set', '/build/batch/cancel', '/build/placemaker/cancel' | Where-Object { (Ask $_) -eq 'PLACEMAKER_BUSY' }) + @('/camera', '/state', '/build/tools/status', '/placemaker/status' | Where-Object { (Ask $_ 'GET') -eq 'PLACEMAKER_BUSY' })
    if ($shut) { throw "An open job refuses these: $shut" }

    # 看门狗要游戏的时钟才能跑，改看编译结果：抢回工具之前先问作业开着没有，开着就返回。
    [void][Reflection.Assembly]::LoadFrom((Join-Path $managed 'Colossal.Mono.Cecil.dll'))
    $compiled = [Colossal.Mono.Cecil.AssemblyDefinition]::ReadAssembly((Resolve-Path -LiteralPath $Bridge).Path)
    try {
        $body = @(@($compiled.MainModule.GetType('CS2MCP.BridgeToolWatchdogSystem').Methods | Where-Object Name -eq 'OnUpdate')[0].Body.Instructions)
        $calls = @($body | Where-Object { $_.OpCode.Name -in 'call', 'callvirt' } | ForEach-Object { $_.Operand.Name })
        $asked = $calls.IndexOf('get_PlacemakerActive'); $clock = $calls.IndexOf('get_realtimeSinceStartup'); $taken = $calls.IndexOf('set_activeTool')
        foreach ($leave in 'OnGameLoaded', 'OnGameLoadingComplete', 'StopServer') {
            $calls = @(@($compiled.MainModule.GetType('CS2MCP.BridgeSystem').Methods | Where-Object Name -eq $leave)[0].Body.Instructions.Operand | ForEach-Object { "$($_.Name)" })
            if ($calls -notcontains 'InterruptPlacemaker') { throw "$leave must end an open Placemaker job." }
        }
        if ($asked -lt 0 -or $asked -gt $clock -or $clock -gt $taken) { throw 'The watchdog must stand back before it looks at any tool.' }
        function Uses($name) { @(@($compiled.MainModule.GetType('CS2MCP.RequestHandlers').Methods | Where-Object Name -eq $name)[0].Body.Instructions.Operand | ForEach-Object { "$($_.Name)" }) }
        # 游戏停着，没到点的定时运行不会触发，不算占用；建造前后的对照要查到铺面和已有组里的件。
        if ((Uses 'BridgeBusyForPlacemaker') -contains 'get_AutoPauseTargetFrame') { throw 'A timed run that is not due must not count as in use.' }
        foreach ($part in 'm_DecorSurfaces', 'GroupMembers', 'm_PlacemakerBuildings') { if ((Uses 'PlacemakerSurvey') -notcontains $part) { throw "The survey before and after a build leaves out $part." } }
    } finally {
        $compiled.Dispose()
    }
    "PASS an open job refuses $($writes.Count) other writes, lets reads, the camera and its own routes through, and the watchdog stands back"

    if (-not $Placemaker -or -not (Test-Path -LiteralPath $Placemaker)) {
        "SKIP members: no Placemaker.dll at '$Placemaker'"
        return
    }
    $target = [Reflection.Assembly]::LoadFrom((Resolve-Path -LiteralPath $Placemaker).Path)
    $table = $assembly.GetType('CS2MCP.PlacemakerMembers', $true)
    $bound = $table.GetConstructor($instance, $null, @([Reflection.Assembly]), $null).Invoke(@($target))
    $missing = @($table.GetField('Missing', $instance).GetValue($bound))
    $optional = @($table.GetField('MissingOptional', $instance).GetValue($bound))
    $count = $table.GetProperty('Count', $static).GetValue($null)
    if ($missing -or $optional) { throw "Placemaker $($target.GetName().Version) differs. Required: $($missing -join '; '). Optional: $($optional -join '; ')." }
    if ($count -lt 100) { throw "The member table is empty or cut short ($count)." }

    # 对照：同一张表对着别的程序集必须全部缺，证明核对真的会拦。
    $wrong = $table.GetConstructor($instance, $null, @([Reflection.Assembly]), $null).Invoke(@($assembly))
    if (@($table.GetField('Missing', $instance).GetValue($wrong)).Count + @($table.GetField('MissingOptional', $instance).GetValue($wrong)).Count -ne $count) {
        throw 'The member check passes against an assembly that is not Placemaker.'
    }
    # 真的静态开关：作业开着时换城或停桥，当场就要还原；这时读不了工具，也不能因此漏掉。
    $tool = $target.GetType('Placemaker.Game.Tool.PlacemakerToolSystem', $true)
    $keep = $target.GetType('Placemaker.Game.Build.BuildService', $true).GetField('ClearExistingObjects')
    $interrupt = $handlers.GetType().GetMethod('InterruptPlacemaker', $instance)
    foreach ($case in @($false, $false), @($true, $false), @($true, $true)) {
        $stopping, $building = $case
        $game = New-Blank $assembly.GetType('CS2MCP.PlacemakerHost', $true)
        Set-Field $game 'm_Pm' $bound
        Set-Field $game 'm_Switched' $true
        Set-Field $game 'm_ClearExisting' $true
        Set-Field $handlers 'm_PlacemakerHost' $game
        $job = [Activator]::CreateInstance($jobType, $true)
        $jobType.GetField('OpenedTool', $instance).SetValue($job, $true)
        $jobType.GetField('BuildStarted', $instance).SetValue($job, $building)
        Set-Field $jobs 'm_Job' $job
        $tool.GetField('SuiteInputOnly').SetValue($null, $true)
        $tool.GetField('SuiteSeed').SetValue($null, [uint32]7)
        $keep.SetValue($null, $false)
        # 还原之后才回执和读时钟，那些离线会抛错。
        try { [void]$interrupt.Invoke($handlers, @('left', $stopping)) } catch { }
        if ($tool.GetField('SuiteInputOnly').GetValue($null) -or $null -ne $tool.GetField('SuiteSeed').GetValue($null) -or $keep.GetValue($null) -eq $building) {
            # 离线取消不了建造：停桥后没人守着，清除开关只能留在关着。
            throw "Leaving the city (bridge stopping: $stopping, building: $building) leaves Placemaker's switches wrong."
        }
    }
    "PASS leaving the city or stopping the bridge puts Placemaker's own switches back; a build that cannot be cancelled stays unable to clear"
    "PASS $count members of Placemaker $($target.GetName().Version): names, parameters, return types and static all match"
} finally {
    [AppDomain]::CurrentDomain.remove_AssemblyResolve($resolve)
}
