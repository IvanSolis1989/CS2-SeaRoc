param(
    [Parameter(Mandatory)][string]$GamePath,
    [Parameter(Mandatory)][string]$TrafficAssembly,
    [Parameter(Mandatory)][string]$BridgeSourceDir,
    [string]$EvidenceRoot
)

$ErrorActionPreference = 'Stop'
$managed = (Resolve-Path -LiteralPath (Join-Path $GamePath 'Cities2_Data/Managed')).Path
$trafficPath = (Resolve-Path -LiteralPath $TrafficAssembly).Path
$bridgeSource = (Resolve-Path -LiteralPath $BridgeSourceDir).Path
if (!(Test-Path -LiteralPath (Join-Path $bridgeSource 'CS2MCP.Bridge.csproj'))) { throw 'Bridge project missing' }
$dir = Join-Path ([IO.Path]::GetTempPath()) ('searoc-lane-fixture-' + [Guid]::NewGuid().ToString('N'))
New-Item -Path $dir -ItemType Directory | Out-Null
Get-ChildItem -LiteralPath $bridgeSource -File | Copy-Item -Destination $dir
dotnet build (Join-Path $dir 'CS2MCP.Bridge.csproj') "-p:GamePath=$GamePath" -p:DeployToGame=false -p:SkipDeploy=true --nologo
if ($LASTEXITCODE -ne 0) { throw "Bridge fixture build failed ($LASTEXITCODE)" }
$assemblyResolver = [Func[System.Runtime.Loader.AssemblyLoadContext,Reflection.AssemblyName,Reflection.Assembly]] {
    param($context,$name)
    $assemblyPath = [IO.Path]::Combine($managed, $name.Name + '.dll')
    if ([IO.File]::Exists($assemblyPath)) { return $context.LoadFromAssemblyPath($assemblyPath) }
    return $null
}
[System.Runtime.Loader.AssemblyLoadContext]::Default.add_Resolving($assemblyResolver)
$unity = [Reflection.Assembly]::LoadFrom((Join-Path $managed 'Unity.Entities.dll'))
$math = [Reflection.Assembly]::LoadFrom((Join-Path $managed 'Unity.Mathematics.dll'))
$game = [Reflection.Assembly]::LoadFrom((Join-Path $managed 'Game.dll'))
$mathExtensions = [Reflection.Assembly]::LoadFrom((Join-Path $managed 'Colossal.Mathematics.dll'))
$json = [Reflection.Assembly]::LoadFrom((Join-Path $managed 'Newtonsoft.Json.dll'))
$traffic = [Reflection.Assembly]::LoadFrom($trafficPath)
$bridge = [Reflection.Assembly]::LoadFrom((Join-Path $dir 'bin/Debug/CS2MCP.dll'))
$handler = $bridge.GetType('CS2MCP.RequestHandlers', $true)
$nested = [Reflection.BindingFlags]::NonPublic
$privateStatic = $nested -bor [Reflection.BindingFlags]::Static
$keyType = $handler.GetNestedType('NextLaneKey', $nested)
$portType = $handler.GetNestedType('NextLaneNativePort', $nested)
$changeType = $handler.GetNestedType('NextLaneChange', $nested)
$tryRead = $changeType.GetMethod('TryRead')
$entityType = $unity.GetType('Unity.Entities.Entity', $true)
$float3Type = $math.GetType('Unity.Mathematics.float3', $true)
$screenType = $math.GetType('Unity.Mathematics.int2', $true)
$bezierType = $mathExtensions.GetType('Colossal.Mathematics.Bezier4x3', $true)
$jObject = $json.GetType('Newtonsoft.Json.Linq.JObject', $true)
$parse = $jObject.GetMethod('Parse',[type[]]@([string]))
function Assert([bool]$ok,[string]$name) {
    if (-not $ok) { throw ("failed " + $name) }
    Write-Output ("PASS " + $name)
}
function Entity([int]$index,[int]$version) {
    $e=[Activator]::CreateInstance($entityType)
    $entityType.GetField('Index').SetValue($e,$index)
    $entityType.GetField('Version').SetValue($e,$version)
    return $e
}
function Position([float]$x,[float]$y,[float]$z) {
    [Activator]::CreateInstance($float3Type,[object[]]@($x,$y,$z))
}
function Port([int]$edge,[int]$lane,[float]$x) {
    $p=[Activator]::CreateInstance($portType,$true)
    $k=[Activator]::CreateInstance($keyType,[object[]]@((Entity $edge 2),$lane))
    $portType.GetField('Key').SetValue($p,$k)
    $portType.GetField('LanePosition').SetValue($p,(Position $x 0 0))
    $group=[Activator]::CreateInstance($screenType,[object[]]@(1,2))
    $portType.GetField('CarriagewayAndGroup').SetValue($p,$group)
    return $p
}
function ValidChange([string]$body) {
    $paramsArray=[object[]]@($null,$null)
    $paramsArray[0]=$parse.Invoke($null,[object[]]@($body))
    return [bool]$tryRead.Invoke($null,$paramsArray)
}
Assert (ValidChange '{"kind":"connection","fromEdge":"111:2","fromLane":2,"toEdge":"222:2","toLane":3,"enabled":true}') 'connection schema'
Assert (ValidChange '{"kind":"turn","fromEdge":"111:2","fromLane":0,"turn":"right"}') 'dedicated turn schema'
Assert (ValidChange '{"kind":"priority","edge":"111:2","lane":255,"priority":"yield"}') 'priority schema'
Assert (-not (ValidChange '{"kind":"connection","fromEdge":"111:0","fromLane":2,"toEdge":"222:2","toLane":3,"enabled":true}')) 'unknown entity version rejected'
Assert (-not (ValidChange '{"kind":"connection","fromEdge":"111:2","fromLane":2,"toEdge":"222:2","toLane":3,"enabled":0}')) 'non-boolean connection rejected'
Assert (-not (ValidChange '{"kind":"turn","fromEdge":"111:2","fromLane":256,"turn":"right"}')) 'lane above native index rejected'
Assert (-not (ValidChange '{"kind":"priority","edge":"111:2","lane":0,"priority":"yield","apply":true}')) 'unknown write field rejected'
Assert (ValidChange '{"kind":"rows","edge":"111:2","lane":3,"targets":[{"edge":"222:2","lane":2,"methods":16386,"unsafe":false}]}') 'explicit rows schema'
Assert (-not (ValidChange '{"kind":"rows","edge":"111:2","lane":3,"targets":[{"edge":"222:2","lane":2,"methods":16386}]}')) 'a row without its unsafe flag is rejected'
Assert (-not (ValidChange '{"kind":"rows","edge":"111:2","lane":3,"targets":[{"edge":"222:2","lane":2,"methods":-2,"unsafe":false}]}')) 'a negative method mask is rejected'

