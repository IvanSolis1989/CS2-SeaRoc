using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using CS2MCP;
using Newtonsoft.Json.Linq;

internal static class BuildBatchCases
{
    private static readonly HashSet<string> Previewable = new HashSet<string>
    {
        "/build/place", "/build/junction", "/build/network", "/build/zone/batch", "/build/demolish", "/transit/stops/place",
    };

    /// <summary>替身：Handle 决定回什么，返回 null 表示先不回。每次 Pump 算一帧、100 毫秒。</summary>
    private sealed class Host : IBuildBatchHost
    {
        public bool CityReady { get; set; } = true;
        public long CityGeneration { get; set; } = 7;
        public int LoadGeneration => 3;
        public uint Frame { get; set; } = 500;
        public bool Paused { get; set; } = true;
        public string Busy { get; set; }
        public int RenderFrame { get; private set; }
        public double Milliseconds { get; set; }
        public readonly List<BridgeRequest> Sent = new List<BridgeRequest>();
        public Func<BridgeRequest, BridgeResponse> Handle = _ => BridgeResponse.Json(new { placed = true });

        public void Send(BridgeRequest request)
        {
            Sent.Add(request);
            BridgeResponse reply = Handle(request);
            if (reply != null) request.Complete(reply);
        }

        public void Run(BuildBatchJobs jobs, int frames = 20)
        {
            for (int i = 0; i < frames; i++)
            {
                RenderFrame++;
                Milliseconds += 100;
                jobs.Pump(this);
            }
        }
    }

