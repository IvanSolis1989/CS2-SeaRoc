using System;
using System.IO;
using System.Linq;
using System.Reflection.Metadata;
using System.Reflection.PortableExecutable;
using CS2MCP;

int assertions = 0;
void Check(bool condition, string message)
{
    if (!condition)
        throw new InvalidOperationException(message);
    assertions++;
}

var lane = new NextPriorityLane(5, 2, 1, true);
var opposite = new NextPriorityLane(4, 2, 1, false);
var neighbor = new NextPriorityLane(6, 2, 1, true);
var stop = new NextPriorityRow(lane, NextPriorityValue.Stop);
var yield = new NextPriorityRow(lane, NextPriorityValue.Yield);
var reset = new NextPriorityRow(lane, NextPriorityValue.Default);
var otherEnd = new NextPriorityRow(opposite, NextPriorityValue.Yield);
var otherLane = new NextPriorityRow(neighbor, NextPriorityValue.RightOfWay);
var existing = new[] { otherEnd, stop, otherLane };
bool Saves(NextPriorityEdit edit, params NextPriorityRow[] rows) => edit.After.Count == rows.Length
    && rows.All(row => edit.After.Any(saved => saved.Lane.Equals(row.Lane) && saved.Value == row.Value));

// Traffic's ApplyPrioritiesSystem keeps only non-default rows and drops buffer and marker when none is left.
Check(NextPriorityEdit.TryPlan(lane, NextPriorityValue.Yield, true, existing, out NextPriorityEdit preserved)
    && Saves(preserved, otherEnd, yield, otherLane), "one row replaced; the neighbor and the other end of the road survive");
Check(preserved.HadBuffer && preserved.Before.SequenceEqual(existing), "original rows stay available for undo");
Check(NextPriorityEdit.TryPlan(lane, NextPriorityValue.Yield, false, null, out NextPriorityEdit fresh)
    && !fresh.HadBuffer && Saves(fresh, yield), "first priority on a clean road");
Check(NextPriorityEdit.TryPlan(lane, NextPriorityValue.Default, false, null, out NextPriorityEdit noChange) && noChange.Unchanged, "default on a clean road is no change");
Check(NextPriorityEdit.TryPlan(lane, NextPriorityValue.Stop, true, existing, out NextPriorityEdit same) && same.Unchanged, "saving the same value again is no change");
Check(NextPriorityEdit.TryPlan(lane, NextPriorityValue.Default, true, new[] { stop }, out NextPriorityEdit clear)
    && !clear.Unchanged && Saves(clear), "default removes the last row");
Check(NextPriorityEdit.TryPlan(lane, NextPriorityValue.Default, true, existing, out NextPriorityEdit partialReset)
    && Saves(partialReset, otherEnd, otherLane), "default must preserve others");
Check(!NextPriorityEdit.TryPlan(lane, NextPriorityValue.Stop, true, null, out _), "incomplete marker and buffer pair blocks");
Check(!NextPriorityEdit.TryPlan(lane, NextPriorityValue.Stop, false, existing, out _), "unmarked persisted rows block");
Check(!NextPriorityEdit.TryPlan(lane, NextPriorityValue.Stop, true, Array.Empty<NextPriorityRow>(), out _), "empty persisted buffer blocks");
Check(!NextPriorityEdit.TryPlan(lane, NextPriorityValue.Stop, true, new[] { stop, yield }, out _), "duplicate source lane blocks");
Check(!NextPriorityEdit.TryPlan(lane, NextPriorityValue.Stop, true, new[] { reset }, out _), "unexpected default in persisted buffer blocks");
Check(!NextPriorityEdit.TryPlan(lane, (NextPriorityValue)9, false, null, out _), "unknown priority blocks");
var aliasedEnd = new NextPriorityRow(new NextPriorityLane(5, 3, 2, false), NextPriorityValue.Yield);
Check(!NextPriorityEdit.TryPlan(lane, NextPriorityValue.Stop, true, new[] { aliasedEnd, stop }, out _),
    "Traffic resolves by lane index only, so different endpoint/group cannot make duplicate indices independent");
Check(!NextPriorityEdit.TryPlan(lane, NextPriorityValue.Stop, true, new[] { aliasedEnd }, out _),
    "do not add a newly conflicting definition when the existing same index belongs to another endpoint");

if (args.Length != 1)
    throw new ArgumentException("pass the absolute path to the frozen Traffic.dll");
using var file = File.OpenRead(args[0]);
using var pe = new PEReader(file);
MetadataReader metadata = pe.GetMetadataReader();
AssemblyDefinition assembly = metadata.GetAssemblyDefinition();
Check(metadata.GetString(assembly.Name) == "Traffic" && assembly.Version == new Version(0, 2, 14, 2), "actual Traffic assembly name and version");
Check(metadata.GetGuid(metadata.GetModuleDefinition().Mvid) == new Guid("64dc4c37-1d43-44b9-9c68-2aa762e2d6ae"), "actual Traffic binary identity");
TypeDefinition Find(string typeNamespace, string name) => metadata.TypeDefinitions.Select(metadata.GetTypeDefinition)
    .Single(type => metadata.GetString(type.Namespace) == typeNamespace && metadata.GetString(type.Name) == name);
string[] Fields(TypeDefinition type) => type.GetFields().Select(metadata.GetFieldDefinition).Select(field => metadata.GetString(field.Name)).ToArray();
Check(Fields(Find("Traffic.Components.PrioritySigns", "LanePriority")).SequenceEqual(new[] { "laneIndex", "priority", "isEnd" }), "actual saved priority row fields");
Check(Fields(Find("Traffic.Components.PrioritySigns", "PriorityType")).Skip(1).SequenceEqual(Enum.GetNames<NextPriorityValue>()), "actual priority values keep their order");
Console.WriteLine($"Passed {assertions} offline priority contract assertions against the frozen Traffic.dll.");
