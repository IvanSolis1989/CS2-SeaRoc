# Signal adapter offline checks

Run with a .NET 8 SDK, a local Cities: Skylines II installation, the reviewed TLE managed DLL and the restored Next bridge source. The upstream bridge source and the TLE release files are separate inputs.

```powershell
./patches/traffic/signal-tests/run.ps1 -GamePath 'X:/Cities Skylines II' -TleAssembly 'X:/Mods/TrafficLightsEnhancement/C2VM.TrafficLightsEnhancement.dll' -BridgeSourceDir './.bridge/CS2MCP.Bridge'
```

The test program checks the exact release identity and runs the actual TLE configuration setters and timing calculation on detached value types. It also checks the source-pinned public group-reader and offset-setter signatures. Request validation and the write/read-back state transitions use simulated group snapshots and an injected invocation callback. The concurrent-green rule runs through the actual TLE overlap classifier on give-way overlap flags, and the undo ownership check runs on actual TLE components. A passing run ends with `TOTAL 59`.

Pass the optional -EvidencePath to save the actual native configuration projections as JSON. The evidence excludes generated traffic phases and world effects.

The suite does not start the game, open its bridge, create a Unity world, apply a signal setting, or verify a write against a loaded city. No vendor source or binaries are distributed with the harness.