    internal static void Run(Action<bool, string> check)
    {
        static string Item(string id, string route = "/build/place", string more = "\"params\":{\"prefab\":\"Park\",\"x\":\"1.0\"}")
            => "{\"id\":\"" + id + "\",\"route\":\"" + route + "\"" + (more == null ? "" : "," + more) + "}";
        static string Body(string job, params string[] items)
            => "{\"job\":\"" + job + "\",\"expectFrame\":500,\"items\":[" + string.Join(",", items) + "]}";
        static JObject Read(BridgeResponse response) => JObject.Parse(Encoding.UTF8.GetString(response.Body));
        static BridgeRequest Ask(string job, string from = null, string limit = null)
        {
            var request = new BridgeRequest();
            request.Query["job"] = job;
            if (from != null) request.Query["from"] = from;
            if (limit != null) request.Query["limit"] = limit;
            return request;
        }
        static string States(JObject status) => string.Join(",", status["items"].Select(row => (string)row["state"]));
        static BridgeResponse Submit(BuildBatchJobs jobs, string body, bool preview, Host host)
            => jobs.Submit(new BridgeRequest { Body = body, TerrainCityGeneration = 7 }, preview, host);
        BuildBatchJobs New() => new BuildBatchJobs(Previewable.Contains);

        string terrain = "\"body\":{\"points\":[[0,0,512.0]],\"size\":40}";
        var refused = new Dictionary<string, string>
        {
            ["no body"] = null,
            ["an empty batch"] = Body("j"),
            ["a batch over the limit"] = Body("j", Enumerable.Range(0, BuildBatchRequest.MaxItems + 1).Select(i => Item("i" + i)).ToArray()),
            ["a repeated id"] = Body("j", Item("a"), Item("a")),
            ["a missing job"] = "{\"expectFrame\":1,\"items\":[" + Item("a") + "]}",
            ["a missing expectFrame"] = "{\"job\":\"j\",\"items\":[" + Item("a") + "]}",
            ["an unknown item field"] = Body("j", Item("a", more: "\"dryRun\":true")),
            ["a traffic write"] = Body("j", Item("a", "/build/traffic/lanes")),
            ["the grid builder"] = Body("j", Item("a", "/build/grid")),
            ["a nested batch"] = Body("j", Item("a", "/build/batch")),
            ["running the simulation"] = Body("j", Item("a", "/sim/control")),
            ["a preview route"] = Body("j", Item("a", "/build/preview/place")),
            ["a parameter that is not text"] = Body("j", Item("a", more: "\"params\":{\"x\":1.0}")),
            ["dryRun, which would count as built"] = Body("j", Item("a", more: "\"params\":{\"DRYRUN\":\"true\"}")),
            ["a terrain item without a body"] = Body("j", Item("a", "/build/terraform", null)),
            ["a body on a route that reads none"] = Body("j", Item("a", more: "\"body\":{}")),
            ["a terrain item that sets dry_run"] = Body("j", Item("a", "/build/terraform", "\"body\":{\"points\":[],\"dry_run\":true}")),
            ["approved demolition without its list"] = Body("j", Item("a", more: "\"params\":{\"allowDemolish\":\"true\"}")),
            ["a demolish entry without a version"] = Body("j", Item("a", more: "\"demolish\":[{\"index\":1}]")),
        };
        foreach (KeyValuePair<string, string> item in refused)
        {
            BuildBatchJobs jobs = New();
            BridgeResponse reply = Submit(jobs, item.Value, false, new Host());
            JObject said = Read(reply);
            check(reply.Status == 400 && (string)said["code"] == "BATCH_BAD_REQUEST" && (bool)said["accepted"] == false && !jobs.Active,
                "build batch: refuses " + item.Key);
        }

        {
            BuildBatchJobs jobs = New();
            var host = new Host { Busy = null };
            string body = Body("j", Item("a", more: "\"params\":{\"prefab\":\"Park\",\"allowDemolish\":\"true\"},\"demolish\":[{\"index\":5,\"version\":2}]"),
                Item("b", "/build/terraform", terrain), Item("c", "/city/fees/set", "\"params\":{\"fee\":\"1\"}"));
            JObject accepted = Read(Submit(jobs, body, false, host));
            check((bool)accepted["accepted"] && (int)accepted["count"] == 3 && (string)accepted["bootId"] == jobs.BootId && (int)accepted["loadGeneration"] == 3,
                "build batch: a batch is accepted before any item runs");
            host.Busy = "a tool is still working";
            host.Run(jobs, 5);
            check(host.Sent.Count == 0, "build batch: nothing is sent while a tool is busy");
            host.Busy = null;
            host.Run(jobs, 2);
            check(host.Sent.Count == 2, "build batch: at most one item is sent per frame");
            host.Run(jobs);
            JObject status = Read(jobs.Status(Ask("j")));
            check((string)status["state"] == "done" && States(status) == "ok,ok,ok" && (int)status["finished"] == 3 && status["stop"].Type == JTokenType.Null
                && (bool)status["items"][0]["body"]["placed"], "build batch: items run in order and keep the handler's own reply");
            check(host.Sent[0].BatchItem && host.Sent[0].ApprovedDemolition.SetEquals(new[] { (5, 2) }) && host.Sent[0].Query["prefab"] == "Park"
                && host.Sent[0].TerrainCityGeneration == 7 && host.Sent[2].ApprovedDemolition == null, "build batch: an item carries its parameters and demolish list");
            check((bool)JObject.Parse(host.Sent[1].Body)["dry_run"] == false, "build batch: a terrain item is written for real");
            check((bool)Read(Submit(jobs, body, false, host))["accepted"] && !jobs.Active && host.Sent.Count == 3, "build batch: sending the same batch again does not redo it");
            check((string)Read(Submit(jobs, Body("j", Item("a")), false, host))["code"] == "BATCH_JOB_REUSED", "build batch: a job id cannot be reused for other content");
            check((string)Read(Submit(jobs, body, true, host))["code"] == "BATCH_JOB_REUSED", "build batch: a preview and a build cannot share a job id");
            JObject page = Read(jobs.Status(Ask("j", "1", "1")));
            check(page["items"].Count() == 1 && (string)page["items"][0]["id"] == "b" && (int)page["count"] == 3, "build batch: status can be read in pages");
            BridgeResponse missing = jobs.Status(Ask("other"));
            check(missing.Status == 404 && (string)Read(missing)["code"] == "BATCH_JOB_UNKNOWN" && (string)Read(missing)["bootId"] == jobs.BootId,
                "build batch: an unknown job says which bridge run answered");
        }

        {
            BuildBatchJobs jobs = New();
            var host = new Host();
            jobs.Cancel(Ask("late"));
            check((string)Read(Submit(jobs, Body("late", Item("a")), false, host))["code"] == "BATCH_CANCELLED", "build batch: a batch cancelled first is refused when it arrives");
            host.Handle = _ => null;
            Submit(jobs, Body("j", Item("a"), Item("b")), false, host);
            host.Run(jobs, 3);
            check((string)Read(Submit(jobs, Body("k", Item("a")), false, host))["code"] == "BATCH_ACTIVE", "build batch: a second batch waits its turn");
            jobs.Cancel(Ask("j"));
            host.Run(jobs, 3);
            check(jobs.Active, "build batch: cancelling waits for the item in progress");
            host.Sent[0].Complete(BridgeResponse.Json(new { placed = true }));
            host.Run(jobs, 2);
            JObject status = Read(jobs.Status(Ask("j")));
            check((string)status["state"] == "cancelled" && States(status) == "ok,not_started" && host.Sent.Count == 1, "build batch: cancelling keeps the finished item and starts no other");
        }

        {
            BuildBatchJobs jobs = New();
            var host = new Host();
            string body = Body("old", Item("a"), Item("b"));
            Submit(jobs, body, false, host);
            host.Run(jobs);
            jobs.Cancel(Ask("never"));
            for (int i = 0; i < 300; i++)
            {
                jobs.Cancel(Ask("c" + i));
                Submit(jobs, Body("n" + i, Item("a")), false, host);
                host.Run(jobs, 2);
            }
            int sent = host.Sent.Count;
            BridgeResponse reply = jobs.Status(Ask("old"));
            JObject said = Read(reply);
            check(sent == 302 && reply.Status == 410 && (string)said["code"] == "BATCH_REPORT_DROPPED" && (string)said["state"] == "done" && (int)said["count"] == 2
                && (string)said["bootId"] == jobs.BootId, "build batch: a finished batch is never reported as not received, even after its results are dropped");
            said = Read(jobs.Cancel(Ask("old")));
            check((bool)said["known"] && !(bool)said["cancelled"] && (string)said["state"] == "done" && !(bool)said["reportKept"], "build batch: cancelling a batch with dropped results does not claim it never ran");
            said = Read(Submit(jobs, body, false, host));
            host.Run(jobs);
            check((string)said["state"] == "done" && !(bool)said["reportKept"] && host.Sent.Count == sent, "build batch: an old batch sent again is not redone");
            check((string)Read(Submit(jobs, Body("old", Item("a")), false, host))["code"] == "BATCH_JOB_REUSED", "build batch: an old job id cannot be reused for other content");
            check((string)Read(Submit(jobs, Body("never", Item("a")), false, host))["code"] == "BATCH_CANCELLED", "build batch: a cancelled id stays cancelled");
            check(jobs.Status(Ask("n299")).Status == 200 && jobs.Status(new BridgeRequest()).Status == 404, "build batch: recent results are kept and a missing id is unknown");
        }

        foreach ((string code, Action<Host> change) in new (string, Action<Host>)[]
        {
            ("BATCH_NOT_PAUSED", h => h.Paused = false), ("BATCH_FRAME_CHANGED", h => h.Frame++),
            ("BATCH_TOOLS_BUSY", h => h.Busy = "x"), ("BATCH_CITY_NOT_READY", h => h.CityReady = false),
            ("BATCH_CITY_NOT_READY", h => h.CityGeneration++),
        })
        {
            BuildBatchJobs jobs = New();
            var host = new Host();
            change(host);
            BridgeResponse reply = Submit(jobs, Body("j", Item("a")), false, host);
            check(reply.Status == 409 && (string)Read(reply)["code"] == code && (bool)Read(reply)["accepted"] == false
                && jobs.Status(Ask("j")).Status == 404, "build batch: " + code + " registers nothing");
        }

        const string sentence = "operation blocked by game validation (overlap...); nothing was changed";
        foreach ((bool preview, int status, string body, string expected) in new[]
        {
            (false, 200, "{}", "ok"),
            (false, 400, "{\"error\":\"bad prefab\"}", "refused"),
            (false, 404, "{}", "refused"),
            (false, 408, "{}", "unknown"),
            (false, 409, "{\"error\":\"" + sentence + "\"}", "refused"),
            (false, 409, "{\"error\":\"operation blocked by game validation (overlap...); try elsewhere\"}", "unknown"),
            (false, 409, "{\"error\":\"build operation interrupted by another tool\",\"applied\":false}", "unknown"),
            (false, 409, "{\"error\":\"would_demolish\"}", "refused"),
            (false, 409, "{\"error\":\"demolish_changed\"}", "refused"),
            (false, 409, "{\"error\":\"two rectangles\",\"code\":\"ZONE_BATCH_OVERLAP\"}", "refused"),
            (false, 409, "{\"error\":\"missing\",\"code\":\"ZONE_BLOCK_ASSET_MISSING\"}", "refused"),
            (false, 500, "{}", "unknown"),
            (false, 503, "not json", "unknown"),
            (true, 200, "{\"verdict\":\"pass\"}", "ok"),
            (true, 200, "{\"verdict\":\"needs_approval\"}", "ok"),
            (true, 200, "{\"verdict\":\"blocked\"}", "refused"),
            (true, 200, "{\"verdict\":\"inconclusive\"}", "refused"),
            (true, 200, "{\"status\":\"dry_run\"}", "ok"),
            (true, 200, "{}", "refused"),
            (true, 500, "{\"verdict\":\"failed\"}", "unknown"),
        })
        {
            check(BuildBatchRequest.Judge(preview, status, body) == expected, $"build batch: {(preview ? "preview" : "build")} {status} {body} is {expected}");
        }

        {
            BuildBatchJobs jobs = New();
            var host = new Host();
            host.Handle = request => host.Sent.Count == 2 ? BridgeResponse.Error(409, sentence) : BridgeResponse.Json(new { ok = true });
            Submit(jobs, Body("j", Item("a"), Item("b"), Item("c")), false, host);
            host.Run(jobs);
            JObject status = Read(jobs.Status(Ask("j")));
            check((string)status["state"] == "stopped" && States(status) == "ok,refused,not_started" && (string)status["stop"]["id"] == "b"
                && (string)status["stop"]["code"] == "ITEM_REFUSED" && host.Sent.Count == 2, "build batch: the first item that fails stops the rest");
        }

        foreach ((string code, Action<Host> change) in new (string, Action<Host>)[]
        {
            ("FRAME_CHANGED", h => h.Frame++), ("NOT_PAUSED", h => h.Paused = false),
        })
        {
            BuildBatchJobs jobs = New();
            var host = new Host();
            Submit(jobs, Body("j", Item("a"), Item("b")), false, host);
            host.Run(jobs, 1);
            change(host);
            host.Run(jobs);
            JObject status = Read(jobs.Status(Ask("j")));
            check((string)status["state"] == "stopped" && States(status) == "ok,not_started" && (string)status["stop"]["code"] == code
                && (string)status["stop"]["id"] == "b", "build batch: " + code + " stops before the next item");
        }

        foreach (bool reloaded in new[] { false, true })
        {
            BuildBatchJobs jobs = New();
            var host = new Host { Handle = _ => null };
            Submit(jobs, Body("j", Item("a"), Item("b")), false, host);
            host.Run(jobs, 2);
            if (reloaded) host.CityGeneration++;
            else host.Milliseconds += BuildBatchJobs.TimeoutMs;
            host.Run(jobs, 2);
            string expected = reloaded ? "CITY_CHANGED" : "NO_ANSWER";
            JObject status = Read(jobs.Status(Ask("j")));
            check((string)status["state"] == "stopped" && States(status) == "unknown,not_started" && (string)status["items"][0]["code"] == expected
                && host.Sent[0].Abandoned && !jobs.Active, "build batch: " + expected + " leaves the item in progress unknown");
            host.Sent[0].Complete(BridgeResponse.Json(new { placed = true }));
            status = Read(jobs.Status(Ask("j")));
            check((string)status["items"][0]["state"] == "unknown" && (int)status["items"][0]["lateReply"]["status"] == 200,
                "build batch: " + expected + " still shows a late reply");
        }

        {
            BuildBatchJobs jobs = New();
            var host = new Host { Handle = _ => BridgeResponse.Json(new { verdict = "pass" }) };
            Submit(jobs, Body("j", Item("a", "/transit/stops/place"), Item("b", "/build/terraform", terrain), Item("c", "/city/fees/set", null)), true, host);
            host.Handle = request => request.Path == "/build/terraform" ? BridgeResponse.Json(new { status = "dry_run" }) : BridgeResponse.Json(new { verdict = "pass" });
            host.Run(jobs);
            JObject status = Read(jobs.Status(Ask("j")));
            check(host.Sent.Count == 2 && host.Sent[0].Path == "/build/preview/transit/stops/place" && (bool)JObject.Parse(host.Sent[1].Body)["dry_run"],
                "build batch: a preview batch only reaches preview routes and terrain dry runs");
            check(States(status) == "ok,ok,refused" && (int)status["items"][2]["status"] == 400, "build batch: a setting without a preview is answered 400 in a preview batch");
        }
    }
}

