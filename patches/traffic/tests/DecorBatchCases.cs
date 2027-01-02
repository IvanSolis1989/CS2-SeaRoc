using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Text;
using CS2MCP;
using Newtonsoft.Json.Linq;

internal static class DecorBatchCases
{
    internal static void Run(Action<bool, string> check)
    {
        Bodies(check);
        Shapes(check);
        Outcomes(check);
        Demolition(check);
    }

    private static string Prop(string op, string more = "\"prefab\":\"GardenBench01\",\"x\":1.5,\"z\":-2") => "{\"op\":\"" + op + "\"," + more + "}";
    private static string Surface(string op, string nodes, string prefab = "Tiles Surface 01")
        => "{\"op\":\"" + op + "\",\"prefab\":\"" + prefab + "\",\"nodes\":" + nodes + "}";
    private static string Body(string[] props, params string[] surfaces)
        => "{\"props\":[" + string.Join(",", props ?? new string[0]) + "],\"surfaces\":[" + string.Join(",", surfaces) + "]}";
    private static string Square(double x, double z, double side) => FormattableString.Invariant($"[[{x},{z}],[{x + side},{z}],[{x + side},{z + side}],[{x},{z + side}]]");

    private static void Bodies(Action<bool, string> check)
    {
        List<DecorItem> items = DecorBatchRequest.Parse(Body(new[] { Prop("2027-01-02T00:00:00"), Prop("B2", "\"prefab\":\"GardenBench01\",\"x\":1,\"z\":2,\"rotation\":270.5") },
            Surface("S1", "[[0,0],[10,0],[10,20],[0,20]]")), out string problem);
        check(problem == null && string.Join(",", items.Select(i => i.Op + ":" + i.Kind)) == "2027-01-02T00:00:00:prop,B2:prop,S1:surface"
            && items[0].Rotation == 0 && (items[0].X, items[0].Z) == (1.5f, -2f) && items[1].Rotation == 270.5f
            && (items[2].X, items[2].Z) == (5f, 10f) && items[2].Nodes.Length == 4, "decor batch: props come first, rotation defaults to 0, a surface's place is the mean of its nodes");
        DecorBatchRequest.Parse("{\"surfaces\":[" + Surface("S1", Square(0, 0, 5)) + "]}", out problem);
        check(problem == null, "decor batch: props may be left out");
        string[] many = Enumerable.Range(0, 500).Select(i => Prop("p" + i)).ToArray();
        DecorBatchRequest.Parse(Body(many), out problem);
        check(problem == null, "decor batch: 500 entries are accepted");

        var refused = new Dictionary<string, string>
        {
            ["no body"] = null,
            ["an empty batch"] = Body(null),
            ["501 entries across both lists"] = Body(many, Surface("S1", Square(0, 0, 5))),
            ["one op used by a prop and a surface"] = Body(new[] { Prop("A") }, Surface("A", Square(0, 0, 5))),
            ["an op of 65 characters"] = Body(new[] { Prop(new string('a', 65)) }),
            ["a height, which this version does not take"] = Body(new[] { Prop("A", "\"prefab\":\"X\",\"x\":0,\"z\":0,\"y\":3") }),
            ["a repeated key"] = Body(new[] { Prop("A", "\"prefab\":\"X\",\"x\":0,\"x\":1,\"z\":0") }),
            ["dryRun in the body"] = "{\"dryRun\":true,\"props\":[" + Prop("A") + "]}",
            ["a coordinate off the map"] = Body(new[] { Prop("A", "\"prefab\":\"X\",\"x\":7168.5,\"z\":0") }),
            ["a coordinate given as text"] = Body(new[] { Prop("A", "\"prefab\":\"X\",\"x\":\"1\",\"z\":0") }),
            ["a rotation that is not finite"] = Body(new[] { Prop("A", "\"prefab\":\"X\",\"x\":0,\"z\":0,\"rotation\":1e99") }),
            ["a surface with two nodes"] = Body(null, Surface("S", "[[0,0],[5,0]]")),
            ["a node with a height"] = Body(null, Surface("S", "[[0,0,0],[5,0,0],[5,5,0]]")),
            ["props that are not a list"] = "{\"props\":{},\"surfaces\":[" + Surface("S", Square(0, 0, 5)) + "]}",
        };
        foreach (KeyValuePair<string, string> item in refused)
        {
            DecorBatchRequest.Parse(item.Value, out problem);
            check(!string.IsNullOrEmpty(problem), "decor batch: refuses " + item.Key);
        }

        const string remove = "{\"items\":[{\"op\":\"B1\",\"index\":12,\"version\":3,\"prefab\":\"GardenBench01\",\"x\":1,\"z\":2}]}";
        items = DecorBatchRequest.ParseRemoval(remove, out problem);
        check(problem == null && (items.Single().Index, items.Single().Version) == (12, 3), "decor remove: entity ids are read");
        foreach (string body in new[] { remove.Replace("\"index\":12,", ""), remove.Replace("12", "12.5"), remove.Replace("12", "99999999999999999999"), remove.Replace("\"z\":2", "\"z\":2,\"force\":true"), "{\"items\":[]}" })
        {
            DecorBatchRequest.ParseRemoval(body, out problem);
            check(!string.IsNullOrEmpty(problem), "decor remove: refuses " + body);
        }
    }

