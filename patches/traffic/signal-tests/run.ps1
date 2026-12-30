[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [string]$GamePath,

    [Parameter(Mandatory)]
    [string]$TleAssembly,

    [Parameter(Mandatory)]
    [string]$BridgeSourceDir,

    [string]$EvidencePath
)

$ErrorActionPreference = 'Stop'
$game = (Resolve-Path -LiteralPath $GamePath).ProviderPath
$tle = (Resolve-Path -LiteralPath $TleAssembly).ProviderPath
$bridge = (Resolve-Path -LiteralPath $BridgeSourceDir).ProviderPath
$project = Join-Path $PSScriptRoot 'SignalAdapterTests.csproj'

$parameters = @($game, $tle)
if ($EvidencePath) { $parameters += $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($EvidencePath) }
& dotnet run --project $project "--property:GamePath=$game" "--property:BridgeSourceDir=$bridge" -- @parameters
exit $LASTEXITCODE
