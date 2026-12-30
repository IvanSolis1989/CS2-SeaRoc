using System;
using System.IO;
using System.Reflection;
using System.Runtime.Loader;
using System.Security.Cryptography;
using CS2MCP;
using Newtonsoft.Json.Linq;
using Unity.Collections;
using Unity.Entities;

int pass = 0;
void Check(bool value, string title)
{
    if (!value) throw new Exception(title);
    Console.WriteLine("PASS " + title);
    pass++;
}

if (args.Length is not (2 or 3)) throw new ArgumentException("Pass the game directory, the TLE managed DLL, and optionally the evidence output path.");
string tlePath = Path.GetFullPath(args[1]);
string tleDirectory = Path.GetDirectoryName(tlePath);
string managed = Path.Combine(Path.GetFullPath(args[0]), "Cities2_Data", "Managed");
string checksum = Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(tlePath)));
Check(checksum == "21CC5DE192F6DA188210A2508B427615149BA95381CC9273D13C8561BEA8DE25",
    "official TLE release SHA-256");
AssemblyLoadContext.Default.Resolving += (load, name) =>
{
    foreach (string root in new[] { managed, tleDirectory })
    {
        string path = Path.Combine(root, name.Name + ".dll");
        if (File.Exists(path)) return load.LoadFromAssemblyPath(path);
    }
    return null;
};
const string ns = "C2VM.TrafficLightsEnhancement.";
Assembly tle = AssemblyLoadContext.Default.LoadFromAssemblyPath(tlePath);
Check(tle.GetName().Version == new Version(1, 2, 0, 0)
    && tle.ManifestModule.ModuleVersionId == new Guid("808e8c7a-c1fd-455e-a112-edc2299c4d5c"), "official assembly exact identity");

Type config = tle.GetType(ns + "Components.CustomTrafficLights", true);
Type pattern = config.GetNestedType("Patterns");
object original = Activator.CreateInstance(config, Enum.Parse(pattern, "PermittedTurns"), Enum.Parse(config.GetNestedType("TrafficMode"), "Dynamic"));
FieldInfo timer = config.GetField("m_Timer");
timer.SetValue(original, (uint)37);
object before = config.GetMethod("GetPatternOnly").Invoke(original, null);
JObject delta = JObject.FromObject(NextSignalRequest.ProjectDetachedComponent(original, before,
    "SetPatternOnly", "GetPatternOnly", "ProtectedTurns"));
Check((string)delta["after"] == "ProtectedTurns" && config.GetMethod("GetPatternOnly").Invoke(original, null).Equals(before)
    && (uint)timer.GetValue(original) == 37, "real TLE protected pattern setter on detached copy");

object pedestrian = config.GetMethod("GetPedestrianMode").Invoke(original, null);
delta = JObject.FromObject(NextSignalRequest.ProjectDetachedComponent(original, pedestrian,
    "SetPedestrianMode", "GetPedestrianMode", "Exclusive"));
Check((string)delta["after"] == "Exclusive" && config.GetMethod("GetPedestrianMode").Invoke(original, null).Equals(pedestrian),
    "real TLE pedestrian setter on detached copy");

Type timing = tle.GetType(ns + "Components.PatternPhaseTiming", true);
object row = Activator.CreateInstance(timing);
timing.GetField("m_MaxDuration").SetValue(row, (ushort)8);
timing.GetField("m_Clearance").SetValue(row, (ushort)6);
delta = JObject.FromObject(NextSignalRequest.ProjectDetachedTiming(row, 1, 4));
Check((int)delta["afterMaximumSteps"] == 4 && (int)delta["afterEffectiveGreenSteps"] == 6
    && (ushort)timing.GetField("m_MaxDuration").GetValue(row) == 8, "real TLE GreenSteps retains clearance on detached timing");

Type group = tle.GetType(ns + "Systems.TrafficGroupSystem", true);
Check(group.GetMethod("SetMemberOffset", new[] { typeof(Entity), typeof(int) })?.ReturnType == typeof(void),
    "official TLE public offset setter signature");
Check(group.GetMethod("GetGroupMembers", new[] { typeof(Entity) })?.ReturnType == typeof(NativeList<Entity>)
    && group.GetMethod("TryGetJunctionCycle", new[] { typeof(Entity), typeof(int).MakeByRefType(), typeof(int).MakeByRefType() })
        ?.ReturnType == typeof(bool), "official TLE public group/cycle read signatures");

