using System;
using System.Collections.Generic;
using CS2MCP;
using Newtonsoft.Json.Linq;

int passed = 0;
void Check(bool result, string name)
{
    if (!result) throw new Exception(name);
    passed++;
}

bool Parse(string body, bool preview = true)
    => NextTrafficRequest.ParseChange(body, preview, out _, out _, out _, out _);

const string valid = """{"node":"42:7","scene":"bridge.2","changes":{"kind":"turn","turn":"left"}}""";
Check(NextTrafficRequest.ParseChange(valid, true, out string node, out string scene, out var changes, out _)
    && node == "42:7" && scene == "bridge.2" && (string)changes["turn"] == "left", "valid diagnostic coordinates");
Check(!Parse(valid.Replace("42:7", "0:7")), "zero index");
Check(!Parse(valid.Replace("42:7", "42:0")), "zero version");
Check(!Parse(valid.Replace("42:7", "42:-2")), "negative version");
Check(!Parse(valid.Replace("42:7", "042:7")), "leading zero rejected");
Check(!Parse(valid.Replace("42:7", "42:7 ")), "trailing spaces rejected");
Check(!Parse(valid.Replace("42:7", "2147483648:7")), "overflow index");
Check(!Parse(valid.Replace("bridge.2", "")), "empty scene");
Check(!Parse(valid.Replace("\"bridge.2\"", "null")), "null scene");
Check(!Parse(valid.Replace("\"bridge.2\"", "12")), "numeric scene");
Check(!Parse(valid.Replace("""{"kind":"turn","turn":"left"}""", "[]")), "changes array refused");
Check(!Parse(valid.Replace("""{"kind":"turn","turn":"left"}""", "{}")), "empty changes refused");
Check(!Parse(valid.Replace("\"kind\":\"turn\"", "\"kind\":\"turn\",\"kind\":\"connection\"")), "duplicate nested key rejected");
Check(!Parse(valid.Insert(1, "\"node\":\"42:8\",")), "duplicate target rejected");
Check(!Parse(valid.Insert(1, "\"dryRun\":true,")), "body dry run rejected");
Check(!Parse(valid.Insert(1, "\"unrelated\":true,")), "unknown top-level key rejected");
Check(!Parse(valid + "{}"), "trailing body refused");
Check(!Parse(valid.Replace("bridge.2", new string('s', 8200))), "overlength body refused");

string withToken = valid.Insert(1, "\"previewToken\":\"token\",");
Check(!Parse(withToken), "diagnostic input cannot take apply token");
Check(Parse(withToken, false), "formal request recognizes token field but dispatch never issues or honors it");
Check(!Parse(valid.Insert(1, "\"previewToken\":false,"), false), "non-string token rejected");
Check(!Parse(valid.Insert(1, "\"previewToken\":\"\","), false), "empty token rejected");
Check(NextTrafficRequest.IsRead(NextTrafficRequest.ReadLanes) && NextTrafficRequest.IsRead(NextTrafficRequest.ReadSignals), "read routes exact");
Check(NextTrafficRequest.IsPreview(NextTrafficRequest.PreviewLanes) && NextTrafficRequest.IsPreview(NextTrafficRequest.PreviewSignals), "preview routes exact");
Check(NextTrafficRequest.IsApply(NextTrafficRequest.ApplyLanes) && NextTrafficRequest.IsApply(NextTrafficRequest.ApplySignals), "apply routes exact");
Check(!NextTrafficRequest.IsApply(NextTrafficRequest.PreviewLanes) && !NextTrafficRequest.IsPreview(NextTrafficRequest.ApplySignals), "no aliasing");
Check(!NextTrafficRequest.IsPreview("/build/preview/junction") && !NextTrafficRequest.IsApply("/build/junction"), "legacy junction routes unchanged");
Check(NextTrafficRequest.ResultHttpStatus("DIAGNOSTIC_ONLY") == 200
    && NextTrafficRequest.ResultHttpStatus("NATIVE_PREVIEW_UNSUPPORTED") == 409
    && NextTrafficRequest.ResultHttpStatus("MOD_UNAVAILABLE") == 503, "diagnostic and refusal responses distinct");