# Saved data composed with the installed Traffic types.
$pathType = $game.GetType('Game.Pathfind.PathMethod',$true)
$savedRowType=$handler.GetNestedType('NextLaneSavedRow',$nested)
$savedRowList=[Collections.Generic.List[object]].GetGenericTypeDefinition().MakeGenericType($savedRowType)
$bindingsType=$handler.GetNestedType('NextLaneTrafficBindings',$nested)
$storedType=$handler.GetNestedType('NextLaneSavedConnections',$nested)
$compose=$handler.GetMethod('ComposeNextLaneConnections',$privateStatic)
$storedKey=$handler.GetMethod('NextLaneConnectionsKey',$privateStatic)
$bindings=[Activator]::CreateInstance($bindingsType,$true)
$bindingsType.GetField('ModifiedConnection').SetValue($bindings,$traffic.GetType('Traffic.Components.LaneConnections.ModifiedLaneConnections',$true))
$bindingsType.GetField('GeneratedConnection').SetValue($bindings,$traffic.GetType('Traffic.Components.LaneConnections.GeneratedConnection',$true))
$fakePrefab=$traffic.GetType('Traffic.Systems.ModDefaultsSystem',$true).GetField('FakePrefabRef',$privateStatic)
Assert ($null -ne $fakePrefab -and $fakePrefab.FieldType -eq $entityType -and $traffic.GetType('Traffic.Components.FakePrefabData',$true).IsPublic) 'installed Traffic exposes the holder prefab the way it is read'
$writeBuffer=$handler.GetMethod('WriteNextLaneBuffer',$privateStatic)
foreach($name in 'LaneConnections.ModifiedLaneConnections','LaneConnections.GeneratedConnection','PrioritySigns.LanePriority') {
    Assert ($null -ne $writeBuffer.MakeGenericMethod($traffic.GetType("Traffic.Components.$name",$true))) "installed $name can be stored as a buffer"
}
$ownerType=$traffic.GetType('Traffic.Components.DataOwner',$true)
Assert ($null -ne $handler.GetMethod('WriteNextLaneComponent',$privateStatic).MakeGenericMethod($ownerType) -and
    $ownerType.GetField('entity').FieldType -eq $entityType) 'installed DataOwner can be stored on a holder'