bool Parse(string json) => NextSignalRequest.TryParse(JObject.Parse(json), out _);
Check(Parse("""{"operation":"protectedTurn","enabled":true}""") &&
    Parse("""{"operation":"exclusivePedestrian","enabled":false}"""), "strict supported Boolean operations");
Check(Parse("""{"operation":"phaseTiming","phase":16,"durationSteps":120}""") &&
    Parse("""{"operation":"greenWaveMemberOffset","offsetSteps":0}""") &&
    Parse("""{"operation":"greenWaveCycleTiming","cycleSteps":600}"""), "strict supported timing and coordination operations");
Check(!Parse("""{"operation":"phaseTiming","phase":2.0,"durationSteps":120}""") &&
    !Parse("""{"operation":"phaseTiming","phase":2,"durationSteps":121}""") &&
    !Parse("""{"operation":"protectedTurn","enabled":1}""") &&
    !Parse("""{"operation":"greenWaveMemberOffset","offsetSteps":-1}""") &&
    !Parse("""{"operation":"greenWaveMemberOffset","offsetSteps":123456789123456789123456789}""") &&
    !Parse("""{"operation":"greenWaveCycleTiming","cycleSteps":30,"group":"3:1"}"""), "type, range and extra target refusal");

Entity Id(int number, int version = 1) => new Entity { Index = number, Version = version };
NextSignalRequest.OffsetState Fixture(int steps = 4, bool locked = false, int other = 0, int revision = 1) => new()
{
    Group = Id(1), Target = Id(3, revision), Cycle = 12, State = "Running", Direction = "Forward", TargetSpeed = 40,
    AutoCycle = false, Reference = 1, Route = Id(40),
    Members = new[] {
        new NextSignalRequest.OffsetMember { Id = Id(2), Leader = Id(2), IsLeader = true, Steps = other, PhaseCount = 2, LocalCycle = 12, Fit = "Fits" },
        new NextSignalRequest.OffsetMember { Id = Id(3, revision), Leader = Id(2), Steps = steps, Locked = locked, PhaseCount = 2, LocalCycle = 12, Fit = "Fits" }
    }
};
var pending = Fixture();
var reads = 0;
var sends = 0;
var result = NextSignalRequest.InvokeMemberOffset(7, () => ++reads == 1 ? pending : Fixture(7, true),
    () => sends++, pending);
Check(result.Status == "APPLIED_VERIFIED" && sends == 1 && reads == 2, "one invocation and group read-back");
reads = 0; sends = 0;
result = NextSignalRequest.InvokeMemberOffset(7, () => Fixture(revision: 2), () => sends++, pending);
Check(result.Status == "REFUSED" && sends == 0, "stale target version refuses before invocation");
result = NextSignalRequest.InvokeMemberOffset(12, () => pending, () => sends++, pending);
Check(result.Status == "REFUSED" && sends == 0, "no native modulo outside current cycle");
result = NextSignalRequest.InvokeMemberOffset(7, () => Fixture(7, true), () => sends++, Fixture(7, true));
Check(result.Status == "NO_CHANGE" && sends == 0, "previously applied offset is not sent twice");
reads = 0;
result = NextSignalRequest.InvokeMemberOffset(7, () => ++reads == 1 ? pending : Fixture(7, true, other: 1),
    () => sends++, pending);
Check(result.Status == "APPLY_UNVERIFIED" && sends == 1, "other member mutation prevents success");
reads = 0;
result = NextSignalRequest.InvokeMemberOffset(7, () => ++reads == 1 ? pending : Fixture(7, true),
    () => { sends++; throw new InvalidOperationException(); }, pending);
Check(result.Status == "APPLY_UNVERIFIED" && sends == 2 && reads == 2, "exception preserves indeterminate write and only reads back");
reads = 0;
result = NextSignalRequest.InvokeMemberOffset(7,
    () => ++reads == 1 ? pending : throw new InvalidOperationException(), () => sends++, pending);
Check(result.Status == "APPLY_UNVERIFIED" && sends == 3 && reads == 2, "failed read-back never retries native write");
Type route = tle.GetType(ns + "Utils.SyncRoute", true);
Check(Math.Abs((float)route.GetField("SecondsPerStep").GetRawConstantValue() - 1.0666667f) < 0.00001f,
    "actual TLE seconds-per-step constant");