    private static string Faults(string body)
    {
        List<DecorItem> items = DecorBatchRequest.Parse(body, out string problem);
        if (problem != null) throw new Exception(problem);
        return string.Join(" ", DecorBatchRequest.CheckShapes(items).Select(row => row.op + ":" + row.reason));
    }

    private static void Shapes(Action<bool, string> check)
    {
        void Expect(string expected, string name, params string[] nodes)
        {
            string got = Faults(Body(null, nodes.Select((n, i) => Surface("S" + i, n)).ToArray()));
            check(got == expected, $"decor shapes: {name}: [{got}]");
        }
        Expect("", "a square is fine", Square(0, 0, 5));
        Expect("", "the same square the other way round is fine", "[[0,5],[5,5],[5,0],[0,0]]");
        Expect("", "a concave L with a node in the middle of an edge is fine", "[[0,0],[5,0],[10,0],[10,4],[4,4],[4,10],[0,10]]");
        Expect("S0:short_edge", "the first node repeated at the end", "[[0,0],[5,0],[5,5],[0,5],[0,0]]");
        Expect("S0:short_edge", "nodes 0.39 m apart", "[[0,0],[5,0],[5,5],[4.61,5],[0,5]]");
        Expect("S0:self_intersecting", "a bow tie", "[[0,0],[5,5],[5,0],[0,5]]");
        Expect("S0:self_intersecting", "a node touching another edge", "[[0,0],[10,0],[10,5],[5,0],[0,5]]");
        Expect("S0:self_intersecting", "an edge folding back on the one before", "[[0,0],[10,0],[4,0],[0,5]]");
        Expect("S0:too_small", "1.5 m by 1.5 m", Square(0, 0, 1.5));

        Expect("", "two squares sharing an edge", Square(0, 0, 5), Square(5, 0, 5));
        Expect("", "an L and the square that fills its corner", "[[0,0],[10,0],[10,4],[4,4],[4,10],[0,10]]", "[[4,4],[10,4],[10,10],[4,10]]");
        Expect("", "0.05 m of overlap", Square(0, 0, 5), Square(4.95, 0, 5));
        Expect("S1:surface_overlap", "0.2 m of overlap", Square(0, 0, 5), Square(4.8, 0, 5));
        Expect("S1:surface_overlap", "one inside the other", Square(0, 0, 20), Square(8, 8, 3));
        Expect("S1:surface_overlap", "the same square twice, wound the other way", Square(0, 0, 5), "[[0,5],[5,5],[5,0],[0,0]]");
        Expect("S1:surface_overlap", "two strips crossing with no node inside the other", "[[0,10],[30,10],[30,12],[0,12]]", "[[10,0],[12,0],[12,30],[10,30]]");
        Expect("", "a square in the open mouth of a U", "[[0,0],[12,0],[12,10],[10,10],[10,2],[2,2],[2,10],[0,10]]", "[[3,3],[9,3],[9,9],[3,9]]");
        Expect("S0:short_edge S2:surface_overlap", "every problem is listed, and a broken shape is not compared", "[[0,0],[0.1,0],[5,5],[0,5]]", Square(0, 0, 5), Square(1, 1, 5));

        // 200 concentric rings, one node pair per 6 degrees, each open at one end: every box lies inside the next one.
        (float x, float z)[] Ring(int inner, double width)
        {
            (float x, float z) At(double r, int i) => ((float)(r * Math.Cos(i * 0.1)), (float)(r * Math.Sin(i * 0.1)));
            return Enumerable.Range(0, 63).Select(i => At(inner + width, i)).Concat(Enumerable.Range(0, 63).Reverse().Select(i => At(inner, i))).ToArray();
        }
        List<(float x, float z)[]> rings = Enumerable.Range(0, 200).Select(i => Ring(20 + i, 1)).ToList();
        check(rings.All(ring => DecorGeometry.Fault(ring, out _) == null), "decor shapes: the rings are usable shapes");
        var clock = Stopwatch.StartNew();
        int clear = DecorGeometry.OverlappingPairs(rings).Count;
        long spent = clock.ElapsedMilliseconds;
        check(clear == 0 && spent < 5000, $"decor shapes: 200 nested rings of 126 nodes do not overlap and do not stall the game: {clear} pairs, {spent} ms");
        rings[120] = Ring(140, 1.3);
        check(string.Join(" ", DecorGeometry.OverlappingPairs(rings)) == "(120, 121)", "decor shapes: the one ring that is too wide is the only pair found");

        check(Faults(Body(new[] { Prop("A", "\"prefab\":\"Lamp\",\"x\":1,\"z\":2,\"rotation\":0"), Prop("B", "\"prefab\":\"lamp\",\"x\":1,\"z\":2,\"rotation\":360"),
            Prop("C", "\"prefab\":\"Lamp\",\"x\":1,\"z\":2,\"rotation\":90"), Prop("D", "\"prefab\":\"Lamp\",\"x\":3,\"z\":2") })) == "B:duplicate",
            "decor shapes: the same prefab, place and direction twice is a duplicate; another direction is not");

        (float x, float z)[] l = { (0, 0), (10, 0), (10, 4), (4, 4), (4, 10), (0, 10) };
        check(DecorGeometry.TouchesBox(l, 1, 1, 2, 2) && DecorGeometry.TouchesBox(l, -5, -5, 50, 50) && DecorGeometry.TouchesBox(l, 9, -5, 20, 20)
            && !DecorGeometry.TouchesBox(l, 6, 6, 9, 9) && !DecorGeometry.TouchesBox(l, 11, 0, 20, 20), "decor shapes: a surface is listed when it touches the box, not when only its bounds do");
        check(Math.Abs(DecorGeometry.Area(l) - 64) < 1e-6, "decor shapes: area");

        JObject reply = Read(DecorBatchRequest.Invalid(new[] { new DecorRejection("B1", "in_water", "deep") }), out int status);
        check(status == 400 && (string)reply["error"] == "decor_batch_invalid" && (string)reply["code"] == "DECOR_INVALID"
            && (string)reply["rejected"][0]["op"] == "B1" && (string)reply["rejected"][0]["reason"] == "in_water" && (string)reply["rejected"][0]["detail"] == "deep",
            "decor batch: the refusal names op, reason and detail");
    }

