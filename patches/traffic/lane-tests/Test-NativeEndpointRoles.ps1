param(
    [Parameter(Mandatory)][string]$GamePath,
    [Parameter(Mandatory)][string]$TrafficAssembly,
    [Parameter(Mandatory)][string]$BridgeSourceDir,
    [Parameter(Mandatory)][string]$EvidenceRoot
)

$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'Test-Lanes.ps1') -GamePath $GamePath -TrafficAssembly $TrafficAssembly -BridgeSourceDir $BridgeSourceDir -EvidenceRoot $EvidenceRoot

$role=$handler.GetMethod('NextLaneRoadRole',$privateStatic)
function Role([bool]$edge,[bool]$lane,[bool]$node,[bool]$sameOwner,[float]$start,[float]$end,[float]$junction) {
    $delta=OnMap $start $end
    $role.Invoke($null,[object[]]@($edge,$lane,$node,$sameOwner,$delta,$junction)).ToString()
}
Assert ((Role $true $true $false $true 0 1 0) -eq 'Endpoint') 'ordinary signed start-end lane remains an editable endpoint'
Assert ((Role $true $true $false $true 1 0 1) -eq 'Endpoint') 'inverted native EdgeDelta remains editable at the actual endpoint'
Assert ((Role $false $true $true $true 0 0 0) -eq 'EdgeOwnedNodeLane') 'stock edge-owned NodeLane is auxiliary without extra car flags'
Assert ((Role $false $true $true $false 0 0 0) -eq 'Unresolved') 'same NodeLane type on the wrong owner is not silently excluded'
Assert ((Role $false $true $false $true 0 0 0) -eq 'Unresolved') 'unproven missing EdgeLane is not treated as an empty lane'
Assert ((Role $false $false $true $true 0 0 0) -eq 'Unresolved') 'incomplete auxiliary lane component set is not silently excluded'
Assert ((Role $true $true $false $true 0.25 1 0) -eq 'InteriorEdgeLane') 'lane attached elsewhere on the edge does not reach the queried node'
Assert ((Role $true $false $false $true 0.125 0.8 0) -eq 'InteriorEdgeLane') 'native delta can establish an interior lane without inventing an editable path'
Assert ((Role $true $false $false $true 0 0.8 0) -eq 'Unresolved') 'true native endpoint without a Lane path is still refused'
Assert ((Role $true $true $false $true ([single]::NaN) 0.8 0) -eq 'Unresolved') 'unknown native endpoint delta is still refused'

$failures=@(
    @{Node=215195;Sha='B0609893641895375831D6D825486580B72C3D2FDDFC97BAC0784297C4DF8418'},
    @{Node=215176;Sha='B85B14B82101AB1D75E3A7FC7D8250509EA88E79E4A68D71DB75E9055844555B'},
    @{Node=215314;Sha='7CD515538A14477F6486CFFB82D08BDA5FEFEDE0BB3B187852C3946B0FF8389B'},
    @{Node=215125;Sha='B6F470D1105857107D9B02994BF0AA87AD1AC5519812AC2D15F2F41F0336D9B3'}
)
foreach($e in $failures) {
    $name="r126-lanes-$($e.Node)-1-leftscreen-scene-28a67516.json"
    $file=Join-Path $EvidenceRoot $name
    $receipt=Get-Content -LiteralPath $file -Raw | ConvertFrom-Json -AsHashtable
    Assert ((Get-FileHash -LiteralPath $file).Hash -eq $e.Sha -and $receipt.status -eq 'TARGET_UNOBSERVABLE' -and
        $receipt.data.reason -eq 'road_lane_not_resolved' -and !$receipt.data.Contains('laneIssue')) "legacy $($e.Node) original does not invent absent role evidence"
}
'Native role and frozen-record tests only. No world, save or game connection was used.'
