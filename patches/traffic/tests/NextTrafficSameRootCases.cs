using System;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using CS2MCP;
using Newtonsoft.Json.Linq;

internal static class NextTrafficSameRootCases
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CreateHardLink(string linkPath, string target, IntPtr reserved);

    internal static void Run(Action<bool, string> check)
    {
        var formal = Guid.NewGuid();
        var test = Guid.NewGuid();
        var recovery = Guid.NewGuid();
        var city = Guid.NewGuid();
        string root = Path.Combine(Path.GetTempPath(), "searoc-three-save-fixture");
        var names = new[] { "特拉普-正式保留", "特拉普-交通测试", "特拉普-备用恢复" };
        var config = new JObject
        {
            ["schema"] = 2, ["mode"] = "same_root_three_saves_v1", ["userDataPath"] = root,
            ["citySessionGuid"] = city.ToString(), ["formalSaveGuid"] = formal.ToString(),
            ["testSaveGuid"] = test.ToString(), ["recoverySaveGuid"] = recovery.ToString(),
        };
        NextTrafficSaveAsset Asset(string name, Guid checkpoint, bool local = true, bool valid = true,
            bool automatic = false, Guid? session = null)
            => new NextTrafficSaveAsset(name, "特拉普", checkpoint, session ?? city, local, valid, automatic);

        var rows = new[] { Asset(names[0], formal), Asset(names[1], test), Asset(names[2], recovery) };
        var scope = NextTrafficSameRootScope.Match(config, root, rows);
        check(scope != null && scope.IsApproved(test, city, "特拉普"), "exact manually saved test asset may write");
        check(!scope.IsApproved(formal, city, "特拉普"), "same-city formal asset cannot write");
        check(!scope.IsApproved(recovery, city, "特拉普"), "same-city emergency asset cannot write");
        check(!scope.IsApproved(Guid.NewGuid(), city, "特拉普"), "new checkpoint on same city has no inherited approval");
        check(!scope.IsApproved(test, Guid.NewGuid(), "特拉普"), "same checkpoint without current native city identity refused");
        check(!scope.IsApproved(test, city, "另一座城"), "test asset does not authorize a different live city");
        check(scope.CurrentCheckpoint(test, city, "特拉普") != null && scope.CurrentCheckpoint(Guid.NewGuid(), city, "特拉普") == null,
            "arbitrary same-city saved checkpoint has no provenance marker");
        check(NextTrafficSameRootScope.Match(config, root, rows.Append(Asset(names[2], Guid.NewGuid(), local: false)).ToArray()) == null,
            "cloud alias of reserved name prevents proving uniqueness");
        check(NextTrafficSameRootScope.Match(config, root, rows.Append(Asset("copy-by-name", test)).ToArray()) == null,
            "renamed copy with the same embedded checkpoint is refused");
        check(NextTrafficSameRootScope.Match(config, root, rows.Append(Asset("old-unrelated", Guid.Empty)).ToArray()) != null,
            "unrelated historical row with no checkpoint does not block three proved assets");
        check(NextTrafficSameRootScope.Match(config, root, new[] { rows[0], Asset(names[1], test, automatic: true), rows[2] }) == null,
            "autosave cannot supply the test role");
        check(NextTrafficSameRootScope.Match(config, root, new[] { rows[0], Asset(names[1], test, valid: false), rows[2] }) == null,
            "unloadable role asset refused");
        check(NextTrafficSameRootScope.Match(config, root, new[] { rows[0], Asset(names[1], test, session: Guid.NewGuid()), rows[2] }) == null,
            "same display path cannot substitute native city identity");
        check(NextTrafficSameRootScope.Match(config, Path.Combine(root, "different"), rows) == null,
            "configuration for another root cannot be applied");
        config["schema"] = 1;
        check(NextTrafficSameRootScope.Match(config, root, rows) == null, "old schema cannot activate same-root authority");
        config["schema"] = 2;
        config["testSaveGuid"] = formal.ToString();
        check(NextTrafficSameRootScope.Match(config, root, rows) == null, "configured protected checkpoint cannot be designated as test");
        check(NextTrafficSameRootScope.IsTestSlot("pre_traffic_slot_1") && NextTrafficSameRootScope.IsTestSlot("pre_traffic_restore_hold"),
            "test slots have their own namespace");
        string[] prohibited = { "pre_wo_slot_1", "pre_restore_hold", "PRE_TRAFFIC_SLOT_1", "pre_traffic_slot_1.", "pre_traffic_slot_1.cok",
            "./pre_traffic_slot_1", "pre_traffic_slot_6", names[0], names[1], names[2] };
        check(prohibited.All(name => !NextTrafficSameRootScope.IsTestSlot(name) && !NextTrafficSameRootScope.IsTestArchive(name)),
            "production names and Windows aliases cannot be test targets");
        check(NextTrafficSameRootScope.IsTestArchive("post-traffic-r3-f42-20320101000000000000")
            && !NextTrafficSameRootScope.IsTestArchive("post-wo-r3-f42-20320101000000000000"),
            "archives have a distinct exact namespace");
        check(!NextTrafficSameRootScope.IsApprovedTrafficChange("signals", JObject.Parse("""{"operation":"greenWaveMemberOffset"}"""))
            && NextTrafficSameRootScope.IsApprovedTrafficChange("signals", JObject.Parse("""{"operation":"exclusivePedestrian"}""")),
            "previous ordinary signal operation cannot extend five approved test changes");

        if (!RuntimeInformation.IsOSPlatform(OSPlatform.Windows))
            throw new PlatformNotSupportedException("Physical save identity fixture requires Windows.");
        string directory = Path.Combine(Path.GetTempPath(), "searoc-save-proof-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(directory);
        string ordinary = Path.Combine(directory, "slot.cok");
        string alias = Path.Combine(directory, "other-slot.cok");
        try
        {
            check(NextTrafficSaveFile.Read(ordinary, out var absent) && !absent.HasValue, "plain parent and a missing file permit initial allocation");
            File.WriteAllText(ordinary, "offline fixture");
            check(NextTrafficSaveFile.Read(ordinary, out var before) && before.HasValue, "real single-link package identity readable");
            if (!CreateHardLink(alias, ordinary, IntPtr.Zero))
                throw new IOException("Unable to create the Windows hard-link test fixture.");
            check(!NextTrafficSaveFile.Read(ordinary, out _) && !NextTrafficSaveFile.Read(alias, out _), "live NTFS hard-link pair rejected at both names");
            File.Delete(alias);
            check(NextTrafficSaveFile.Read(ordinary, out var after) && after.HasValue && before.HasValue && before.Value.Equals(after.Value),
                "after the other directory entry is gone the same single-link identity is visible");
        }
        finally
        {
            File.Delete(alias);
            File.Delete(ordinary);
            Directory.Delete(directory);
        }
    }
}