int selected = 0;
result = NextSignalRequest.InvokeMemberOffset(7, () => throw new InvalidOperationException(), () => selected++, pending);
Check(result.Status == "REFUSED" && selected == 0, "failed initial read refuses with zero invocation");
NextSignalRequest.OffsetState stopped = Fixture(); stopped.State = "Stopped"; stopped.Members[1].Fit = "NoPlan"; stopped.Members[1].PhaseCount = 0;
NextSignalRequest.OffsetState stoppedChanged = Fixture(7, true); stoppedChanged.State = "Stopped"; stoppedChanged.Members[1].Fit = "NoPlan"; stoppedChanged.Members[1].PhaseCount = 0;
reads = 0;
result = NextSignalRequest.InvokeMemberOffset(7, () => ++reads == 1 ? stopped : stoppedChanged, () => selected++, stopped);
Check(result.Status == "APPLIED_VERIFIED" && selected == 1, "stopped group and no local phase are observations only");
NextSignalRequest.OffsetState leader = Fixture(); leader.Target = Id(2);
result = NextSignalRequest.InvokeMemberOffset(7, () => leader, () => selected++, leader);
Check(result.Status == "REFUSED" && selected == 1, "official leader no-op is refused, not sent");
Check(NextSignalRequest.IsCanonicalOffset(11, 12f) && !NextSignalRequest.IsCanonicalOffset(12, 12f),
    "exact stored offset bounds match native modulo");
reads = 0;
result = NextSignalRequest.InvokeMemberOffset(7, () =>
{
    if (++reads == 1) return pending;
    var altered = Fixture(7, true);
    altered.Members[0].PinnedPhase = 2;
    return altered;
}, () => selected++, pending);
Check(result.Status == "APPLY_UNVERIFIED" && selected == 2, "unexpected peer pinned phase difference is retained");
object protectedTurn = NextTrafficSignalsPhaseContract.Project(original, NextSignalOperation.ProtectedTurn, true);
var protectedSelection = NextTrafficSignalsPhaseContract.Read(protectedTurn);
Check(protectedSelection.pattern == "ProtectedTurns" && protectedSelection.mode == uint.MaxValue
    && (uint)timer.GetValue(protectedTurn) == 37
    && NextTrafficSignalsPhaseContract.Read(original).pattern == "PermittedTurns", "actual protected preset projection preserves original and native timer");

object exclusive = NextTrafficSignalsPhaseContract.Project(original, NextSignalOperation.ExclusivePedestrian, true);
Check(NextTrafficSignalsPhaseContract.Read(exclusive).pedestrianMode == "Exclusive"
    && NextTrafficSignalsPhaseContract.Read(original).pedestrianMode != "Exclusive",
    "actual existing preset pedestrian projection uses official setter without mutation");

object custom = Activator.CreateInstance(config, Enum.Parse(pattern, "CustomPhase"), Enum.Parse(config.GetNestedType("TrafficMode"), "Dynamic"));
Check(NextTrafficSignalsPhaseContract.Project(custom, NextSignalOperation.ProtectedTurn, true) == null
    && NextTrafficSignalsPhaseContract.Project(custom, NextSignalOperation.ExclusivePedestrian, true) == null,
    "preserves custom phase configurations");

NextTrafficSignalsPhaseContract.Movement Signal(string kind, ushort go, ushort yield = 0, ushort? actualYield = null) => new()
{
    Kind = kind, Go = go, Yield = yield, Signal = (ushort)(go | yield), NativeYield = actualYield ?? yield
};
bool VerifyPhase(NextSignalOperation operation, int pedestrianMask,
    params NextTrafficSignalsPhaseContract.Movement[] movements) =>
    NextTrafficSignalsPhaseContract.VerifiesGeneratedPlan(operation, 4, 4, pedestrianMask, movements);
Check(VerifyPhase(NextSignalOperation.ProtectedTurn, 0,
    Signal("CentreTurn", 1), Signal("CentreTurn", 2), Signal("Straight", 4), Signal("KerbTurn", 8)),
    "every protected turn independently clears competing movement masks");
Check(!VerifyPhase(NextSignalOperation.ProtectedTurn, 0,
    Signal("CentreTurn", 1), Signal("CentreTurn", 2), Signal("Straight", 4, 2)),
    "one centre lane still sharing opposing through yield blocks protected proof");
