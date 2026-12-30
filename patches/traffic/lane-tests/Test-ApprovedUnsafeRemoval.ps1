param(
    [Parameter(Mandatory)][string]$GamePath,
    [Parameter(Mandatory)][string]$TrafficAssembly,
    [Parameter(Mandatory)][string]$BridgeSourceDir,
    [Parameter(Mandatory)][string]$EvidenceRoot
)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'Test-Lanes.ps1') -GamePath $GamePath -TrafficAssembly $TrafficAssembly -BridgeSourceDir $BridgeSourceDir -EvidenceRoot $EvidenceRoot

$sourceFile=Join-Path $EvidenceRoot 'r126-lanes-991079-1-scene-28a67516-frame-38733900.json'
$hash=(Get-FileHash -LiteralPath $sourceFile).Hash
Assert ($hash -eq '271D9541B0746542BF95D32713C145A4534E55B7310B597A1F9E703ADB4FBC4C') 'exact approved source original'
$original=Get-Content -LiteralPath $sourceFile -Raw | ConvertFrom-Json -AsHashtable
$rows=@($original.data.connections | Where-Object { $_.from.edge -eq '432726:1' -and $_.from.lane -eq 3 })
$incoming=@($original.data.lanes | Where-Object { $_.edge -eq '432726:1' -and $_.lane -eq 3 })
if ($rows.Count -ne 3 -or $incoming.Count -ne 1) { throw 'Approved source inventory differs' }
function ObservedWitness($row) {
    [ordered]@{edge=$row.to.edge;lane=$row.to.lane;laneEntity=$row.laneEntity;path=$row.path}
}
$positive=[ordered]@{
    kind='turn'; fromEdge=$incoming[0].edge; fromLane=$incoming[0].lane; turn='right'
    approvedUnsafeRemoval=[ordered]@{
        node=$original.node; sourceLane=$incoming[0].laneEntity
        keep=ObservedWitness ($rows | Where-Object {$_.turn -eq 'right'})
        left=ObservedWitness ($rows | Where-Object {$_.turn -eq 'left'})
        unsafeUturn=ObservedWitness ($rows | Where-Object {$_.turn -eq 'uturn'})
    }
}
function Clone-Data($value) {
    ConvertFrom-Json -AsHashtable -NoEnumerate -InputObject (ConvertTo-Json -InputObject $value -Depth 20 -Compress)
}
function Parsed-Change($value) {
    [string]$text=ConvertTo-Json -InputObject $value -Depth 20 -Compress
    $arr=[object[]]@($parse.Invoke($null,[object[]]@($text)),$null)
    if (!$tryRead.Invoke($null,$arr)){return $null}
    return $arr[1]
}
function Movement-Witness($row) {
    $value=Movement $row
    $ref=$row.laneEntity.Split(':')
    $connectionType.GetField('Lane').SetValue($value,(Entity ([int]$ref[0]) ([int]$ref[1])))
    $path=[Array]::CreateInstance([single[]],$row.path.Count)
    for($i=0;$i -lt $row.path.Count;$i++){
        $path.SetValue([single[]]@([single]$row.path[$i][0],[single]$row.path[$i][1]),$i)
    }
    $connectionType.GetField('Path').SetValue($value,$path)
    return $value
}
function Selection($change,$inputRows) {
    $typed=[Activator]::CreateInstance($connectionList)
    foreach($row in $inputRows){$typed.Add((Movement-Witness $row))}
    RunSelector $change $typed
}
$prepared=Parsed-Change $positive
Assert ($null -ne $prepared) 'new approval parses against exact oriented physical witnesses'
$approved=$changeType.GetField('ApprovedUnsafeRemoval').GetValue($prepared)
$matchesScope=$approved.GetType().GetMethod('MatchesScope')
$nodeEntity=Entity 991079 1
$sourceEntity=Entity 2010917 1
Assert ($matchesScope.Invoke($approved,[object[]]@($nodeEntity,$sourceEntity,270.0,0.0,180.0))) 'observed root and source with exact west north south approach bearings'
Assert (-not $matchesScope.Invoke($approved,[object[]]@((Entity 991079 2),$sourceEntity,270.0,0.0,180.0))) 'old root version cannot authorize new scene root'
Assert (-not $matchesScope.Invoke($approved,[object[]]@($nodeEntity,(Entity 2010917 2),270.0,0.0,180.0))) 'old source cannot authorize changed lane version'
Assert (-not $matchesScope.Invoke($approved,[object[]]@($nodeEntity,$sourceEntity,270.0,180.0,0.0))) 'swapped arms are refused'
$outcome=Selection $prepared $rows
$onlyRight='434160:1#2'
Assert ($null -eq $outcome.Reason -and $outcome.Targets.Count -eq 1 -and $outcome.Targets.ContainsKey($onlyRight)) 'real authorization keeps exact safe right and removes only named left and unsafe U-turn'
$anonymous=Clone-Data $positive
$anonymous.Remove('approvedUnsafeRemoval')
$reject=Selection (Parsed-Change $anonymous) $rows
Assert ($reject.Reason -eq 'strict_turn_conflicts_with_retaining_existing_unsafe_uturn') 'ordinary pre-existing right turn does not inherit this scope'
$partial=Selection $prepared @($rows | Where-Object {$_.turn -ne 'left'})
Assert ($null -ne $partial.Reason -and $null -eq $partial.Targets) 'missing observed left is refused'
$extra=Selection $prepared @($rows+$rows[0])
Assert ($null -ne $extra.Reason -and $null -eq $extra.Targets) 'extra observed row is refused'
$stale=Clone-Data $rows
$stale[0].laneEntity='194182:2'
$reject=Selection $prepared $stale
Assert ($reject.Reason -eq 'approved_unsafe_removal_movements_mismatch' -and $null -eq $reject.Targets) 'wrong observed connector version rejected'
$changed=Clone-Data $rows
$changed[0].path[1][0]=[double]$changed[0].path[1][0]+0.125
$reject=Selection $prepared $changed
Assert ($reject.Reason -eq 'approved_unsafe_removal_movements_mismatch' -and $null -eq $reject.Targets) 'changed observed curve rejected'
$misflag=Clone-Data $rows
$misflag[0].unsafeConnection=$false
$reject=Selection $prepared $misflag
Assert ($reject.Reason -eq 'approved_unsafe_removal_movements_mismatch') 'changed unsafe flag rejected'
$others=@($original.data.connections | Where-Object {$_.from.edge -eq '432656:1'})
$reject=Selection $prepared $others
Assert ($null -ne $reject.Reason -and $null -eq $reject.Targets) 'other real approach cannot inherit this permission'
$wrongCurve=Clone-Data $positive
[Array]::Reverse($wrongCurve.approvedUnsafeRemoval.keep.path)
Assert ($null -eq (Parsed-Change $wrongCurve)) 'reversed physical witness is rejected'
$incomplete=Clone-Data $positive
$incomplete.approvedUnsafeRemoval.Remove('unsafeUturn')
Assert ($null -eq (Parsed-Change $incomplete)) 'missing authorization witness is rejected'
$otherTurn=Clone-Data $positive
$otherTurn.turn='left'
Assert ($null -eq (Parsed-Change $otherTurn)) 'approval cannot authorize a different turn'
$duplicate=Clone-Data $positive
$duplicate.approvedUnsafeRemoval.left.laneEntity=$duplicate.approvedUnsafeRemoval.unsafeUturn.laneEntity
Assert ($null -eq (Parsed-Change $duplicate)) 'the two removals must name distinct entities'
$extraOp=Clone-Data $positive
$extraOp.approvedUnsafeRemoval.extra='not allowed'
Assert ($null -eq (Parsed-Change $extraOp)) 'extra authorization field refused'

$rebound=Clone-Data $positive
$rebound.approvedUnsafeRemoval.node='991079:2'
$rebound.approvedUnsafeRemoval.sourceLane='2010917:2'
$rebound.approvedUnsafeRemoval.unsafeUturn.laneEntity='194182:2'
$representation=Parsed-Change $rebound
Assert ($null -ne $representation) 'explicit newly bound envelope can represent identical physical geometry under new versions'
$bound=$changeType.GetField('ApprovedUnsafeRemoval').GetValue($representation)
Assert ($bound.GetType().GetMethod('MatchesScope').Invoke($bound,[object[]]@((Entity 991079 2),(Entity 2010917 2),270.0,0.0,180.0))) 'fresh envelope binds only new versions and same geometry'
$newer=Selection $representation $stale
Assert ($null -eq $newer.Reason -and $newer.Targets.Count -eq 1) 'separately bound fresh tuple still keeps only the physical right route'
Assert ((Get-FileHash -LiteralPath $sourceFile).Hash -eq $hash) 'original live receipt bytes untouched'
'Approved scope comparison fixtures only. No game, native playback, or software installation was attempted.'