var store = new NextTrafficPreviewStore<object>();
var nativeProof = new object();
var change = JObject.Parse("""{"kind":"priority","lane":2}""");
string Ticket() => store.Issue("lanes", "42:7", "bridge.2", 123, change, nativeProof);
object ReadTicket(string value) => store.Take(value, "lanes", "42:7", "bridge.2", 123, change);

string ticket = Ticket();
Check(ReadTicket("invented") == null && ReadTicket(ticket) == nativeProof, "opaque wrong ticket cannot consume real preview");
Check(ReadTicket(ticket) == null, "token is single use");
ticket = Ticket();
Check(store.Take(ticket, "signals", "42:7", "bridge.2", 123, change) == null && ReadTicket(ticket) == null, "cannot change kind");
ticket = Ticket();
Check(store.Take(ticket, "lanes", "42:8", "bridge.2", 123, change) == null, "cannot change entity version");
ticket = Ticket();
Check(store.Take(ticket, "lanes", "42:7", "bridge.3", 123, change) == null, "cannot change scene");
ticket = Ticket();
Check(store.Take(ticket, "lanes", "42:7", "bridge.2", 124, change) == null, "cannot change frame");
ticket = Ticket();
var reordered = JObject.Parse("""{"lane":2,"kind":"priority"}""");
Check(store.Take(ticket, "lanes", "42:7", "bridge.2", 123, reordered) == nativeProof, "object key order is immaterial");
ticket = Ticket();
change["lane"] = 3;
Check(ReadTicket(ticket) == null, "cannot change a request after preview");
change["lane"] = 2;
ticket = Ticket();
string newerTicket = Ticket();
Check(ReadTicket(ticket) == null && ReadTicket(newerTicket) == nativeProof, "new preview replaces old token");
var offset = JObject.Parse("""{"operation":"greenWaveMemberOffset","offsetSteps":12}""");
var bootstrap = JObject.Parse("""{"operation":"initializePermittedTurns"}""");
Check(NextTrafficRequest.SupportsConfigurationDifference("signals", bootstrap, isolated: true)
    && !NextTrafficRequest.SupportsConfigurationDifference("signals", bootstrap), "first TLE preset requires independent test profile");
Check(NextTrafficSameRootScope.IsApprovedTrafficChange("signals", bootstrap), "same root recognizes exact first-preset operation");
bootstrap["enabled"] = true;
Check(!NextTrafficRequest.IsTleBootstrap(bootstrap)
    && !NextTrafficSameRootScope.IsApprovedTrafficChange("signals", bootstrap), "first preset cannot carry arbitrary extra controls");

Check(NextTrafficRequest.SupportsConfigurationDifference("signals", offset), "existing group offset has a distinct authorization path");
Check(!NextTrafficRequest.SupportsConfigurationDifference("lanes", offset), "lane changes cannot use signal configuration approval");
offset["operation"] = "phaseTiming";
Check(!NextTrafficRequest.SupportsConfigurationDifference("signals", offset), "phase timing cannot use existing group offset approval");
offset["operation"] = "greenWaveCycleTiming";
Check(!NextTrafficRequest.SupportsConfigurationDifference("signals", offset), "no group cycle permit without the complete group projection");
Check(NextTrafficRequest.ResultHttpStatus("CONFIGURATION_DIFF_VERIFIED") == 200, "verified difference HTTP mapping");

offset["operation"] = "protectedTurn";
Check(!NextTrafficRequest.SupportsConfigurationDifference("signals", offset)
    && NextTrafficRequest.SupportsConfigurationDifference("signals", offset, isolated: true), "protected turn difference requires isolated profile");
