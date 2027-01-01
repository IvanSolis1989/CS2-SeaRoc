using System;
using System.Collections.Generic;
using System.Linq;
using CS2MCP;

internal static class ZoneBatchCases
{
    internal static void Run(Action<bool, string> check)
    {
        static string Zone(string op, string more = "\"zone\":\"EU Residential Low\",\"x0\":0,\"z0\":0,\"x1\":24.5,\"z1\":64")
            => "{\"op\":\"" + op + "\"," + more + "}";
        static string Body(params string[] zones) => "{\"zones\":[" + string.Join(",", zones) + "]}";

        List<ZoneBatchItem> items = ZoneBatchRequest.Parse(Body(
            Zone("2026-12-28T00:00:00", "\"zone\":\"EU Residential Low\",\"x0\":-5240.0,\"z0\":1472,\"x1\":-5264.0,\"z1\":1408"), Zone("b")), out string problem);
        check(problem == null && items.Count == 2 && items[0].Op == "2026-12-28T00:00:00" && items[0].Zone == "EU Residential Low"
            && (items[0].X0, items[0].Z0, items[0].X1, items[0].Z1) == (-5264f, 1408f, -5240f, 1472f) && items[1].X1 == 24.5f,
            "zone batch: rectangles keep their op and get ordered corners");
        ZoneBatchRequest.Parse(Body(Enumerable.Range(0, ZoneBatchRequest.MaxZones).Select(i => Zone("z" + i)).ToArray()), out problem);
        check(problem == null, "zone batch: the largest batch is accepted");

        var refused = new Dictionary<string, string>
        {
            ["no body"] = null,
            ["an array instead of an object"] = "[" + Zone("a") + "]",
            ["an empty batch"] = Body(),
            ["a batch over the limit"] = Body(Enumerable.Range(0, ZoneBatchRequest.MaxZones + 1).Select(i => Zone("z" + i)).ToArray()),
            ["a repeated op"] = Body(Zone("a"), Zone("a")),
            ["a missing op"] = Body("{\"zone\":\"X\",\"x0\":0,\"z0\":0,\"x1\":8,\"z1\":8}"),
            ["dezoning"] = Body(Zone("a", "\"zone\":\"none\",\"x0\":0,\"z0\":0,\"x1\":8,\"z1\":8")),
            ["a missing corner"] = Body(Zone("a", "\"zone\":\"X\",\"x0\":0,\"z0\":0,\"x1\":8")),
            ["a corner given as text"] = Body(Zone("a", "\"zone\":\"X\",\"x0\":0,\"z0\":0,\"x1\":8,\"z1\":\"8\"")),
            ["a corner that is not finite"] = Body(Zone("a", "\"zone\":\"X\",\"x0\":0,\"z0\":0,\"x1\":8,\"z1\":1e99")),
            ["dryRun in the body, which would otherwise zone for real"] = "{\"dryRun\":true,\"zones\":[" + Zone("a") + "]}",
        };
        foreach (KeyValuePair<string, string> item in refused)
        {
            ZoneBatchRequest.Parse(item.Value, out problem);
            check(!string.IsNullOrEmpty(problem), "zone batch: refuses " + item.Key);
        }

        static string Conflicts(params (string op, int zone)[] covering)
        {
            var conflicts = new HashSet<(string op, int zone)>();
            ZoneBatchRequest.AddConflicts(covering.ToList(), rect => rect.zone, conflicts);
            return string.Concat(covering.Where(conflicts.Contains).Select(rect => rect.op));
        }
        check(Conflicts(("a", 1), ("b", 1), ("c", 2)) == "abc", "zone batch: every rectangle on a disputed cell is named, also those that agree with the first");
        check(Conflicts(("a", 1), ("b", 1)) == "", "zone batch: overlapping rectangles of one zone are no conflict");

        // The index only narrows the search: it must find what comparing every pair finds, in the original order.
        var random = new Random(20270101);
        float Coordinate() => (float)(random.NextDouble() * 24000 - 12000); // beyond the indexed +-8192 m as well
        var rects = Enumerable.Range(0, 400).Select(i =>
        {
            float x = Coordinate(), z = Coordinate(), size = i % 20 == 0 ? 9000 : 24 + i;
            return (x0: x, z0: z, x1: x + size, z1: z + 64);
        }).ToList();
        var index = new ZoneRectIndex(rects);
        var hits = new List<int>();
        bool same = true;
        int found = 0;
        for (int i = 0; i < 3000; i++)
        {
            float x0 = Coordinate(), z0 = Coordinate(), x1 = x0 + 120, z1 = z0 + 120;
            index.Find(x0, z0, x1, z1, hits);
            same &= hits.SequenceEqual(Enumerable.Range(0, rects.Count).Where(r => x1 >= rects[r].x0 && x0 <= rects[r].x1 && z1 >= rects[r].z0 && z0 <= rects[r].z1));
            found += hits.Count;
        }
        check(same && found > 0, "zone batch: the rectangle index agrees with comparing every pair");
    }
}
