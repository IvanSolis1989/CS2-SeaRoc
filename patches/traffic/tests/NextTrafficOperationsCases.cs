using System;
using System.Text;
using CS2MCP;
using Newtonsoft.Json.Linq;

internal static class NextTrafficOperationsCases
{
    private static readonly string PreviewId = new string('1', 32); // any preview number

    private sealed class Junction : INextTrafficDirectTarget
    {
        internal string Saved = "old";
        private bool m_Updated;
        public bool SceneGone => false;
        public bool Updating => m_Updated;
        public string SceneBlock() => null;
        public string StartBlock() => null;
        public bool Reserve() => true;
        public void Refresh() => m_Updated = true;
        public object Read() => Saved;
        public object Capture() => Saved;
        public string Key(object saved) => (string)saved;
        public Action PrepareRestore(object saved) => () => Saved = (string)saved;
        internal void Frame() => m_Updated = false;
    }

    // What the bridge does around one operation. The game is replaced by a junction, the receipt by its status.
    private sealed class Bridge
    {
        internal readonly NextTrafficOperations Operations = new NextTrafficOperations();
        internal readonly BridgeRequest Request = new BridgeRequest();
        internal string Scene = "s1";
        internal int BrokenReplies;

        internal JObject Reply
        {
            get
            {
                BridgeResponse response = Request.WaitForResponse(0);
                return response == null ? null : JObject.Parse(Encoding.UTF8.GetString(response.Body));
            }
        }

        internal void Run(string unverified, Func<Action<NextTrafficResult>, bool> start, bool blocksScene = true)
            => Operations.Run(Request, "s1", () => Scene, unverified, blocksScene, start,
                unverified == "UNDO_UNVERIFIED" ? "UNDO_REFUSED" : "REFUSED", "not_started",
                result => unverified == "APPLY_UNVERIFIED"
                    ? Operations.Applied(result, PreviewId, "lanes", "1:1", "s1", Scene) : (result, null),
                (result, undoId) =>
                {
                    if (BrokenReplies-- > 0) throw new FormatException("cannot be written as JSON");
                    return BridgeResponse.Json(new { status = result.Status, data = result.Data, undoId });
                }, _ => { });

        internal bool CanUndo => Operations.Undo.TryFind(PreviewId, "lanes", "1:1", "s1", out _);
    }

    private static bool Undo(BridgeRequest request, Action<NextTrafficResult> finish) => true;