internal static class BridgeSettingsCases
{
    internal static void Run(Action<bool, string> check)
    {
        BridgeSettings none = BridgeSettings.Parse(null);
        check(!none.TerraformEnabled && none.MoveOutMinFree == null && none.Problem == null, "bridge settings: no file means terrain off and no move-out override");
        BridgeSettings set = BridgeSettings.Parse("{\"terraformEnabled\":true,\"householdMoveOutMinFree\":4000,\"other\":1}");
        check(set.TerraformEnabled && set.MoveOutMinFree == 4000 && set.Problem == null, "bridge settings: both values are read");
        foreach (string bad in new[] { "", "[]", "{\"terraformEnabled\":\"true\"}", "{\"terraformEnabled\":false,\"terraformEnabled\":true}",
            "{\"householdMoveOutMinFree\":0}", "{\"householdMoveOutMinFree\":1000001}", "{\"householdMoveOutMinFree\":99999999999999999999}" })
        {
            BridgeSettings settings = BridgeSettings.Parse(bad);
            check(!settings.TerraformEnabled && settings.MoveOutMinFree == null && settings.Problem != null, "bridge settings: stays at the defaults and reports " + bad);
        }

        string folder = System.IO.Path.Combine(System.IO.Path.GetTempPath(), "cs2mcp-settings-" + Guid.NewGuid().ToString("N"));
        string path = System.IO.Path.Combine(folder, "settings.json");
        try
        {
            var file = new BridgeSettingsFile(path);
            check(file.Current.MoveOutMinFree == null && !System.IO.Directory.Exists(folder), "bridge settings: reading creates nothing");
            file.SaveMoveOut(3000);
            check(new BridgeSettingsFile(path).Current.MoveOutMinFree == 3000 && file.Current.MoveOutMinFree == 3000, "bridge settings: a saved threshold is read back by a new run");
            System.IO.File.WriteAllText(path, "{\"terraformEnabled\": true, \"householdMoveOutMinFree\": 3000, \"note\": \"kept\"}");
            check(file.Current.TerraformEnabled, "bridge settings: a hand edit is picked up without a restart");
            file.SaveMoveOut(5000);
            check(file.Current.TerraformEnabled && file.Current.MoveOutMinFree == 5000 && System.IO.File.ReadAllText(path).Contains("kept"), "bridge settings: saving keeps the other fields");
            System.IO.File.WriteAllText(path, "{ broken");
            bool refused = false;
            try { file.SaveMoveOut(6000); }
            catch (Newtonsoft.Json.JsonException) { refused = true; }
            check(refused && System.IO.File.ReadAllText(path) == "{ broken", "bridge settings: an unreadable file is not overwritten");
            // 设过门槛后把文件改坏：门槛不能跟着丢，地形写入按关闭。
            foreach (string bad in new[] { "{ broken", "", "{\"terraformEnabled\": true \"householdMoveOutMinFree\": 5000}", "{\"terraformEnabled\": \"yes\", \"householdMoveOutMinFree\": \"5000\"}" })
            {
                System.IO.File.WriteAllText(path, bad);
                BridgeSettings kept = file.Current;
                check(kept.MoveOutMinFree == 5000 && kept.MoveOutKept && !kept.TerraformEnabled && kept.Problem.Contains("stays at 5000"), "bridge settings: a threshold in use survives " + bad);
                BridgeSettings fresh = new BridgeSettingsFile(path).Current;
                check(fresh.MoveOutMinFree == null && fresh.Problem.Contains("no householdMoveOutMinFree is in effect"), "bridge settings: a new run says no threshold is in effect for " + bad);
            }
            System.IO.File.WriteAllText(path, "{\"householdMoveOutMinFree\": 7000}");
            check(file.Current.MoveOutMinFree == 7000 && !file.Current.MoveOutKept && file.Current.Problem == null, "bridge settings: a repaired file is used again");
            using (System.IO.File.Open(path, System.IO.FileMode.Open, System.IO.FileAccess.Read, System.IO.FileShare.None))
            {
                check(new BridgeSettingsFile(path).Current.Problem.Contains("no householdMoveOutMinFree is in effect"), "bridge settings: a locked file at start is reported");
            }
            System.IO.File.WriteAllText(path, "{}");
            check(file.Current.MoveOutMinFree == null && file.Current.Problem == null, "bridge settings: removing the field removes the threshold");
        }
        finally
        {
            if (System.IO.Directory.Exists(folder)) System.IO.Directory.Delete(folder, true);
        }
    }
}