Check(!VerifyPhase(NextSignalOperation.ProtectedTurn, 0,
    Signal("CentreTurn", 1), Signal("CentreTurn", 0), Signal("Straight", 4)),
    "one left without a green invalidates the phase proof");
Check(VerifyPhase(NextSignalOperation.ExclusivePedestrian, 8,
    Signal("Crosswalk", 8), Signal("Crosswalk", 8), Signal("Straight", 4)),
    "all crosswalks independently proven by applied pedestrian-only masks");
Check(!VerifyPhase(NextSignalOperation.ExclusivePedestrian, 8,
    Signal("Crosswalk", 8), Signal("Crosswalk", 4), Signal("Straight", 4)),
    "missing an existing crossing rejects exclusive pedestrian proof");
Check(!VerifyPhase(NextSignalOperation.ExclusivePedestrian, 8,
    Signal("Crosswalk", 8), Signal("Straight", 4, 8)),
    "vehicle yielding in pedestrian-only phase invalidates separation");
Check(!VerifyPhase(NextSignalOperation.ExclusivePedestrian, 8,
    Signal("Crosswalk", 8), Signal("Straight", 4, 2, 8)),
    "actual native yield conflicting with the plan invalidates read-back");
Check(!VerifyPhase(NextSignalOperation.ExclusivePedestrian, 16,
    Signal("Crosswalk", 16), Signal("Straight", 4)),
    "mask wider than native reported group count invalidates read-back");
var crossing1 = Signal("Crosswalk", 8);
crossing1.Lane = Id(41);
var crossing2 = Signal("Crosswalk", 8);
crossing2.Lane = Id(42);
var through = Signal("Straight", 4);
through.Lane = Id(43);
through.SourceLane = Id(44);
Check(NextTrafficSignalsPhaseContract.SameCoverage(new[] { crossing1, crossing2, through },
    new[] { through, crossing2, crossing1 }), "versioned movement coverage is stable under native row reorder");
Check(!NextTrafficSignalsPhaseContract.SameCoverage(new[] { crossing1, crossing2, through },
    new[] { crossing1, through }), "missing crossing fails even if remaining native phase masks are valid");
var changedThrough = Signal("Straight", 4);
changedThrough.Lane = through.Lane;
changedThrough.SourceLane = Id(44, 2);
Check(!NextTrafficSignalsPhaseContract.SameCoverage(new[] { crossing1, crossing2, through },
    new[] { crossing1, crossing2, changedThrough }), "source lane version change fails movement equivalence");
var initial = NextTrafficSignalsPhaseContract.Read(
    NextTrafficSignalsPhaseContract.InitializePermittedTurns(config));
Check(initial.patternFlags == 16 && initial.pattern == "PermittedTurns" && initial.mode == uint.MaxValue
    && initial.pedestrianMode == "WithTraffic", "first configuration uses the actual TLE preset ABI");
Type nativeNodeUtils = tle.GetType(ns + "Utils.NodeUtils", true);
MethodInfo buildConnectionMap = nativeNodeUtils.GetMethod("GetLaneConnectionMap", new[]
{
    typeof(Allocator), typeof(DynamicBuffer<Game.Net.SubLane>), typeof(DynamicBuffer<Game.Net.ConnectedEdge>),
    typeof(BufferLookup<Game.Net.SubLane>), typeof(ComponentLookup<Game.Net.Lane>)
});
Check(buildConnectionMap != null && typeof(IDisposable).IsAssignableFrom(buildConnectionMap.ReturnType)
    && nativeNodeUtils.GetMethod("GetLaneConnectionFromNodeSubLane",
        new[] { typeof(Entity), buildConnectionMap.ReturnType, typeof(bool) }) != null, "official disposable road lane map signatures");
Type nativeClassifier = tle.GetType(ns + "Utils.Patterns.MovementClassifier", true);
MethodInfo chooseDirection = nativeClassifier.GetMethod("Classify", new[] { typeof(Game.Net.CarLaneFlags), typeof(bool) });
Check(chooseDirection.Invoke(null, new object[] { Game.Net.CarLaneFlags.TurnLeft, false }).ToString() == "CentreTurn"
    && chooseDirection.Invoke(null, new object[] { Game.Net.CarLaneFlags.TurnRight, false }).ToString() == "KerbTurn"
    && chooseDirection.Invoke(null, new object[] { Game.Net.CarLaneFlags.TurnLeft, true }).ToString() == "KerbTurn",
    "actual TLE labels distinguish handedness and centre/kerb turns");