$priorityRow=$traffic.GetType('Traffic.Components.PrioritySigns.LanePriority',$true)
$nativeLane=[Activator]::CreateInstance($bridge.GetType('CS2MCP.NextPriorityLane',$true),[Reflection.BindingFlags]'Instance,NonPublic',$null,[object[]]@(3,1,2,$true),$null)
$priorityValue=[Enum]::Parse($bridge.GetType('CS2MCP.NextPriorityValue',$true),'Yield')
$priorityEdit=[Activator]::CreateInstance($bridge.GetType('CS2MCP.NextPriorityRow',$true),[Reflection.BindingFlags]'Instance,NonPublic',$null,[object[]]@($nativeLane,$priorityValue),$null)
$priorityRows=[Array]::CreateInstance($priorityEdit.GetType(),1)
$priorityRows.SetValue($priorityEdit,0)
$priorityArgs=[object[]]@($priorityRow,$null)
$priorityArgs[1]=$priorityRows
$storedPriority=$handler.GetMethod('CreateNextPriorityRows',$privateStatic).Invoke($null,$priorityArgs)[0]
Assert ($storedPriority.laneIndex.x -eq 3 -and $storedPriority.laneIndex.y -eq 1 -and $storedPriority.laneIndex.z -eq 2 -and
    $storedPriority.isEnd -and $storedPriority.priority.ToString() -eq 'Yield') 'a priority row is stored as index, group, carriageway and road end'
function SavedRows($ports,$masks,$unsafe) {
    $list=[Activator]::CreateInstance($savedRowList)
    for($i=0;$i -lt $ports.Count;$i++){
        $row=[Activator]::CreateInstance($savedRowType,$true)
        $savedRowType.GetField('To').SetValue($row,$portType.GetField('Key').GetValue($ports[$i]))
        $savedRowType.GetField('Methods').SetValue($row,[Enum]::ToObject($pathType,$masks[$i]))
        $savedRowType.GetField('Unsafe').SetValue($row,$unsafe[$i])
        $list.Add($row)
    }
    return ,$list
}
function Store($original,$from,$ports,$masks,$unsafe) {
    $targets=[Array]::CreateInstance($portType,$ports.Count)
    for($i=0;$i -lt $ports.Count;$i++){$targets.SetValue($ports[$i],$i)}
    $argsArray=[object[]]@($bindings,$original,$from,$null,(SavedRows $ports $masks $unsafe))
    $argsArray[3]=$targets
    $compose.Invoke($null,$argsArray)
}
function KeyOf($stored) { $storedKey.Invoke($null,[object[]]@($stored)) }
$source=Port 111 2 -3
$right=Port 222 3 -2
$uturn=Port 111 4 3
$empty=[Activator]::CreateInstance($storedType,$true)
Assert ((KeyOf $empty) -eq '') 'a junction without customization has no saved sources'
$first=Store $empty $source @($right,$uturn) @(16386,16386) @($false,$true)
$line=$first.Sources[0]
Assert ($first.HasMarker -and $first.Sources.Count -eq 1 -and $line.laneIndex -eq 2 -and $line.edgeEntity.Index -eq 111 -and
    $line.lanePosition.x -eq -3 -and $line.carriagewayAndGroup.x -eq 1 -and $line.carriagewayAndGroup.y -eq 2) 'the node row names its source lane at the unmirrored composition position'
$exit=$first.Generated[0][0]
Assert ($first.Generated[0].Length -eq 2 -and $exit.sourceEntity.Index -eq 111 -and $exit.targetEntity.Index -eq 222 -and $exit.targetEntity.Version -eq 2 -and
    $exit.laneIndexMap.x -eq 2 -and $exit.laneIndexMap.y -eq 3 -and [int]$exit.method -eq 16386 -and !$exit.isUnsafe -and
    $exit.lanePositionMap.c0.x -eq -3 -and $exit.lanePositionMap.c1.x -eq -2 -and
    $exit.carriagewayAndGroupIndexMap.x -eq 1 -and $exit.carriagewayAndGroupIndexMap.w -eq 2) 'an exit row carries every field Traffic checks after a load'
