using System;
using System.IO;
using CS2MCP;
using Newtonsoft.Json.Linq;

internal static class NextTrafficTestProfileCases
{
    internal static void Run(Action<bool, string> check)
    {
        string fixture = Path.Combine(Path.GetTempPath(), "searoc-traffic-profile-" + Guid.NewGuid().ToString("N"));
        string user = Path.Combine(fixture, "independent-profile");
        string main = Path.Combine(fixture, "main-profile");
        string mods = Path.Combine(user, "Mods");
        string mod = Path.Combine(mods, "CS2MCP");
        string executable = Path.Combine(mod, "CS2MCP.dll");
        string settings = Path.Combine(mod, NextTrafficTestProfile.FileName);
        string testSave = Guid.NewGuid().ToString();
        string mainSave = Guid.NewGuid().ToString();
        Directory.CreateDirectory(mod);
        Directory.CreateDirectory(main);
        File.WriteAllText(executable, "");
        try
        {
            var profile = new JObject
            {
                ["schema"] = 1,
                ["userDataPath"] = user,
                ["mainUserDataPath"] = main,
                ["testSaveGuid"] = testSave,
                ["mainSaveGuid"] = mainSave,
            };
            void WriteProfile() => File.WriteAllText(settings, profile.ToString());
            NextTrafficTestProfileState Read(string save, string assetRoot = null, string modFile = null, int port = 8642)
                => NextTrafficTestProfile.ReadStatus(user, assetRoot ?? user, modFile ?? executable, save, port, 8642);

            check(Read(testSave) == NextTrafficTestProfileState.Unavailable, "no deployment file leaves writes unavailable");
            WriteProfile();
            check(Read(testSave) == NextTrafficTestProfileState.ApprovedSave, "only exact approved save enables isolated mutations");
            check(Read(Guid.NewGuid().ToString()) == NextTrafficTestProfileState.IsolatedStorage, "new save reload remains identifiable for read only");
            check(Read(null) == NextTrafficTestProfileState.IsolatedStorage, "no save identity can still describe isolated storage");
            check(Read(mainSave) == NextTrafficTestProfileState.Unavailable, "main save identity refused even under candidate storage");
            check(Read(testSave, assetRoot: main) == NextTrafficTestProfileState.Unavailable, "actual asset user root mismatch refused");
            check(Read(testSave, modFile: Path.Combine(main, "CS2MCP.dll")) == NextTrafficTestProfileState.Unavailable, "different mod source refused");
            check(Read(testSave, port: 8643) == NextTrafficTestProfileState.Unavailable, "port outside current guarded transport refused");
            profile["userDataPath"] = Path.Combine(user, ".");
            WriteProfile();
            check(Read(testSave) == NextTrafficTestProfileState.ApprovedSave, "canonical same root accepted");
            profile["userDataPath"] = main;
            WriteProfile();
            check(Read(testSave) == NextTrafficTestProfileState.Unavailable, "unmatched configured test root refused");
            profile["userDataPath"] = user;
            profile["mainUserDataPath"] = user;
            WriteProfile();
            check(Read(testSave) == NextTrafficTestProfileState.Unavailable, "active path cannot be the main data root");
            profile["mainUserDataPath"] = Path.Combine(user, "nested-main");
            WriteProfile();
            check(Read(testSave) == NextTrafficTestProfileState.Unavailable, "nested profile roots refused");
            profile["mainUserDataPath"] = main;
            profile["mainSaveGuid"] = testSave;
            WriteProfile();
            check(Read(testSave) == NextTrafficTestProfileState.Unavailable, "same save identifier cannot distinguish test from main");
            profile["mainSaveGuid"] = mainSave;
            profile["undocumented"] = "option";
            WriteProfile();
            check(Read(testSave) == NextTrafficTestProfileState.Unavailable, "unexpected deployment field refused");
            profile.Remove("undocumented");
            File.WriteAllText(settings, profile.ToString().Insert(1, "\"schema\":1,"));
            check(Read(testSave) == NextTrafficTestProfileState.Unavailable, "duplicate deployment fields refused");
            File.WriteAllText(settings, new string(' ', 4097));
            check(Read(testSave) == NextTrafficTestProfileState.Unavailable, "oversized deployment configuration refused");
        }
        finally
        {
            File.Delete(settings);
            File.Delete(executable);
            Directory.Delete(mod);
            Directory.Delete(mods);
            Directory.Delete(user);
            Directory.Delete(main);
            Directory.Delete(fixture);
        }
    }
}
