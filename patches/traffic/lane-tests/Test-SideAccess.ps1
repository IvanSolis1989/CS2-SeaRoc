param(
    [Parameter(Mandatory)][string]$GamePath,
    [Parameter(Mandatory)][string]$TrafficAssembly,
    [Parameter(Mandatory)][string]$BridgeSourceDir
)

$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'Test-Lanes.ps1') -GamePath $GamePath -TrafficAssembly $TrafficAssembly -BridgeSourceDir $BridgeSourceDir

# A junction (node 900) of two two-way roads and a one-way ramp that only enters. Lane entities are 1000 and up.
$pathNode=$game.GetType('Game.Pathfind.PathNode',$true)
$nativeLaneType=$game.GetType('Game.Net.Lane',$true)
$carFlags=$game.GetType('Game.Net.CarLaneFlags',$true)
$connectorType=$handler.GetNestedType('NextLaneConnector',$nested)
$junctionType=$handler.GetNestedType('NextLaneState',$nested)
$portRowType=$handler.GetNestedType('NextLaneEndpoint',$nested)
$attribute=$handler.GetMethod('AttributeNextLaneConnectors',$privateStatic)
$portNode=$pathNode.GetConstructor([type[]]@($entityType,[byte],[byte]))
$ownNode=$pathNode.GetConstructor([type[]]@($entityType,[uint16]))
$partway=$pathNode.GetConstructor([type[]]@($pathNode,[float]))
$west=11; $east=12; $ramp=13; $node=900
function RoadEnd([int]$edge,[int]$lane,[int]$segment) { $portNode.Invoke([object[]]@((Entity $edge 1),[byte]$lane,[byte]$segment)) }
function Own([int]$lane) { $ownNode.Invoke([object[]]@((Entity $node 1),[uint16]$lane)) }
function Along($at,[float]$position) { $partway.Invoke([object[]]@($at,$position)) }
function Connector([int]$entity,$start,$middle,$end,[string]$flags) {
    $path=[Activator]::CreateInstance($nativeLaneType)
    $nativeLaneType.GetField('m_StartNode').SetValue($path,$start)
    $nativeLaneType.GetField('m_MiddleNode').SetValue($path,$middle)
    $nativeLaneType.GetField('m_EndNode').SetValue($path,$end)
    $row=[Activator]::CreateInstance($connectorType,$true)
    $connectorType.GetField('Lane').SetValue($row,(Entity $entity 1))
    $connectorType.GetField('Path').SetValue($row,$path)
    $connectorType.GetField('Flags').SetValue($row,[Enum]::Parse($carFlags,$flags))
    $connectorType.GetField('Methods').SetValue($row,[Enum]::Parse($pathType,'Road'))
    return $row
}
function Junction($connectors) {
    $state=[Activator]::CreateInstance($junctionType,$true)
    $junctionType.GetField('Node').SetValue($state,(Entity $node 1))
    foreach($edge in $west,$east,$ramp) { $junctionType.GetField('EdgeByIndex').GetValue($state).Add($edge,(Entity $edge 1)) }
    foreach($lane in @($west,2,$true),@($west,3,$false),@($east,2,$true),@($east,3,$false),@($ramp,0,$true)) {
        $key=[Activator]::CreateInstance($keyType,[object[]]@((Entity $lane[0] 1),$lane[1]))
        $port=[Activator]::CreateInstance($portRowType,$true)
        $portRowType.GetField('Key').SetValue($port,$key)
        $portRowType.GetField('Incoming').SetValue($port,$lane[2])
        $portRowType.GetField('Outgoing').SetValue($port,!$lane[2])
        $junctionType.GetField('Endpoints').GetValue($state).Add($key,$port)
    }
    $rows=[Activator]::CreateInstance([Collections.Generic.List[object]].GetGenericTypeDefinition().MakeGenericType($connectorType))
    foreach($row in $connectors) { $rows.Add($row) }
    [void]$attribute.Invoke($null,[object[]]@($state,$rows))
    return $state
}
$toJson=$json.GetType('Newtonsoft.Json.JsonConvert',$true).GetMethod('SerializeObject',[type[]]@([object]))
function Json($value) { $toJson.Invoke($null,[object[]](,$value)) }
function Output($state) { Json $junctionType.GetMethod('Describe').Invoke($state,@()) }

$movements=@(
    (Connector 1000 (RoadEnd $west 2 4) (Own 0) (RoadEnd $east 3 0) 'Forward'),
    (Connector 1001 (RoadEnd $east 2 4) (Own 1) (RoadEnd $west 3 0) 'Forward'),
    (Connector 1002 (RoadEnd $ramp 0 4) (Own 2) (RoadEnd $west 3 0) 'TurnRight, Yield')
)
$ordinary=(Output (Junction $movements)) | ConvertFrom-Json -AsHashtable
Assert (($ordinary.Keys -join ',') -ceq 'node,scope,trafficVersion,lanes,connections,trafficSavedConnections,trafficSavedPriorities,approaches,excludedRoadSublanes,crosswalkInventoryComplete,crosswalkReason,crosswalks') 'an ordinary junction keeps exactly its former fields'
Assert ($ordinary.connections.Count -eq 3 -and $ordinary.connections[2].from.edge -eq '13:1' -and $ordinary.connections[2].to.lane -eq 3 -and
    $ordinary.connections[2].turn -eq 'right' -and $ordinary.connections[2].nativePriority -eq 'yield') 'ordinary movements keep roads, lanes, turn and priority'