Assert $first.Generated[0][1].isUnsafe 'a retained unsafe exit keeps its flag'
$otherSource=Port 90 5 1
$second=Store $first $otherSource @($right) @(2) @($false)
Assert ($second.Sources.Count -eq 2 -and $second.Sources[0].edgeEntity.Index -eq 90 -and
    [object]::ReferenceEquals($second.Generated[1],$first.Generated[0])) 'another source is added in Traffic order and leaves saved ones untouched'
$holderField=$second.Sources[1].GetType().GetField('modifiedConnections')
$held=$second.Sources[1]
$holderField.SetValue($held,(Entity 700 3))
$second.Sources[1]=$held
$third=Store $second $source @($right) @(16386) @($false)
Assert ($third.Sources.Count -eq 2 -and $third.Sources[1].modifiedConnections.Index -eq 700 -and $third.Generated[1].Length -eq 1) 'editing a saved source reuses its holder and replaces its complete exit set'
Assert ((KeyOf $second) -ne (KeyOf $third) -and $second.Generated[1].Length -eq 2) 'the settings kept for undo are not altered by composing new ones'
$moved=Store $empty (Port 111 2 7) @($uturn,$right) @(16386,16386) @($true,$false)
Assert ((KeyOf $moved) -eq (KeyOf $first)) 'lane positions and row order do not make saved settings differ'
$lost=Store $empty $source @($right) @(16386) @($false)
$lost.Generated[0]=$null
Assert ((KeyOf $lost) -ne (KeyOf (Store $empty $source @($right) @(16386) @($false)))) 'a source whose holder disappeared is not taken for intact settings'

$geometry = $handler.GetMethod('NextLanePath',$privateStatic)
$laneUse = $handler.GetMethod('NextLaneUse',$privateStatic)
$lateral = $handler.GetMethod('NextLaneLateralOffset',$privateStatic)
$crossing = $handler.GetMethod('NextLaneCrosswalkApproach',$privateStatic)
$float2Type = $math.GetType('Unity.Mathematics.float2',$true)
$curveType = $game.GetType('Game.Net.Curve',$true)
$roadType = $game.GetType('Game.Net.RoadTypes',$true)
$carFlagsType = $game.GetType('Game.Net.CarLaneFlags',$true)
$trackType = $game.GetType('Game.Net.TrackTypes',$true)

function OnMap([float]$x,[float]$z) {
    [Activator]::CreateInstance($float2Type,[object[]]@($x,$z))
}
function Classify([string]$path,[string]$roads,[string]$flags,[bool]$restricted,[string]$tracks) {
    $trackValue = if ($tracks) { [Enum]::Parse($trackType,$tracks) } else { $null }
    $laneUse.Invoke($null,[object[]]@([Enum]::Parse($pathType,$path),[Enum]::Parse($roadType,$roads),
        [Enum]::Parse($carFlagsType,$flags),$restricted,$false,$trackValue))
}

Assert ((Classify 'Road' 'Car' '0' $false '') -eq 'general') 'ordinary car lane requires native unrestricted car declaration'
Assert ((Classify 'Road' 'Car' '0' $true '') -eq $null) 'unknown restricted vehicle use is not ordinary'
Assert ((Classify 'Road' 'Car' 'PublicOnly' $false '') -eq 'transit') 'public-only native flag identifies transit'
Assert ((Classify 'Road, Track' 'Car' '0' $false 'Tram') -eq 'tram_shared') 'shared road and tram require native tram type'
Assert ((Classify 'Road, Track' 'Car' '0' $false '') -eq $null) 'unproven track mode is not reported as tram'
Assert ((Classify 'Bicycle' 'Bicycle' '0' $false '') -eq 'bike') 'dedicated native bicycle lane'
$origin = OnMap 0 0
$north = OnMap 0 1
$south = OnMap 0 -1
$west = OnMap -2 0
Assert ($lateral.Invoke($null,[object[]]@($origin,$north,$west,$north)) -eq 2) 'real lane projection yields west as left when travelling north'
Assert ($lateral.Invoke($null,[object[]]@($origin,$south,$west,$south)) -eq -2) 'reverse travel flips lateral offset'
Assert ($null -eq $lateral.Invoke($null,[object[]]@($origin,$north,$west,$south))) 'wrong-way geometry supplies no order'