offset["operation"] = "exclusivePedestrian";
Check(!NextTrafficRequest.SupportsConfigurationDifference("signals", offset)
    && NextTrafficRequest.SupportsConfigurationDifference("signals", offset, isolated: true), "exclusive pedestrian difference requires isolated profile");
Check(!NextTrafficRequest.SupportsConfigurationDifference("lanes", offset, isolated: true), "signal operations are no lane change");
foreach (string kind in new[] { "connection", "turn", "priority", "rows" })
{
    var lane = new JObject { ["kind"] = kind };
    Check(NextTrafficRequest.SupportsConfigurationDifference("lanes", lane, isolated: true)
        && !NextTrafficRequest.SupportsConfigurationDifference("lanes", lane), $"{kind} is a saved-settings difference on the test save only");
    Check(NextTrafficSameRootScope.IsApprovedTrafficChange("lanes", lane), $"same root recognizes {kind}");
}
Check(!NextTrafficSameRootScope.IsApprovedTrafficChange("lanes", new JObject { ["kind"] = "roundabout" }), "same root refuses unknown lane changes");

bool FollowUp(string body, bool undo) => NextTrafficRequest.ParseFollowUp(body, undo, out _, out _, out _);
const string undoBody = """{"node":"42:7","scene":"bridge.2","undoId":"abc"}""";
Check(NextTrafficRequest.ParseFollowUp(undoBody, true, out string undoNode, out string undoScene, out string undoToken)
    && undoNode == "42:7" && undoScene == "bridge.2" && undoToken == "abc", "undo body");
Check(FollowUp("""{"node":"42:7","scene":"bridge.2"}""", false), "refresh body");
Check(!FollowUp(undoBody, false) && !FollowUp("""{"node":"42:7","scene":"bridge.2"}""", true), "undo and refresh bodies are not interchangeable");
Check(!FollowUp(undoBody.Replace("\"abc\"", "null"), true) && !FollowUp(undoBody.Insert(1, "\"changes\":{},"), true)
    && !FollowUp(undoBody.Insert(1, "\"node\":\"42:8\","), true), "undo body takes exactly its three fields");
Check(NextTrafficRequest.IsUndo("/build/traffic/lanes/undo") && NextTrafficRequest.IsUndo("/build/traffic/signals/undo")
    && NextTrafficRequest.IsRefresh("/build/traffic/lanes/refresh") && !NextTrafficRequest.IsRefresh("/build/traffic/signals/refresh")
    && !NextTrafficRequest.IsApply("/build/traffic/lanes/undo"), "undo and refresh routes exact");

foreach ((string status, int http, bool? applied, bool changed) in new (string, int, bool?, bool)[]
{
    ("APPLIED_OBSERVED", 200, true, true), ("NO_CHANGE", 200, false, false), ("REFUSED", 409, false, false),
    ("PREVIEW_STALE_OR_MISSING", 409, false, false), ("APPLY_UNDONE", 409, false, true), ("APPLY_UNVERIFIED", 503, null, true),
    ("UNDONE", 200, false, true), ("UNDO_REFUSED", 409, null, false), ("UNDO_UNVERIFIED", 503, null, true),
    ("REFRESHED", 200, false, true), ("REFRESH_UNVERIFIED", 503, null, true),
})
    Check(NextTrafficRequest.ResultHttpStatus(status) == http && NextTrafficRequest.Applied(status) == applied
        && NextTrafficRequest.MayHaveChanged(status) == changed, $"{status} receipt");

var undoStore = new NextTrafficUndoStore<object>();
undoStore.Add("first", "lanes", "42:7", "bridge.2", nativeProof);
undoStore.Add("second", "lanes", "42:7", "bridge.2", new object());
Check(undoStore.TryFind("first", "lanes", "42:7", "bridge.2", out object undoStep) && undoStep == nativeProof, "earlier write keeps its own undo");
Check(!undoStore.TryFind("first", "signals", "42:7", "bridge.2", out _) && !undoStore.TryFind("first", "lanes", "42:8", "bridge.2", out _)
    && !undoStore.TryFind("first", "lanes", "42:7", "bridge.3", out _) && !undoStore.TryFind("other", "lanes", "42:7", "bridge.2", out _),
    "undo is bound to kind, junction and scene");