Type nativeMovement = tle.GetType(ns + "Utils.Patterns.Movement", true);
Type nativeList = typeof(NativeList<>).MakeGenericType(nativeMovement);
Type initializeJob = tle.GetType(ns + "Systems.TrafficLightSystems.Initialisation.PatchedTrafficLightInitializationSystem+InitializeTrafficLightsJob", true);
Type nativeMatrix = tle.GetType(ns + "Utils.Patterns.MovementConflicts", true);
Type nativeConflictKind = tle.GetType(ns + "Utils.Patterns.ConflictKind", true);
MethodInfo buildConflictMatrix = nativeMatrix.GetMethod("Build", new[] { initializeJob.MakeByRefType(), nativeList, typeof(Allocator) });
Check(nativeList.GetMethod("Add", new[]{nativeMovement.MakeByRefType()}) != null && buildConflictMatrix != null
    && typeof(IDisposable).IsAssignableFrom(buildConflictMatrix.ReturnType)
    && buildConflictMatrix.ReturnType.GetMethod("Get", new[]{typeof(int), typeof(int)}) != null
    && nativeMatrix.GetMethod("Classify", new[]{typeof(Game.Net.OverlapFlags), nativeConflictKind.MakeByRefType()}) != null,
    "actual TLE read-only matrix builder and raw overlap classifier signatures");

MethodInfo classifyOverlap = nativeMatrix.GetMethod("Classify", new[]
    { typeof(Game.Net.OverlapFlags), nativeConflictKind.MakeByRefType() });
string NativeConflict(Game.Net.OverlapFlags flags)
{
    object[] arguments = { flags, Activator.CreateInstance(nativeConflictKind) };
    return (bool)classifyOverlap.Invoke(null, arguments) ? arguments[1].ToString() : "None";
}
Check(NativeConflict(Game.Net.OverlapFlags.MergeEnd) == "Merge"
    && NativeConflict(Game.Net.OverlapFlags.OverlapRight) == "Cross"
    && NativeConflict(Game.Net.OverlapFlags.MergeFlip | Game.Net.OverlapFlags.MergeEnd) == "HeadOn"
    && NativeConflict(Game.Net.OverlapFlags.MergeStart) == "None", "actual TLE overlap classes distinguish compatible merge from crossing and head-on");


// Every U-turn is a give-way (Unsafe) lane, and Game.Net.LaneOverlapSystem marks an overlap Unsafe when
// either lane is. TLE's matrix therefore reads "None" for all of these; the shape has to come from the raw flags.
const Game.Net.OverlapFlags giveWay = Game.Net.OverlapFlags.Unsafe | Game.Net.OverlapFlags.Road;
string Geometry(params Game.Net.OverlapFlags[] overlaps) =>
    NextTrafficSignalsPhaseContract.WorstOverlap(overlaps, NativeConflict);
bool AllowedWithLeft(string peer, bool sameSource, params Game.Net.OverlapFlags[] overlaps) =>
    NextTrafficSignalsPhaseContract.IsCompatibleWithProtectedTurn(peer, sameSource, Geometry(overlaps), Geometry(overlaps));
Check(AllowedWithLeft("UTurn", true, giveWay | Game.Net.OverlapFlags.MergeStart)
    && AllowedWithLeft("UTurn", true, giveWay | Game.Net.OverlapFlags.MergeStart, giveWay | Game.Net.OverlapFlags.OverlapLeft),
    "left turn and U-turn leaving the same lane may share a protected phase");
Check(AllowedWithLeft("UTurn", false) && AllowedWithLeft("KerbTurn", false, giveWay | Game.Net.OverlapFlags.MergeEnd)
    && AllowedWithLeft("KerbTurn", false, Game.Net.OverlapFlags.Road | Game.Net.OverlapFlags.MergeEnd),
    "U-turn that never meets the left turn, and right turn that only merges, remain protected");