    private static JObject Read(BridgeResponse response, out int status)
    {
        status = response.Status;
        return JObject.Parse(Encoding.UTF8.GetString(response.Body));
    }

    private static void Outcomes(Action<bool, string> check)
    {
        List<DecorItem> items = DecorBatchRequest.Parse(Body(new[] { Prop("A"), Prop("B"), Prop("C") }, Surface("S", Square(0, 0, 5))), out _);
        DecorOutcome Matched(params int[] ops)
        {
            var made = new DecorOutcome(items, removes: false);
            foreach (int op in ops) made.Match(op);
            return made;
        }
        List<object> Rows(DecorOutcome outcome) => outcome.Ops(op => new Dictionary<string, object> { ["y"] = 10f + op });
        JObject Reply(DecorOutcome outcome) => Read(outcome.Blocked(Rows(outcome)), out _);
        string Failed(DecorOutcome outcome) => string.Join(" ", Reply(outcome)["ops"].Where(row => !(bool)row["ok"]).Select(row => $"{row["op"]}:{string.Join("+", row["errors"].Select(e => (string)e["type"]))}"));
        string Loose(DecorOutcome outcome) => string.Join(" ", Reply(outcome)["unattributed"].Select(e => (string)e["type"]));
        var none = new int[0];

        DecorOutcome fine = Matched(0, 1, 2, 3);
        fine.Close(true, false, none);
        check(fine.Faults == 0 && Rows(fine).Count == 4 && Failed(fine) == "", "decor outcome: one preview object per op and no error passes");

        DecorOutcome mixed = Matched(0, 1, 2, 3);
        mixed.Issue(1, -1, "OverlapExisting", new { index = 900 }, new { index = 7, prefab = "Road" });
        mixed.Issue(0, 2, "OverlapExisting", new { index = 901 }, new { index = 902 });
        mixed.Issue(-1, 3, "OverlapExisting", new { index = 8, prefab = "Lot" }, new { index = 903 });
        mixed.Close(false, false, new[] { 0, 1, 2, 3 });
        JObject reply = Read(mixed.Blocked(Rows(mixed)), out int status);
        check(Failed(mixed) == "A:OverlapExisting B:OverlapExisting S:OverlapExisting" && Loose(mixed) == "" && mixed.Faults == 3, "decor outcome: each error lands on its own op; the other half of a clash stays clean");
        check((string)reply["ops"][0]["errors"][0]["withOp"] == "C" && reply["ops"][1]["errors"][0]["withOp"].Type == JTokenType.Null
            && (string)reply["ops"][1]["errors"][0]["with"]["prefab"] == "Road" && (string)reply["ops"][3]["errors"][0]["with"]["prefab"] == "Lot"
            && (float)reply["ops"][2]["y"] == 12f && (string)reply["ops"][3]["kind"] == "surface", "decor outcome: every op is listed with what it clashed with");
        check(status == 409 && (string)reply["code"] == "DECOR_BLOCKED" && BuildBatchRequest.Judge(false, status, reply.ToString()) == BuildBatchRequest.Refused,
            "decor outcome: a blocked batch is recognised as having changed nothing");

        DecorOutcome lost = Matched(0, 1, 1, 3);
        lost.Close(true, false, none);
        check(Failed(lost) == "B:GeneratedMoreThanOnce C:NotGenerated", "decor outcome: an op without exactly one preview object blocks the batch");
        DecorOutcome nothing = Matched();
        nothing.Close(true, false, none);
        check(Failed(nothing) == "" && Loose(nothing) == "NothingGenerated", "decor outcome: a tool that generated nothing does not blame every op");

        DecorOutcome demolishes = Matched(0, 1, 2, 3);
        demolishes.Collateral(new { index = 5, building = true }, 2);
        demolishes.Close(true, false, none);
        check(demolishes.Faults == 1 && (string)Reply(demolishes)["unattributed"][0]["op"] == "C" && Loose(demolishes) == "WouldDemolish", "decor outcome: anything the game would demolish blocks the batch even without an error");
        DecorOutcome stray = Matched(0, 1, 2, 3);
        stray.Issue(-1, -1, "InvalidShape", new { index = 1 }, null);
        stray.Close(false, false, none);
        check(stray.Faults == 1 && Loose(stray) == "InvalidShape", "decor outcome: an error on something else is kept apart");
        DecorOutcome marked = Matched(0, 1, 2, 3);
        marked.Close(false, false, new[] { -1, 2, 2 });
        check(Failed(marked) == "C:Unknown", "decor outcome: an error mark without a readable error still names its op");
        DecorOutcome silent = Matched(0, 1, 2, 3);
        silent.Close(false, false, none);
        check(silent.Faults == 1 && Loose(silent) == "OriginalDeleted", "decor outcome: a refusal without any mark blocks the batch");
        DecorOutcome ignoring = Matched(0, 1, 2, 3);
        ignoring.Close(true, true, none);
        check(ignoring.Faults == 1 && Loose(ignoring) == "IgnoreErrorsEnabled", "decor outcome: the game's ignore-errors option blocks the batch");

        DecorOutcome hides = Matched(0, 1, 2, 3);
        hides.Hides(new { index = 6, prefab = "Tree" }, new[] { 1 });
        hides.Close(true, false, none);
        check(hides.Faults == 1 && Failed(hides) == "B:WouldHide" && (string)Reply(hides)["ops"][1]["errors"][0]["with"]["prefab"] == "Tree",
            "decor outcome: an existing object the game would hide blocks the one op that can reach it");
        DecorOutcome unsure = Matched(0, 1, 2, 3);
        unsure.Hides(new { index = 6 }, new[] { 1, 2 });
        unsure.Hides(new { index = 7 }, none);
        unsure.Close(true, false, none);
        check(unsure.Faults == 2 && Failed(unsure) == "" && Loose(unsure) == "WouldHide WouldHide" && string.Join(",", Reply(unsure)["unattributed"][0]["candidates"]) == "B,C",
            "decor outcome: a hidden object several ops can reach is listed without blaming one");

        DecorOutcome poor = Matched(0, 1, 2, 3);
        foreach (int op in new[] { 0, 1, 2 }) poor.Issue(op, -1, "NotEnoughMoney", new { index = 900 + op }, null);
        poor.Issue(1, -1, "OverlapExisting", new { index = 901 }, new { index = 7 });
        poor.Close(false, false, new[] { 0, 1, 2 });
        check(poor.Faults == 2 && Failed(poor) == "B:OverlapExisting" && Loose(poor) == "NotEnoughMoney", "decor outcome: too little money is one problem of the batch, not of every op");

        JObject stopped = Read(DecorOutcome.NotApplied("the caller stopped waiting"), out int stoppedStatus);
        check((string)stopped["error"] == "the caller stopped waiting; nothing was changed" && BuildBatchRequest.Judge(false, stoppedStatus, stopped.ToString()) == BuildBatchRequest.Refused
            && BuildBatchRequest.Judge(false, 409, "{\"error\":\"the caller stopped waiting; nothing was changed\"}") == BuildBatchRequest.Unknown
            && BuildBatchRequest.Judge(false, 500, stopped.ToString()) == BuildBatchRequest.Unknown,
            "build batch: a decor batch stopped before the apply is a refusal; the same words without its code are not");

        check(BuildBatchRequest.Judge(false, 200, "{\"placed\":true,\"complete\":false}") == BuildBatchRequest.Unknown
            && BuildBatchRequest.Judge(false, 200, "{\"placed\":true,\"complete\":true}") == BuildBatchRequest.Ok, "build batch: an applied decor batch with unconfirmed ops is not called built");
        string job = "{\"job\":\"j\",\"expectFrame\":1,\"items\":[{\"id\":\"a\",\"route\":\"" + DecorBatchRequest.Path + "\",\"body\":{}},{\"id\":\"b\",\"route\":\"" + DecorBatchRequest.RemovePath + "\",\"body\":{}}]}";
        BuildBatchRequest.Parse(job, false, _ => true, out string problem);
        check(problem == null, "build batch: both decor routes take a body");
    }