$curve=[Activator]::CreateInstance($curveType)
$bezier=[Activator]::CreateInstance($bezierType,[object[]]@(
    (Position 0 100 0),(Position 1 100 4),(Position 5 100 4),(Position 6 100 0)))
$curveType.GetField('m_Bezier').SetValue($curve,$bezier)
$curveType.GetField('m_Length').SetValue($curve,[single]14)
$points=$geometry.Invoke($null,[object[]]@($curve))
Assert ($points.Length -eq 8 -and $points[0][0] -eq 0 -and $points[-1][0] -eq 6 -and $points[3][1] -gt 2) 'native Bezier points retain shape and path direction'
$curveType.GetField('m_Length').SetValue($curve,[single]0)
Assert ($null -eq $geometry.Invoke($null,[object[]]@($curve))) 'degenerate path remains unobserved'

$approachType=[Collections.Generic.Dictionary[object,object]].GetGenericTypeDefinition().MakeGenericType([int],$entityType)
$approaches=[Activator]::CreateInstance($approachType)
$approaches.Add(111,(Entity 111 2))
$approaches.Add(222,(Entity 222 3))
$bound = $crossing.Invoke($null,[object[]]@($approaches,111,111))
Assert ($bound.Index -eq 111 -and $bound.Version -eq 2) 'crosswalk binds to exact current versioned approach'
Assert ($null -eq $crossing.Invoke($null,[object[]]@($approaches,111,222))) 'different crosswalk endpoint owners remain unresolved'
Assert ($null -eq $crossing.Invoke($null,[object[]]@($approaches,333,333))) 'unobserved approach cannot bind a crosswalk'
$nonpublicInstance=[Reflection.BindingFlags]::Instance -bor [Reflection.BindingFlags]::NonPublic
$resultType=$handler.Assembly.GetType('CS2MCP.NextTrafficResult')
$statusField=$resultType.GetField('Status',$nonpublicInstance)
$endpointFailure=$handler.GetMethod('NextLaneEndpointFailure',$privateStatic)
Assert ($null -eq $endpointFailure.Invoke($null,[object[]]@($true,$true,$true))) 'complete endpoint remains admissible'
Assert ($endpointFailure.Invoke($null,[object[]]@($true,$false,$true)) -eq 'edge_lane_missing') 'missing edge direction data is distinct'
Assert ($endpointFailure.Invoke($null,[object[]]@($true,$true,$false)) -eq 'lane_missing') 'missing path data is distinct'
Assert ($endpointFailure.Invoke($null,[object[]]@($true,$false,$false)) -eq 'edge_lane_and_lane_missing') 'both missing native components are explicit'
Assert ($endpointFailure.Invoke($null,[object[]]@($false,$true,$true)) -eq 'lane_unobservable') 'a stale endpoint is never described as a missing component'

$laneStateType=$handler.GetNestedType('NextLaneState',$nested)
$laneState=[Activator]::CreateInstance($laneStateType,$true)
$roadFailure=$handler.GetMethod('NextLaneRoadReadFailure',$privateStatic)
$plain=$roadFailure.Invoke($null,[object[]]@($laneState,'road_lane_limit'))
$unqualified=$resultType.GetField('Data',$nonpublicInstance).GetValue($plain)
Assert ($statusField.GetValue($plain) -eq 'TARGET_UNOBSERVABLE' -and $unqualified.reason -eq 'road_lane_limit' -and
    $null -eq $unqualified.PSObject.Properties['laneIssue']) 'unrelated infrastructure refusals retain their original shape'
$detail=[pscustomobject]@{cause='edge_lane_missing';road='42:1';lane='123:2';hasEdgeLane=$false;hasLane=$true}
$laneStateType.GetField('RoadLaneIssue').SetValue($laneState,$detail)
$blocked=$roadFailure.Invoke($null,[object[]]@($laneState,'road_lane_not_resolved'))
$data=$resultType.GetField('Data',$nonpublicInstance).GetValue($blocked)
Assert ($statusField.GetValue($blocked) -eq 'TARGET_UNOBSERVABLE' -and $data.reason -eq 'road_lane_not_resolved' -and
    $data.laneIssue.cause -eq 'edge_lane_missing' -and $data.laneIssue.lane -eq '123:2') 'legacy refusal stays closed and gains versioned failure evidence'
