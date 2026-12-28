using System;
using System.Collections.Generic;
using System.Linq;
using CS2MCP;

int checks = 0;
void Require(bool condition, string message)
{
    if (!condition) throw new InvalidOperationException(message);
    checks++;
}

string[] watched = { "10:1", "20:1" };
var rows = new Dictionary<string, object>
{
    ["10:1"] = new { entity = "10:1", status = "present", prefab = 4 },
    ["20:1"] = new { entity = "20:1", status = "present", prefab = 8 },
};
int reads = 0;
object Read(string key)
{
    reads++;
    return rows[key];
}

var feed = new NextChangeFeed<string, object>(watched, 2, 100, Read);
Require(reads == 2 && feed.Current.Count == 2 && feed.Head == 0 && feed.SampleFrame == 100, "baseline");
watched[0] = "999:1"; // Altering the caller's array cannot change the poll's ID set.
rows["10:1"] = new { entity = "10:1", status = "present", prefab = 4 };
feed.Observe(101, Read);
Require(reads == 4 && feed.Page(0, 1).Count == 0 && feed.SampleFrame == 101, "no false changes with fresh equivalent rows");

int before = reads;
try
{
    feed.Observe(102, key => key == "20:1" ? throw new InvalidOperationException("second entity read failed") : Read(key));
    throw new Exception("an incomplete read appeared successful");
}
catch (InvalidOperationException error) when (error.Message == "second entity read failed")
{
    Require(reads == before + 1 && feed.Head == 0 && feed.SampleFrame == 101, "failed read does not advance or append");
}

rows["10:1"] = new { entity = "10:1", status = "missing" };
rows["20:1"] = new { entity = "20:1", status = "temporary" };
feed.Observe(103, Read);
var first = feed.Page(0, 1).Single();
Require(first.sequence == 1 && first.frame == 103 && first.rows.SequenceEqual(rows.Values), "changed rows retained atomically");
Require(feed.Status(2) == NextChangeFeed<string, object>.Cursor.Future, "a future cursor is invalid");
Require(feed.Status(0) == NextChangeFeed<string, object>.Cursor.Available, "valid cursor");

rows["20:1"] = new { entity = "20:1", status = "deleted" };
feed.Observe(103, Read); // UI tool work can change observations without advancing the simulation frame.
Require(feed.Head == 2 && feed.Page(0, 1).Single().sequence == 1 && feed.Page(1, 1).Single().sequence == 2, "sequence is not derived from frame");
Require(feed.Page(1, 1).Single().rows.Count == 1, "only the changed row appears in the second batch");
Require(feed.Page(0, 2).Select(batch => batch.sequence).SequenceEqual(new long[] { 1, 2 }), "cursor retry returns retained batches in order");
rows["20:1"] = new { entity = "20:1", status = "missing" };
feed.Observe(104, Read);
Require(feed.EarliestCursor == 1 && feed.Head == 3 && feed.Status(0) == NextChangeFeed<string, object>.Cursor.Overflow, "bounded history reports gap");
Require(feed.Page(1, 2).Select(batch => batch.sequence).SequenceEqual(new long[] { 2, 3 }), "earliest cursor recovers all retained samples");
Require(feed.Page(3, 2).Count == 0 && feed.SampleFrame == 104, "at head returns an empty page");

var largerKeys = Enumerable.Range(1, 64).ToArray();
var large = new NextChangeFeed<int, int>(largerKeys, 32, 0, key => key);
for (uint frame = 1; frame <= 64; frame++) large.Observe(frame, key => key + (int)frame);
var last = large.Page(60, 4);
Require(large.Head == 64 && large.EarliestCursor == 32 && last.Count == 4 && last.All(batch => batch.rows.Count == 64), "bounded 64-ID, 32-batch, four-page input");
// A timed-out observation can read values without consuming a sequence or replacing the retained state.
int pending = 0;
var cancelled = new NextChangeFeed<int, int>(new[] { 1 }, 2, 100, key => pending);
pending = 1;
Require(!cancelled.Observe(102, key => pending, () => true)
    && cancelled.SampleFrame == 100 && cancelled.Head == 0 && cancelled.Current[0] == 0,
    "abandoned sample leaves the feed unchanged");
Require(cancelled.Observe(103, key => pending, () => false) && cancelled.Page(0, 1).Single().rows[0] == 1,
    "next live poll captures exactly the retained gap");

// Reproduce eight queued baselines whose caller is no longer waiting.
var timedOutClients = Enumerable.Repeat(true, 8);
Require(timedOutClients.Count(abandoned => NextReadBudget.LeaseIsLive(1000, 121000, abandoned)) == 0,
    "eight abandoned clients consume zero eligible lease slots");
Require(NextReadBudget.LeaseIsLive(1000, 121000, false)
    && !NextReadBudget.LeaseIsLive(121000, 121000, false),
    "a live lease is admitted and genuinely expired leases are discarded");

var oversizedChunks = new NextReadBudget(1000);
Require(!oversizedChunks.AllowsChunkList(1025, 1000)
    && oversizedChunks.IncompleteReason == "NATIVE_CHUNK_LIMIT" && oversizedChunks.Examined == 0,
    "a chunk list outside the allocation budget is refused without scanning");
var smallBudget = new NextReadBudget(1000);
Require(smallBudget.AllowsChunkList(1024, 1000), "bounded chunk metadata can be read");
for (int index = 0; index < 256; index++)
    if (!smallBudget.TryExamine(1001)) throw new InvalidOperationException("scan budget cut before 256");
Require(smallBudget.Examined == 256 && smallBudget.IncompleteReason == null,
    "a catalogue with exactly 256 candidates can be complete");
Require(!smallBudget.TryExamine(1001) && smallBudget.IncompleteReason == "ENTITY_SCAN_LIMIT" && smallBudget.Examined == 256,
    "the 257th candidate marks a partial catalogue instead of being read");
var slowBudget = new NextReadBudget(1000);
Require(slowBudget.TryExamine(1003) && !slowBudget.TryExamine(1004)
    && slowBudget.IncompleteReason == "ELAPSED_TIME_BUDGET" && slowBudget.Examined == 1,
    "time budget exposes a partial lower bound");

Console.WriteLine($"Next watched feed and catalogue: {checks} offline checks passed");