Check(!AllowedWithLeft("UTurn", false, giveWay | Game.Net.OverlapFlags.OverlapRight)
    && !AllowedWithLeft("KerbTurn", false, giveWay | Game.Net.OverlapFlags.MergeEnd, giveWay | Game.Net.OverlapFlags.OverlapLeft)
    && !AllowedWithLeft("UTurn", false, giveWay | Game.Net.OverlapFlags.MergeEnd | Game.Net.OverlapFlags.MergeFlip),
    "a give-way movement that really crosses or faces the left turn is still a conflict");
Check(!NextTrafficSignalsPhaseContract.IsCompatibleWithProtectedTurn("KerbTurn", false, "Merge", "Cross")
    && !NextTrafficSignalsPhaseContract.IsCompatibleWithProtectedTurn("UTurn", false, null, null),
    "either direction can refuse, and unread geometry never counts as clear");
Check(!AllowedWithLeft("Straight", false) && !AllowedWithLeft("Crosswalk", false),
    "through traffic and crosswalks are never excused by geometry");

object LiveSetting(uint clock, int walkMask, string name = "PermittedTurns", string walkers = "WithTraffic")
{
    object setting = Activator.CreateInstance(config, Enum.Parse(pattern, name), Enum.Parse(config.GetNestedType("TrafficMode"), "Dynamic"));
    config.GetMethod("SetPedestrianMode").Invoke(setting, new[] { Enum.Parse(pedestrian.GetType(), walkers) });
    config.GetMethod("SetPedestrianPhaseGroupMask").Invoke(setting, new object[] { walkMask });
    timer.SetValue(setting, clock);
    return setting;
}
Check(NextTrafficSignalsPhaseContract.SameSavedValue(LiveSetting(5, 0), LiveSetting(90, 4)),
    "running timer and TLE's recomputed pedestrian mask do not hide our own setting");
object otherOptions = LiveSetting(5, 0);
config.GetMethod("SetOptions").Invoke(otherOptions, new[] { Enum.Parse(config.GetNestedType("TrafficOptions"), "None") });
Check(!NextTrafficSignalsPhaseContract.SameSavedValue(LiveSetting(5, 0), LiveSetting(5, 0, "ProtectedTurns"))
    && !NextTrafficSignalsPhaseContract.SameSavedValue(LiveSetting(5, 0), LiveSetting(5, 0, walkers: "Exclusive"))
    && !NextTrafficSignalsPhaseContract.SameSavedValue(LiveSetting(5, 0), LiveSetting(5, 0, "Vanilla"))
    && !NextTrafficSignalsPhaseContract.SameSavedValue(LiveSetting(5, 0), otherOptions),
    "any setting changed since the write, by the player or by TLE, stops an undo");
Check(NextTrafficSignalsPhaseContract.SameSavedValue(null, null)
    && !NextTrafficSignalsPhaseContract.SameSavedValue(null, LiveSetting(0, 0))
    && !NextTrafficSignalsPhaseContract.SameSavedValue(LiveSetting(0, 0), null),
    "a node that had no TLE setting is restored only when it has none again");

var phaseQueued = NextTrafficTlePublicationStage.WaitingForModification4;
var phaseSubmitted = NextTrafficTlePublicationStage.WaitingForModification4BBarrier;
var phasePublished = NextTrafficTlePublicationStage.BarrierObserved;
Check(NextTrafficTlePublication.StatusWithoutReceipt("APPLIED_OBSERVED", undo: false) == null
    && NextTrafficTlePublication.StatusWithoutReceipt("APPLY_UNDONE", undo: false) == "APPLY_UNDONE"
    && NextTrafficTlePublication.StatusWithoutReceipt("REFUSED", undo: false) == "APPLY_UNVERIFIED"
    && NextTrafficTlePublication.StatusWithoutReceipt("UNDONE", undo: true) == "UNDO_UNVERIFIED",
    "a write without a receipt goes back first and is unknown only if that fails too");
Check(NextTrafficTlePublication.ReadbackBlocker(phaseQueued, false, false, false, true, false) == "WAIT"
    && NextTrafficTlePublication.ReadbackBlocker(phaseQueued, false, false, false, true, true) == "tle_modification4_not_observed",
    "queued write requires the actual game stage and times out distinctly before writing");
Check(NextTrafficTlePublication.ReadbackBlocker(phaseSubmitted, false, false, false, true, false) == "WAIT"
    && NextTrafficTlePublication.ReadbackBlocker(phaseSubmitted, false, true, true, true, true) == "tle_modification4b_barrier_not_observed",
    "cleared Updated or preexisting buffers cannot substitute for the native publish barrier");