$selector=$handler.GetMethod('SelectNextLaneRows',$privateStatic)
$connectionType=$handler.GetNestedType('NextLaneConnection',$nested)
$connectionList=[Collections.Generic.List[object]].GetGenericTypeDefinition().MakeGenericType($connectionType)
function LaneKey([string]$versioned,[int]$index) {
    $parts=$versioned.Split(':')
    [Activator]::CreateInstance($keyType,[object[]]@((Entity ([int]$parts[0]) ([int]$parts[1])),$index))
}
function Movement($row) {
    $movement=[Activator]::CreateInstance($connectionType,$true)
    $connectionType.GetField('From').SetValue($movement,(LaneKey $row.from.edge $row.from.lane))
    $connectionType.GetField('To').SetValue($movement,(LaneKey $row.to.edge $row.to.lane))
    $connectionType.GetField('Unsafe').SetValue($movement,[bool]$row.unsafeConnection)
    $connectionType.GetField('Forbidden').SetValue($movement,[bool]$row.forbidden)
    $connectionType.GetField('Turn').SetValue($movement,[string]$row.turn)
    # Receipts before r129 do not name the methods of a movement; those lanes are plain road lanes.
    $mask=if($row.pathMethodMask){[int]$row.pathMethodMask}else{2}
    $connectionType.GetField('Methods').SetValue($movement,[Enum]::ToObject($pathType,$mask))
    $movement
}
function RunSelector($change,$typed,[int]$added=0) {
    $argsArray=[object[]]@($change,$typed,[Enum]::ToObject($pathType,$added),$null)
    $why=$selector.Invoke($null,$argsArray)
    $targets=@{}
    foreach($row in $argsArray[3]){ $targets["$($row.To.Edge.Index):$($row.To.Edge.Version)#$($row.To.Index)"]=$row }
    [pscustomobject]@{Reason=$why;Targets=$(if($null -eq $argsArray[3]){$null}else{$targets})}
}
function SelectMovement([string]$body,$rows,[int]$added=0) {
    $typed=[Activator]::CreateInstance($connectionList)
    foreach($r in $rows){$typed.Add((Movement $r))}
    $values=[object[]]@($parse.Invoke($null,[object[]]@($body)),$null)
    if(!$tryRead.Invoke($null,$values)){throw 'Malformed fixture change'}
    RunSelector $values[1] $typed $added
}
if($EvidenceRoot) {
    $checks=@(
        @{Node=990412;Sha='74E9368FD5F1893034251A670746A88C403551E19A430BC3F50DC4826CE1BD5F'},
        @{Node=991079;Sha='271D9541B0746542BF95D32713C145A4534E55B7310B597A1F9E703ADB4FBC4C'},
        @{Node=991237;Sha='2CBE90D5B46EAEE3D7A9AC6115E1610CB0293104D0646590F8D49C281F5B6476'}
    )
    foreach($e in $checks) {
        $evidence=Join-Path $EvidenceRoot "r126-lanes-$($e.Node)-1-scene-28a67516-frame-38733900.json"
        $original=(Get-FileHash -LiteralPath $evidence).Hash
        Assert ($original -eq $e.Sha) "frozen original $($e.Node) identity"
        $raw=Get-Content -LiteralPath $evidence -Raw | ConvertFrom-Json
        Assert ($raw.status -eq 'OK' -and $raw.frame -eq 38733900 -and $raw.node -eq "$($e.Node):1" -and $raw.data.trafficSavedConnections.Count -eq 0) "same frame $($e.Node), effective paths without saved overrides"
        $groups=@($raw.data.connections|Group-Object { "$($_.from.edge)/$($_.from.lane)" })
        if ($groups.Count -ne 3) { throw 'Expected three observed source lanes' }
        foreach($g in $groups) {
            $safe=@($g.Group|Where-Object {!$_.unsafeConnection -and !$_.forbidden})
            $unsafe=@($g.Group|Where-Object {$_.unsafeConnection -and $_.turn -eq 'uturn' -and $_.to.edge -eq $_.from.edge -and !$_.forbidden})
            if ($safe.Count -ne 2 -or $unsafe.Count -ne 1) { throw "Unexpected original movement family $($g.Name)" }
            $requested=@{kind='connection';fromEdge=$safe[0].from.edge;fromLane=$safe[0].from.lane;toEdge=$safe[0].to.edge;toLane=$safe[0].to.lane;enabled=$false}
            $first=SelectMovement ($requested|ConvertTo-Json -Compress) $g.Group
            $retainedUnsafe="$($unsafe[0].to.edge)#$($unsafe[0].to.lane)"
            $retainedSafe="$($safe[1].to.edge)#$($safe[1].to.lane)"
            $removed="$($safe[0].to.edge)#$($safe[0].to.lane)"
            Assert ($null -eq $first.Reason -and $first.Targets.Count -eq 2 -and $first.Targets[$retainedUnsafe].Unsafe -eq $true -and
              $first.Targets.ContainsKey($retainedSafe) -and !$first.Targets.ContainsKey($removed)) "real $($g.Name) remove named safe route and retain both original witnesses"
            $only=@{kind='turn';fromEdge=$safe[0].from.edge;fromLane=$safe[0].from.lane;turn=$safe[0].turn}
            $strict=SelectMovement ($only|ConvertTo-Json -Compress) $g.Group
            Assert ($strict.Reason -eq 'strict_turn_conflicts_with_retaining_existing_unsafe_uturn' -and $null -eq $strict.Targets) "real $($g.Name) strict turn cannot drop original unsafe U-turn"
            $requested.toEdge=$unsafe[0].to.edge
            $requested.toLane=$unsafe[0].to.lane
            $drop=SelectMovement ($requested|ConvertTo-Json -Compress) $g.Group
            Assert ($drop.Reason -eq 'requested_removal_targets_existing_unsafe_uturn' -and $null -eq $drop.Targets) "real $($g.Name) explicit unsafe U-turn removal is outside scope"
        }
        if ((Get-FileHash -LiteralPath $evidence).Hash -ne $original) { throw 'Frozen evidence changed' }
    }
}