undoStore.Remove("second");
Check(!undoStore.TryFind("second", "lanes", "42:7", "bridge.2", out _), "undo is used once");
undoStore.Add("third", "lanes", "42:7", "bridge.3", new object());
Check(!undoStore.TryFind("first", "lanes", "42:7", "bridge.2", out _), "undo steps of an older scene are dropped");
NextTrafficDirectWriteCases.Run(Check);
NextTrafficTestProfileCases.Run(Check);

var saveIdentity = new Dictionary<string, string> { ["name"] = "pre_wo_slot_3" };
Check(NextTrafficRequest.ParseSaveBinding(saveIdentity, out var unbound) && unbound == null, "ordinary save keeps its original name-only request");
saveIdentity["expectTrafficScene"] = "bridge.2";
Check(!NextTrafficRequest.ParseSaveBinding(saveIdentity, out _), "partially scoped save refused");
string sessionGuid = Guid.NewGuid().ToString();
saveIdentity["expectSession"] = sessionGuid;
saveIdentity["expectLoadGeneration"] = "2";
Check(NextTrafficRequest.ParseSaveBinding(saveIdentity, out var boundSave), "isolated save requires the same three identity fields");
Check(boundSave.Matches(true, "bridge.2", sessionGuid, 2), "approved isolated current scene accepted before saving");
Check(!boundSave.Matches(true, "other.2", sessionGuid, 2), "now-current different scene refused");
Check(!boundSave.Matches(true, "bridge.2", Guid.NewGuid().ToString(), 2), "now-current different session refused");
Check(!boundSave.Matches(true, "bridge.2", sessionGuid, 3), "queued save after native load refused");
Check(!boundSave.Matches(false, "bridge.2", sessionGuid, 2), "no isolated write approval refuses scoped save");
saveIdentity["expectLoadGeneration"] = "0";
Check(!NextTrafficRequest.ParseSaveBinding(saveIdentity, out _), "invalid load generation cannot bind a save");


var active = new NextTrafficWriteGate(activeRequest: true, currentSceneBlocked: true, experimental: true);
Check(active.BlocksRoute("/game/load", mutating: true), "operation still executing cannot use recovery load exception");
var settled = new NextTrafficWriteGate(false, false, true);
Check(!settled.Busy && !settled.BlocksRoute("/game/save", mutating: true) && !settled.BlocksRoute("/sim/control", mutating: true), "normal writes resume after a known outcome");
var blocked = new NextTrafficWriteGate(false, true, true);
Check(blocked.BlocksRoute("/game/save", mutating: true) && blocked.BlocksRoute("/sim/run", mutating: true)
    && blocked.BlocksRoute("/build/traffic/lanes/undo", mutating: true) && blocked.BlocksRoute("/game/new", mutating: true), "unknown outcome blocks every other write");
Check(!blocked.BlocksRoute("/state", mutating: false) && !blocked.BlocksRoute("/game/load", mutating: true), "unknown outcome still allows reading and the original load checks");
var ordinary = new NextTrafficWriteGate(false, false, false);
Check(!ordinary.BlocksRoute("/game/save", mutating: true) && !ordinary.BlocksRoute("/sim/control", mutating: true), "ordinary default guard remains unchanged");
NextTrafficSameRootCases.Run(Check);
NextTrafficCityCases.Run(Check);
NextTrafficOperationsCases.Run(Check);
ZoneBatchCases.Run(Check);
DecorBatchCases.Run(Check);
PlacemakerCases.Run(Check);
BuildBatchCases.Run(Check);
BridgeSettingsCases.Run(Check);
Console.WriteLine($"PASS {passed} traffic bridge contract assertions");