    private static void Demolition(Action<bool, string> check)
    {
        static string Sort(int[] deleted, int[] forced, int[] rebuilt, params int[] targets)
        {
            PreviewVerdict.Demolition<int> sorted = PreviewVerdict.SortDemolition(deleted, forced, rebuilt, new HashSet<int>(targets));
            return string.Join("|", new[] { sorted.Target, sorted.Collateral, sorted.Rebuilt }.Select(list => string.Join(",", list)));
        }
        check(Sort(new[] { 1, 2, 3 }, new int[0], new int[0], 1, 3) == "1,3|2|", "demolition: several named targets, the rest is collateral");
        check(Sort(new[] { 1, 2 }, new int[0], new[] { 1, 4 }, 1) == "1|2|4", "demolition: one target stays a target although its road is rebuilt");
        check(Sort(new[] { 4 }, new[] { 4, 5 }, new[] { 4, 6 }) == "|4,5|6", "demolition: without a target, what the game forces out is collateral");
        foreach (string operation in new[] { DecorBatchRequest.PreviewOperation, DecorBatchRequest.RemoveOperation })
        {
            check(PreviewVerdict.GameValidated(operation) && PreviewVerdict.Scope(operation) == operation + "_against_current_city", "preview scope: " + operation);
        }
    }
}