    internal static void Run(Action<bool, string> check)
    {
        var bridge = new Bridge();
        Action<NextTrafficResult> report = null;
        bridge.Run("APPLY_UNVERIFIED", finish => { report = finish; return true; });
        check(bridge.Operations.Busy && bridge.Reply == null, "the write slot is held until the operation reports");
        report(new NextTrafficResult("APPLIED_OBSERVED", undo: Undo));
        check(!bridge.Operations.Busy && !bridge.Operations.Fenced("s1") && bridge.Request.NextTrafficMayHaveChanged,
            "an observed write gives the slot back and blocks nothing");
        check(bridge.CanUndo && (string)bridge.Reply["undoId"] == PreviewId, "an observed write can be undone under its preview token");

        foreach (string status in new[] { "APPLY_UNVERIFIED", "UNDO_UNVERIFIED" })
        {
            bridge = new Bridge();
            bridge.Run(status, finish => { finish(new NextTrafficResult(status)); return true; });
            check(!bridge.Operations.Busy && bridge.Operations.Fenced("s1") && !bridge.Operations.Fenced("s2") && !bridge.CanUndo,
                $"{status} blocks traffic in this load only, without keeping the slot");
        }
        foreach (string status in new[] { "REFUSED", "APPLY_UNDONE", "NO_CHANGE" })
        {
            bridge = new Bridge();
            bridge.Run("APPLY_UNVERIFIED", finish => { finish(new NextTrafficResult(status, undo: Undo)); return true; });
            check(!bridge.Operations.Busy && !bridge.Operations.Fenced("s1") && !bridge.CanUndo && (string)bridge.Reply["status"] == status,
                $"{status} blocks nothing and leaves nothing to undo");
        }
        bridge = new Bridge();
        bridge.Run("APPLY_UNVERIFIED", finish => { report = finish; return true; });
        bridge.Scene = "s2";
        report(new NextTrafficResult("APPLIED_OBSERVED", undo: Undo));
        check((string)bridge.Reply["status"] == "APPLY_UNVERIFIED" && !bridge.Operations.Fenced("s2") && !bridge.CanUndo,
            "a write that ends in another scene is unknown there and does not block it");

        bridge = new Bridge();
        bridge.Run("APPLY_UNVERIFIED", finish => false);
        check((string)bridge.Reply["status"] == "REFUSED" && (string)bridge.Reply["data"]["reason"] == "not_started"
            && !bridge.Operations.Busy && !bridge.Operations.Fenced("s1"), "an operation that never started gives the slot back");
        bridge = new Bridge();
        bridge.Run("APPLY_UNVERIFIED", finish => throw new InvalidOperationException());
        check(Unreported(bridge, "APPLY_UNVERIFIED", "InvalidOperationException") && bridge.Operations.Fenced("s1"),
            "an operation that throws on start is answered as unknown");

        // The receipt is described from the readings by the run's callback, before anything is reported.
        foreach (bool broken in new[] { false, true })
        {
            NextTrafficResult Describe(NextTrafficDirectOutcome outcome)
                => broken ? throw new FormatException() : new NextTrafficResult(outcome.Status);
            var junction = new Junction();
            bridge = Advance(junction, "APPLY_UNVERIFIED", finish => NextTrafficDirectRun.Write(junction, "old",
                (original, before) => () => junction.Saved = "new", outcome => finish(Describe(outcome))));
            check(junction.Saved == "new" && !bridge.Operations.Busy && bridge.Operations.Fenced("s1") == broken
                && (broken ? Unreported(bridge, "APPLY_UNVERIFIED") : (string)bridge.Reply["status"] == "APPLIED_OBSERVED"),
                $"write, receipt broken: {broken}");
            bridge = Advance(junction, "UNDO_UNVERIFIED", finish => NextTrafficDirectRun.Undo(junction, "old", "new",
                outcome => finish(Describe(outcome))));
            check(junction.Saved == "old" && !bridge.Operations.Busy && bridge.Operations.Fenced("s1") == broken
                && (broken ? Unreported(bridge, "UNDO_UNVERIFIED") : (string)bridge.Reply["status"] == "UNDONE"),
                $"undo, receipt broken: {broken}");
            bridge = Advance(junction, "REFRESH_UNVERIFIED", finish => NextTrafficDirectRun.Refresh(junction,
                outcome => finish(Describe(outcome))));
            check(!bridge.Operations.Busy && !bridge.Operations.Fenced("s1")
                && (broken ? Unreported(bridge, "REFRESH_UNVERIFIED") : (string)bridge.Reply["status"] == "REFRESHED"),
                $"refresh, receipt broken: {broken}");
        }

        bridge = new Bridge { BrokenReplies = 1 };
        bridge.Run("APPLY_UNVERIFIED", finish => { finish(new NextTrafficResult("APPLIED_OBSERVED", undo: Undo)); return true; });
        check(Unreported(bridge, "APPLY_UNVERIFIED") && !bridge.Operations.Busy && bridge.Operations.Fenced("s1") && bridge.CanUndo,
            "a receipt that cannot be sent is answered as unknown, and its undo record stays usable");
        bridge.Operations.Fail(new Exception());
        check(!bridge.Operations.Busy && Unreported(bridge, "APPLY_UNVERIFIED"), "an answered operation cannot fail again");
    }

    private static bool Unreported(Bridge bridge, string status, string error = "FormatException")
        => (string)bridge.Reply?["status"] == status && (string)bridge.Reply["data"]["error"] == error
            && bridge.Request.NextTrafficMayHaveChanged;

    // As RequestHandlers.AdvanceNextTrafficDirectRun does once per frame.
    private static Bridge Advance(Junction junction, string unverified, Func<Action<NextTrafficResult>, NextTrafficDirectRun> create)
    {
        var bridge = new Bridge();
        NextTrafficDirectRun run = null;
        bridge.Run(unverified, finish => { run = create(finish); return true; });
        for (int frame = 0; frame < 20 && !run.Done; frame++)
        {
            try { run.Advance(); }
            catch (Exception error) { bridge.Operations.Fail(error); break; }
            junction.Frame();
        }
        return bridge;
    }
}
