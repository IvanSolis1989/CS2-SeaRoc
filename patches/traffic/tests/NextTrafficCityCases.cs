using System;
using System.Linq;
using CS2MCP;

internal static class NextTrafficCityCases
{
    // The city build passes experimental: false; only the two test builds stop the whole bridge.
    internal static void Run(Action<bool, string> check)
    {
        string[] trafficChanges =
        {
            NextTrafficRequest.PreviewLanes, NextTrafficRequest.PreviewSignals, NextTrafficRequest.ApplyLanes,
            NextTrafficRequest.ApplySignals, NextTrafficRequest.RefreshLanes,
        };
        string[] undo = { NextTrafficRequest.UndoLanes, NextTrafficRequest.UndoSignals };
        string[] construction =
        {
            "/build/road", "/build/place", "/build/demolish", "/build/zone", "/build/junction", "/build/preview/road",
            "/transit/lines/create", "/game/save", "/game/load", "/sim/run", "/sim/control", "/ui/popups/dismiss",
        };

        var executing = new NextTrafficWriteGate(activeRequest: true, currentSceneBlocked: false, experimental: false);
        check(executing.Busy && trafficChanges.Concat(undo).Concat(construction).All(route => executing.BlocksRoute(route, mutating: true)),
            "city: a running traffic operation still owns the write slot");

        var unknown = new NextTrafficWriteGate(activeRequest: false, currentSceneBlocked: true, experimental: false);
        check(trafficChanges.All(route => unknown.BlocksRoute(route, mutating: true)), "city: unknown outcome stops further traffic changes");
        check(unknown.Refusal == "traffic writes are locked for this load after an undetermined traffic result; reload the city to unlock, "
            + "other construction is not affected", "city: the lock names its cause and what ends it");
        check(executing.Refusal == "a native traffic operation owns the bridge write slot"
            && new NextTrafficWriteGate(false, currentSceneBlocked: true, experimental: true).Refusal == executing.Refusal,
            "city: a running operation, and every refusal of the test builds, keeps its wording");
        check(undo.All(route => !unknown.BlocksRoute(route, mutating: true)), "city: unknown outcome keeps traffic undo available");
        check(construction.All(route => !unknown.BlocksRoute(route, mutating: true)), "city: unknown outcome never stops ordinary construction, saving or loading");
        check(!unknown.Busy && unknown.TrafficBlocked, "city: popups and timed runs go on while receipts still report the traffic fence");
        check(!unknown.BlocksRoute(NextTrafficRequest.ReadLanes, mutating: false), "city: traffic stays readable");

        var executingWhileUnknown = new NextTrafficWriteGate(true, true, false);
        check(undo.Concat(construction).All(route => executingWhileUnknown.BlocksRoute(route, mutating: true)),
            "city: an undo in progress owns the write slot like any other operation");

        var reloaded = new NextTrafficWriteGate(false, false, false);
        check(trafficChanges.All(route => !reloaded.BlocksRoute(route, mutating: true)) && !reloaded.TrafficBlocked,
            "city: another scene lifts the traffic fence");
    }
}
