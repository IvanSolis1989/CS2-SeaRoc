using System;
using System.Collections.Generic;
using CS2MCP;

internal static class NextTrafficDirectWriteCases
{
    // A junction whose lanes follow its saved settings only when the game regenerates them, as Traffic does.
    private sealed class Junction : INextTrafficDirectTarget
    {
        internal string Saved = "none";
        internal string Lanes = "right+straight";
        internal bool Updated;
        internal bool Readable = true;
        internal bool Regenerates = true;
        internal string Block;
        internal string Tool;
        internal bool Gone;
        internal bool Abandoned;
        internal bool RestoreFails;
        internal bool WriteBreaks;
        internal bool RestoreIsLost;
        internal string TrafficRewritesTo;
        internal readonly List<string> Log = new List<string>();
        private bool m_Reserved;

        public bool SceneGone => Gone;
        public bool Updating => Updated;
        public string SceneBlock() => Block;
        public string StartBlock() => Block ?? (Abandoned ? "request_abandoned_before_write" : null) ?? Tool;
        public bool Reserve() => !Abandoned && !m_Reserved && (m_Reserved = true);
        public void Refresh() { Log.Add("refresh"); Updated = true; }
        public object Read() => Readable ? Lanes : null;
        public object Capture() => Saved;
        public string Key(object saved) => (string)saved;

        public Action PrepareRestore(object saved)
        {
            if (RestoreFails) throw new InvalidOperationException("restore");
            return () => { Log.Add("store:" + saved); if (!RestoreIsLost) Saved = (string)saved; };
        }

        internal Action PrepareWrite(object original, object before)
        {
            Log.Add("prepare");
            return () =>
            {
                Log.Add("write");
                Saved = "right";
                if (WriteBreaks) throw new InvalidOperationException("write");
            };
        }

        // End of one rendered frame: lanes are rebuilt from the settings, then the marker is cleaned up.
        internal void Frame()
        {
            if (!Updated || !Regenerates) return;
            if (TrafficRewritesTo != null && Saved != "none") { Saved = TrafficRewritesTo; TrafficRewritesTo = null; }
            Lanes = Saved == "right" ? "right" : "right+straight";
            Updated = false;
        }

        internal void NewRequest() => m_Reserved = false;
    }

    private static NextTrafficDirectOutcome Run(Junction junction, Func<Action<NextTrafficDirectOutcome>, NextTrafficDirectRun> create,
        Action<int> everyFrame = null)
    {
        NextTrafficDirectOutcome outcome = null;
        int reports = 0;
        junction.NewRequest();
        NextTrafficDirectRun run = create(result => { outcome = result; reports++; });
        for (int frame = 0; frame < 40 && !run.Done; frame++)
        {
            everyFrame?.Invoke(frame);
            run.Advance();
            junction.Frame();
        }
        run.Advance();
        return reports == 1 ? outcome : throw new Exception($"an operation reports exactly once, not {reports} times");
    }

    private static NextTrafficDirectOutcome Write(Junction junction, Action<int> everyFrame = null, string previewed = "none")
        => Run(junction, finish => NextTrafficDirectRun.Write(junction, previewed, junction.PrepareWrite, finish), everyFrame);

    private static NextTrafficDirectOutcome Undo(Junction junction, NextTrafficDirectOutcome written, Action<int> everyFrame = null)
        => Run(junction, finish => NextTrafficDirectRun.Undo(junction, written.Original, written.WrittenKey, finish), everyFrame);