Check(NextTrafficTlePublication.ReadbackBlocker(phasePublished, false, false, false, true, false) ==
    "tle_native_plan_not_published_after_modification4b", "r127 raw mask/config alone cannot be booked as publication");
Check(NextTrafficTlePublication.ReadbackBlocker(phasePublished, false, true, false, true, false) ==
    "tle_native_plan_not_published_after_modification4b", "a timing buffer alone is not an actual generated lane plan");
Check(NextTrafficTlePublication.ReadbackBlocker(phasePublished, true, true, true, true, false) == "WAIT"
    && NextTrafficTlePublication.ReadbackBlocker(phasePublished, true, true, true, true, true) ==
       "tle_updated_not_consumed_after_modification4b", "publication is not complete while the native marker remains");
Check(NextTrafficTlePublication.ReadbackBlocker(phasePublished, false, true, true, true, false) == null,
    "the actual barrier, both nonempty publish buffers and cleared marker make the readback complete");
Check(NextTrafficTlePublication.ReadbackBlocker(phasePublished, false, false, false, false, false) == null
    && NextTrafficTlePublication.ReadbackBlocker(phasePublished, false, true, true, false, false) ==
       "tle_native_plan_not_removed_after_modification4b"
    && NextTrafficTlePublication.ReadbackBlocker(phasePublished, false, false, true, false, false) ==
       "tle_native_plan_not_removed_after_modification4b",
    "undoing a first configuration is complete only when both plan buffers are gone");
bool HasFields(Type type, params string[] names) => Array.TrueForAll(names, name => type.GetField(name) != null);
Type planLane = tle.GetType(ns + "Components.PatternPlanLane", true);
Type nativeCell = tle.GetType(ns + "Utils.Patterns.MovementConflict", true);
Check(HasFields(planLane, "m_SubLane", "m_SourceSubLane", "m_Kind", "m_GoMask", "m_YieldMask", "m_YieldRespectsPriority")
    && HasFields(timing, "m_MaxDuration", "m_Clearance") && HasFields(nativeCell, "m_Present", "m_Kind")
    && HasFields(nativeMovement, "m_NodeSubLane", "m_Kind") && HasFields(initializeJob, "m_CurveData", "m_Overlaps", "m_ExtraTypeHandle")
    && HasFields(initializeJob.GetField("m_ExtraTypeHandle").FieldType, "m_TrackLane")
    && config.GetProperty("m_PedestrianPhaseGroupMask") != null
    && Array.TrueForAll(new[] { "Straight", "CentreTurn", "KerbTurn", "UTurn", "Crosswalk" },
        name => Enum.IsDefined(planLane.GetField("m_Kind").FieldType, name)),
    "every TLE plan, conflict and job member read by name exists in the installed build");
Type generationNote = tle.GetType(ns + "Components.PatternGenerationNote", true);
Check(generationNote.GetField("m_EdgeA")?.FieldType == typeof(Entity)
    && generationNote.GetField("m_EdgeB")?.FieldType == typeof(Entity)
    && Enum.IsDefined(generationNote.GetField("m_Kind").FieldType, "LeftDemotedToPermissive")
    && Enum.IsDefined(generationNote.GetField("m_Kind").FieldType, "PlanTooLarge"),
    "actual TLE native publication carries scoped generation diagnoses");
if (args.Length == 3)
{
    var evidence = new
    {
        evidenceKind = "detached_official_tle_configuration_only",
        verifiedAssemblySha256 = checksum,
        assemblyVersion = tle.GetName().Version.ToString(),
        sourceModuleVersionId = tle.ManifestModule.ModuleVersionId,
        projections = new[]
        {
            new { operation = "protectedTurn", enabled = true, before = NextTrafficSignalsPhaseContract.Read(original),
                proposed = protectedSelection },
            new { operation = "exclusivePedestrian", enabled = true, before = NextTrafficSignalsPhaseContract.Read(original),
                proposed = NextTrafficSignalsPhaseContract.Read(exclusive) }
        }
    };
    File.WriteAllText(Path.GetFullPath(args[2]), JObject.FromObject(evidence).ToString());
}
Console.WriteLine("TOTAL " + pass);