# The game ends such a lane at the middle node of a movement, with a position along it.
$side=@(
    (Connector 1003 (RoadEnd 501 1 0) (Own 3) (Along (Own 1) 0.4) 'Unsafe, SideConnection, Yield, TurnRight'),
    (Connector 1004 (Along (Own 0) 0.7) (Own 4) (RoadEnd 501 0 0) 'Unsafe, SideConnection, TurnRight')
)
$mixedState=Junction ($side + $movements)
$mixed=(Output $mixedState) | ConvertFrom-Json -AsHashtable
Assert ((Json $mixed.connections) -ceq (Json $ordinary.connections)) 'a building access changes none of the road movements'
Assert ($mixed.sideAccessConnections.Count -eq 2 -and !$mixed.Contains('unresolvedRoadConnections') -and !$mixed.Contains('roadConnectionsComplete')) 'a junction with building accesses is completely attributed'
Assert ($mixed.sideAccessConnections[0].direction -eq 'side_to_junction' -and $mixed.sideAccessConnections[0].sideRoadIndex -eq 501 -and
    $mixed.sideAccessConnections[0].joins.laneEntity -eq '1001:1' -and $mixed.sideAccessConnections[0].joins.from.edge -eq '12:1') 'an access into the junction names the movement it joins'
Assert ($mixed.sideAccessConnections[1].direction -eq 'junction_to_side' -and $mixed.sideAccessConnections[1].joins.laneEntity -eq '1000:1') 'an access out of the junction names the movement it leaves'

$failure=$handler.GetMethod('NextLaneRoadReadFailure',$privateStatic)
foreach($case in @(
    @{Name='without the game''s side connection flag';Reason='road_connection_edge_unobserved';Row=(Connector 1005 (RoadEnd 501 1 0) (Own 3) (Along (Own 1) 0.4) 'Yield')},
    @{Name='joining no observed movement';Reason='road_connection_edge_unobserved';Row=(Connector 1005 (RoadEnd 501 1 0) (Own 3) (Along (Own 9) 0.4) 'SideConnection')},
    @{Name='between two foreign roads';Reason='road_connection_edge_unobserved';Row=(Connector 1005 (RoadEnd 501 1 0) (Own 3) (RoadEnd 502 1 0) 'SideConnection')},
    @{Name='with only junction-owned ends';Reason='road_connection_edge_unobserved';Row=(Connector 1005 (Own 5) (Own 6) (Own 7) 'SideConnection')},
    @{Name='from a road lane into the junction';Reason='road_connection_edge_unobserved';Row=(Connector 1005 (RoadEnd $ramp 0 4) (Own 3) (Along (Own 1) 0.4) 'SideConnection')},
    @{Name='from a lane that does not enter';Reason='road_connection_endpoint_unobserved';Row=(Connector 1005 (RoadEnd $west 3 4) (Own 3) (RoadEnd $east 3 0) 'Forward')}
)) {
    $state=Junction ($movements + $case.Row)
    $read=(Output $state) | ConvertFrom-Json -AsHashtable
    Assert ($read.connections.Count -eq 3 -and !$read.Contains('sideAccessConnections') -and $read.roadConnectionsComplete -eq $false -and
        $read.unresolvedRoadConnections.Count -eq 1 -and $read.unresolvedRoadConnections[0].laneEntity -eq '1005:1' -and
        $read.unresolvedRoadConnections[0].reason -eq $case.Reason) "a lane $($case.Name) is listed as unresolved, not as a movement"
    $refused=$failure.Invoke($null,[object[]]@($state,$case.Reason))
    $status=$refused.GetType().GetField('Status',[Reflection.BindingFlags]'Instance,NonPublic,Public').GetValue($refused)
    $data=(Json $refused.GetType().GetField('Data',[Reflection.BindingFlags]'Instance,NonPublic,Public').GetValue($refused)) | ConvertFrom-Json -AsHashtable
    Assert ($status -eq 'TARGET_UNOBSERVABLE' -and $data.reason -eq $case.Reason -and $data.unresolvedRoadConnections[0].laneEntity -eq '1005:1') "a refused change names the lane $($case.Name)"
}

# Who may see an incompletely attributed junction: only the plain read.
[void][Reflection.Assembly]::LoadFrom((Join-Path $managed 'Colossal.Mono.Cecil.dll'))
$image=[Colossal.Mono.Cecil.AssemblyDefinition]::ReadAssembly((Join-Path $dir 'bin/Debug/CS2MCP.dll'))
$owner=$image.MainModule.GetType('CS2MCP.RequestHandlers')
$readers=foreach($type in @($owner)+@($owner.NestedTypes)) { foreach($method in $type.Methods) { if($method.HasBody) { foreach($i in $method.Body.Instructions) {
    if($i.OpCode.Name -like 'call*' -and $i.Operand.Name -eq 'ReadNextTrafficLaneState') { "$($method.Name)=$($i.Previous.OpCode.Name)" }
} } } }
Assert ((($readers | Sort-Object) -join ',') -ceq 'PlanNextLaneEdit=ldc.i4.0,Read=ldc.i4.0,ReadNextTrafficLanes=ldc.i4.1') 'planning, writing and reading back still need every connection attributed'
'Attribution of constructed lanes only. No world, save or game connection was used.'