    internal static void Run(Action<bool, string> check)
    {
        var junction = new Junction { Lanes = "right+straight(old save)" };
        NextTrafficDirectOutcome written = Write(junction);
        check(written.Status == "APPLIED_OBSERVED" && (string)written.After == "right" && written.Frames == 1, "a readable write is reported as observed");
        check((string)written.Before == "right+straight", "the baseline is read after the refresh, not taken from an old save");
        check(string.Join(",", junction.Log) == "refresh,prepare,write,refresh", "lanes are refreshed before and after one single write");
        check((string)written.Original == "none" && written.WrittenKey == "right", "undo keeps the original and what is really saved");
        NextTrafficDirectOutcome undone = Undo(junction, written);
        check(undone.Status == "UNDONE" && junction.Saved == "none" && (string)undone.After == "right+straight", "undo restores settings and lanes");
        check(Write(junction).Status == "APPLIED_OBSERVED", "the same change can be written again after undo");

        junction = new Junction { TrafficRewritesTo = "none" };
        written = Write(junction);
        check(written.Status == "APPLIED_OBSERVED" && written.WrittenKey == "none", "Traffic clearing the junction in the same frame is reported, not hidden");
        check(Undo(junction, written).Status == "UNDONE", "settings Traffic cleared can still be restored");

        junction = new Junction();
        written = Write(junction);
        junction.Saved = "someone else";
        undone = Undo(junction, written);
        check(undone.Status == "UNDO_REFUSED" && undone.Reason == "saved_value_not_ours" && junction.Saved == "someone else",
            "undo never overwrites later settings");

        junction = new Junction { WriteBreaks = true };
        written = Write(junction);
        check(written.Status == "APPLY_UNDONE" && written.Reason == "write_exception" && junction.Saved == "none",
            "a write that throws half way is reverted");
        junction = new Junction { WriteBreaks = true, RestoreFails = true };
        check(Write(junction).Status == "APPLY_UNVERIFIED", "a failed revert is not reported as undone");

        junction = new Junction();
        written = Write(junction, frame => { if (frame == 2) junction.Block = "native_simulation_not_paused"; });
        check(written.Status == "APPLY_UNDONE" && written.Reason == "native_simulation_not_paused" && junction.Saved == "none",
            "resuming the simulation before readback reverts the write even though it is no longer paused");
        junction = new Junction();
        written = Write(junction, frame => junction.Regenerates = frame < 1);
        check(written.Status == "APPLY_UNDONE" && written.Reason == "readback_timeout" && junction.Saved == "none", "lanes that never regenerate revert the write");
        junction = new Junction();
        written = Write(junction, frame => junction.Readable = frame < 2);
        check(written.Status == "APPLY_UNDONE" && written.Reason == "readback_incomplete" && written.After == null, "an unreadable junction reverts the write");
        junction = new Junction();
        written = Write(junction, frame => junction.Gone = frame == 2);
        check(written.Status == "APPLY_UNVERIFIED" && !junction.Log.Contains("store:none"), "nothing is written into another scene");

        foreach ((string reason, Action<Junction> set) in new (string, Action<Junction>)[]
        {
            ("native_simulation_not_paused", row => row.Block = "native_simulation_not_paused"),
            ("native_test_profile_unverified", row => row.Block = "native_test_profile_unverified"),
            ("active_tool_not_default", row => row.Tool = "active_tool_not_default"),
            ("request_abandoned_before_write", row => row.Abandoned = true),
            ("saved_value_changed", row => row.Saved = "changed after preview"),
        })
        {
            foreach (int when in new[] { 0, 1 })
            {
                junction = new Junction();
                written = Write(junction, frame => { if (frame == when) set(junction); });
                check(written.Status == "REFUSED" && written.Reason == reason && !junction.Log.Contains("write"),
                    $"{reason} at frame {when} refuses before any setting is written");
                check(written.RefreshIssued == junction.Log.Contains("refresh"), $"{reason} at frame {when} says whether lanes were refreshed");
            }
        }
        junction = new Junction();
        written = Run(junction, finish => NextTrafficDirectRun.Write(junction, "none",
            (_, _) => throw new InvalidOperationException("lane left the road"), finish));
        check(written.Status == "REFUSED" && written.Reason == "traffic_binding_changed" && junction.Saved == "none", "rows that no longer resolve are refused before writing");

        junction = new Junction();
        written = Write(junction);
        junction.RestoreIsLost = true;
        undone = Undo(junction, written);
        check(undone.Status == "UNDO_UNVERIFIED" && undone.Frames == NextTrafficDirectRun.FrameLimit, "undo that does not read back is not claimed");

        junction = new Junction { Lanes = "right+straight(old save)" };
        NextTrafficDirectOutcome refreshed = Run(junction, finish => NextTrafficDirectRun.Refresh(junction, finish));
        check(refreshed.Status == "REFRESHED" && (string)refreshed.Before == "right+straight(old save)" && (string)refreshed.After == "right+straight"
            && string.Join(",", junction.Log) == "refresh", "refresh rebuilds lanes and writes no setting");
        junction = new Junction { Regenerates = false };
        check(Run(junction, finish => NextTrafficDirectRun.Refresh(junction, finish)).Status == "REFRESH_UNVERIFIED", "refresh without new lanes is not claimed");
    }
}