# Exits are kept, added and removed whole.
$leftTurn=@{from=@{edge='111:2';lane=2};to=@{edge='333:2';lane=1};turn='left';unsafeConnection=$true;forbidden=$false;pathMethodMask=16386}
$ahead=@{from=@{edge='111:2';lane=2};to=@{edge='222:2';lane=3};turn='straight';unsafeConnection=$false;forbidden=$false;pathMethodMask=16386}
$bikeOnly=@{from=@{edge='111:2';lane=2};to=@{edge='444:2';lane=6};turn='right';unsafeConnection=$false;forbidden=$false;pathMethodMask=16384}
function ConnectionBody([string]$edge,[int]$lane,[string]$enabled) { "{`"kind`":`"connection`",`"fromEdge`":`"111:2`",`"fromLane`":2,`"toEdge`":`"$edge`",`"toLane`":$lane,`"enabled`":$enabled}" }
$kept=SelectMovement (ConnectionBody '555:2' 0 'true') @($leftTurn,$ahead) 2
Assert ($null -eq $kept.Reason -and $kept.Targets.Count -eq 3 -and $kept.Targets['333:2#1'].Unsafe -and [int]$kept.Targets['333:2#1'].Methods -eq 16386 -and
    [int]$kept.Targets['555:2#0'].Methods -eq 2 -and !$kept.Targets['555:2#0'].Unsafe) 'an existing unsafe left turn is retained as it is and a new exit gets the methods both lanes share'
Assert ((SelectMovement (ConnectionBody '333:2' 1 'false') @($leftTurn,$ahead)).Reason -eq 'requested_removal_targets_existing_unsafe_uturn') 'an unsafe exit is not removed without its own approval'
Assert ((SelectMovement (ConnectionBody '222:2' 3 'false') @($leftTurn,$ahead)).Reason -eq 'request_leaves_source_without_safe_road_exit') 'the last safe exit cannot be removed'
Assert ((SelectMovement (ConnectionBody '222:2' 3 'false') @($ahead,$bikeOnly)).Reason -eq 'request_leaves_source_without_safe_road_exit') 'a bicycle exit is no safe exit for cars'
Assert ((SelectMovement (ConnectionBody '555:2' 0 'false') @($ahead)).Reason -eq 'requested_connections_already_present') 'removing an absent exit changes nothing'
$widened=SelectMovement (ConnectionBody '444:2' 6 'true') @($ahead,$bikeOnly) 16386
Assert ($widened.Targets.Count -eq 2 -and [int]$widened.Targets['444:2#6'].Methods -eq 16386) 'a bicycle-only exit is replaced by one complete row'

