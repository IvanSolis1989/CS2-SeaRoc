param(
    [Parameter(Mandatory)][string]$GamePath,
    [Parameter(Mandatory)][string]$TrafficAssembly,
    [Parameter(Mandatory)][string]$BridgeSourceDir,
    [Parameter(Mandatory)][string]$EvidenceRoot,
    [Parameter(Mandatory)][string]$WorkOrder
)

$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'Test-ApprovedUnsafeRemoval.ps1') -GamePath $GamePath -TrafficAssembly $TrafficAssembly -BridgeSourceDir $BridgeSourceDir -EvidenceRoot $EvidenceRoot

$sourceGuard=$handler.GetMethod('NextLaneSourceModeFailure',$privateStatic)
$both=[Enum]::Parse($pathType,'Road, Bicycle')
Assert ($null -eq $sourceGuard.Invoke($null,[object[]]@([Enum]::Parse($pathType,'Road'),$false,$true))) 'a plain road lane can be edited'
Assert ($null -eq $sourceGuard.Invoke($null,[object[]]@($both,$false,$true))) 'a lane shared with bicycles can be edited'
Assert ($sourceGuard.Invoke($null,[object[]]@($both,$true,$true)) -eq 'roundabout_lane_edit_unsupported') 'Traffic ignores saved connections in roundabouts'
Assert ($sourceGuard.Invoke($null,[object[]]@($both,$false,$false)) -eq 'junction_prefab_ref_missing') 'missing node prefab stays an explicit refusal'
Assert ($sourceGuard.Invoke($null,[object[]]@([Enum]::Parse($pathType,'Road, Track'),$false,$true)) -eq 'source_path_methods_unsupported') 'a lane with tracks cannot be edited as a road lane'
Assert ((Classify 'Bicycle' 'Car, Bicycle' '0' $false '') -eq 'bike') 'bicycle-only movement remains visible on a shared prefab'

# r129 readings of the test save, with the exits the approved changes have to leave.
# Traffic generates every saved exit with all methods of the lane. An exit written for bicycles only would come back
# for cars, so the removed movements must not appear at all, whatever their methods.
$order=Get-Content -LiteralPath $WorkOrder -Raw | ConvertFrom-Json -AsHashtable
$cases=@(
    @{File='r129-connection-215297-1-scene-8dd97f66-frame-38733901.json';Node='215297:1';Rows=2;Exit='434024:1#2'},
    @{File='r129-right-991081-1-scene-8dd97f66-frame-38733901.json';Node='991081:1';Rows=3;Exit='434162:1#2'}
)
foreach($case in $cases){
    $real=Get-Content -LiteralPath (Join-Path $EvidenceRoot $case.File) -Raw|ConvertFrom-Json -AsHashtable
    $step=@($order.steps|Where-Object {$_.params.node -eq $case.Node})
    Assert ($real.status -eq 'OK' -and $real.node -eq $case.Node -and $step.Count -eq 1) "$($case.Node) reading and approved change"
    $change=$step[0].params.changes
    $from=@($real.data.connections|Where-Object{$_.from.edge -eq $change.fromEdge -and $_.from.lane -eq $change.fromLane})
    Assert ($from.Count -eq $case.Rows -and @($from|Where-Object{$_.pathMethodMask -ne 16386}).Count -eq 0) "$($case.Node) source is shared by cars and bicycles"
    $outcome=Selection (Parsed-Change $change) $from
    Assert ($null -eq $outcome.Reason -and (@($outcome.Targets.Keys) -join ',') -eq $case.Exit -and
        [int]$outcome.Targets[$case.Exit].Methods -eq 16386 -and !$outcome.Targets[$case.Exit].Unsafe) "$($case.Node) keeps exactly $($case.Exit) with its original methods"

    $foreign=@($real.data.connections|Where-Object{$_.from.edge -ne $change.fromEdge}|Select-Object -First 1)
    Assert ((Selection (Parsed-Change $change) @($from+$foreign)).Reason -eq 'current_source_connections_ambiguous') "$($case.Node) another source lane is not mixed in"
    $tracks=Clone-Data $from
    $tracks[0].pathMethodMask=18
    Assert ((Selection (Parsed-Change $change) $tracks).Reason -eq 'existing_connection_path_methods_unsupported') "$($case.Node) a movement with tracks is not rewritten as a road exit"
}
$ordinary=Clone-Data $change
$ordinary.Remove('approvedUnsafeRemoval')
Assert ((Selection (Parsed-Change $ordinary) $from).Reason -eq 'strict_turn_conflicts_with_retaining_existing_unsafe_uturn') 'a turn change without approval cannot drop the unsafe U-turn'

# The game may split one saved exit into a car lane and a bicycle lane.
$normalizer=$handler.GetMethod('NormalizeNextLaneModeRows',$privateStatic)
function Normalized($rows) {
    $typed=[Activator]::CreateInstance($connectionList)
    foreach($row in $rows){$typed.Add((Movement $row))}
    $argsArray=[object[]]@($typed,$null)
    if(!$normalizer.Invoke($null,$argsArray)){return $null}
    return ,$argsArray[1]
}
$car=Clone-Data ($from | Where-Object {$_.turn -eq 'right'})
$car.pathMethodMask=2
$bicycle=Clone-Data $car
$bicycle.pathMethodMask=16384
$merged=Normalized @($car,$bicycle)
Assert ($merged.Count -eq 1 -and [int]$merged[0].Methods -eq 16386) 'a split exit is edited as one'
Assert ($null -eq (Normalized @($car,$car))) 'the same methods twice are not one exit'
$bicycle.unsafeConnection=$true
Assert ($null -eq (Normalized @($car,$bicycle))) 'halves that disagree on safety are not merged'

$shown=$handler.GetMethod('NextLaneSavedExitsShown',$privateStatic)
$effective=Normalized $from
$savedPorts=@($from | ForEach-Object { $portValue=Port 1 0 0; $portType.GetField('Key').SetValue($portValue,(LaneKey $_.to.edge $_.to.lane)); $portValue })
$flags=@($from | ForEach-Object { [bool]$_.unsafeConnection })
Assert ($shown.Invoke($null,[object[]]@((SavedRows $savedPorts @(2,2,2) $flags),$effective))) 'saved methods narrower than the lane are normal for Traffic'
Assert (-not $shown.Invoke($null,[object[]]@((SavedRows @($savedPorts[0],$savedPorts[1]) @(2,2) $flags),$effective))) 'an exit the saved settings do not name is a difference'
'r129 readings and approved changes only. No game, future readback, or installation was attempted.'