$check=$handler.GetMethod('CheckNextLaneRows',$privateStatic)
$endpointType=$handler.GetNestedType('NextLaneEndpoint',$nested)
$endpointMap=[Activator]::CreateInstance([Collections.Generic.Dictionary[object,object]].GetGenericTypeDefinition().MakeGenericType($keyType,$endpointType))
foreach($lane in @(@('111:2',2,$true),@('222:2',3,$false),@('333:2',1,$false))) {
    $entry=[Activator]::CreateInstance($endpointType,$true)
    $endpointType.GetField('Incoming').SetValue($entry,$lane[2])
    $endpointType.GetField('Outgoing').SetValue($entry,!$lane[2])
    $endpointMap.Add((LaneKey $lane[0] $lane[1]),$entry)
}
function RowsReason([string]$targets) {
    $values=[object[]]@($parse.Invoke($null,[object[]]@("{`"kind`":`"rows`",`"edge`":`"111:2`",`"lane`":2,`"targets`":[$targets]}")),$null)
    if(!$tryRead.Invoke($null,$values)){throw 'Malformed rows fixture'}
    $check.Invoke($null,[object[]]@($values[1],$endpointMap))
}
function RowText([string]$edge,[int]$lane,[int]$methods,[string]$unsafe) { "{`"edge`":`"$edge`",`"lane`":$lane,`"methods`":$methods,`"unsafe`":$unsafe}" }
$good=RowText '222:2' 3 16386 'false'
Assert ($null -eq (RowsReason $good)) 'explicit exits on this junction are accepted'
Assert ((RowsReason (RowText '222:3' 3 2 'false')) -eq 'rows_target_not_on_node') 'another version of a road is not this junction'
Assert ((RowsReason (RowText '222:2' 9 2 'false')) -eq 'rows_target_not_on_node') 'a lane the road does not have is refused'
Assert ((RowsReason (RowText '111:2' 2 2 'false')) -eq 'rows_target_not_outgoing') 'an incoming lane is no exit'
Assert ((RowsReason "$good,$good") -eq 'rows_duplicate_target') 'an exit is given once'
Assert ((RowsReason (RowText '222:2' 3 18 'false')) -eq 'rows_methods_unsupported') 'tracks cannot be written as road exits'
Assert ((RowsReason (RowText '222:2' 3 2 'true')) -eq 'rows_no_safe_exit' -and (RowsReason (RowText '222:2' 3 16384 'false')) -eq 'rows_no_safe_exit' -and
    (RowsReason '') -eq 'rows_no_safe_exit') 'at least one safe car exit has to remain'
$statusOf=$handler.GetMethod('NextLaneRefusalStatus',$privateStatic)
Assert ($statusOf.Invoke($null,[object[]]@('rows_target_not_on_node')) -eq 'INVALID_CHANGES' -and
    $statusOf.Invoke($null,[object[]]@('rows_no_safe_exit')) -eq 'NATIVE_PREVIEW_UNSUPPORTED' -and
    $statusOf.Invoke($null,[object[]]@('requested_connections_already_present')) -eq 'NO_CHANGE') 'malformed references, unsupported junctions and no-ops have different statuses'

$differences=$handler.GetMethod('NextLaneDifferences',$privateStatic)
$was=[Activator]::CreateInstance($connectionList)
$is=[Activator]::CreateInstance($connectionList)
$changedAhead=@{}+$ahead
$changedAhead.pathMethodMask=2
foreach($r in @($leftTurn,$ahead)){$was.Add((Movement $r))}
foreach($r in @($changedAhead,$bikeOnly)){$is.Add((Movement $r))}
$listed=$differences.Invoke($null,[object[]]@($was,$is))
Assert (($listed.change -join ',') -eq 'changed,removed,added' -and $listed[0].to.edge -eq '222:2') 'refresh differences name changed, removed and added movements'
Assert ($differences.Invoke($null,[object[]]@($was,$was)).Length -eq 0) 'an unchanged junction lists no difference'
'Managed ABI, geometry and evidence-comparison fixtures only. No ECS world or running game was accessed.'
