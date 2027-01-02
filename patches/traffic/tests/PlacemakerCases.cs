using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using CS2MCP;
using Newtonsoft.Json.Linq;

internal static class PlacemakerCases
{
    /// <summary>
    /// 替身：照 Placemaker 的脾气做事。改设置会把清除开关写回存盘值，关工具要两帧，设计和建造各要几帧。每次 Pump 算一帧、100 毫秒。
    /// </summary>
    private sealed class Game : IPlacemakerHost
    {
        public bool CityReady { get; set; } = true;
        public long CityGeneration { get; set; } = 7;
        public bool Paused { get; set; } = true;
        public int RenderFrame { get; private set; }
        public double Milliseconds { get; private set; }

        internal string Use;
        /// <summary>它存盘的清除设置恒为开；静态开关 ClearExisting 平时和它一样。</summary>
        internal bool InputOnly, ClearExisting = true, Original = true;
        internal uint? Seed;
        internal bool Opened, Outline, Building, CancelSeen, Deaf, BuildFails, NeverBuilds, GhostHangs, NeedsEntrance, EntranceWorks = true;
        internal int Opening = -1, Closing = -1, PlanIn = -1, BuildIn = -1, PutBacks;
        internal int PlanFrames = 20, BuildFrames = 15, Revision = 1, Plan = -1, BuildsDone = 3, Temp;
        internal string ThrowAt, Recipe = "";
        internal PlacemakerStop Refuses;
        internal readonly PlacemakerDesign Drawn = Park();
        internal List<PlacemakerThing> City = new List<PlacemakerThing> { Thing(1, "building"), Thing(2, "tree"), Road(3, 0, 40) }, After;
        internal readonly HashSet<int> Groups = new HashSet<int> { 5 };
        internal int RemoveIn = -1;
        internal readonly Dictionary<BridgeRequest, List<BridgeResponse>> Replies = new Dictionary<BridgeRequest, List<BridgeResponse>>();
        /// <summary>开工几帧后落地：这时 After 生效、组已登记。之后再停，组由它自己慢慢撤，清掉的不补。</summary>
        internal int ApplyIn = -1, UndoIn = -1;
        internal string Name = "green";
        /// <summary>撤组后只摘标签、留在现场的节点数；Tagged 是组没了还带着标签的件数。</summary>
        internal int Nodes, Tagged;
        /// <summary>它的撤销历史里还有没有带着边界的一步。</summary>
        internal bool History;
        /// <summary>要保留现有树木时，从画好边界到建完的每一帧清除开关都得关着。</summary>
        internal bool Exposed;
        /// <summary>市长自己接着用了面板，画了别的边界。</summary>
        internal bool PlayerDrew;
        internal int LastGroup = 7;

        private void Act(string step)
        {
            if (ThrowAt != null && ThrowAt.Split(' ').Contains(step)) throw new InvalidOperationException("boom in " + step);
        }

        internal void Frame()
        {
            RenderFrame++;
            Milliseconds += 100;
            if (Opening >= 0 && Opening-- == 0) Opened = true;
            if (Closing >= 0 && Closing-- == 0) Opened = false;
            if (PlanIn >= 0 && PlanIn-- == 0) Plan = Revision;
            if (Building)
            {
                Exposed |= ClearExisting;
                if (ApplyIn >= 0 && ApplyIn-- == 0)
                {
                    City = After ?? City;
                    Groups.Add(7);
                    UndoIn = 40;
                }
                if (!NeverBuilds && BuildIn-- == 0)
                {
                    // 没建成时它回到自己的面板，边界还在。
                    Building = false;
                    if (!BuildFails)
                    {
                        Outline = false;
                        Recipe = "";
                        BuildsDone++;
                        Groups.Add(7);
                        if (After != null) City = After;
                        Closing = 2;
                    }
                }
                // 市长随时可能在面板里改个设置，它就会把存盘值写回静态开关。
                ClearExisting = true;
            }
            else if (UndoIn >= 0 && UndoIn-- == 0) Groups.Remove(7);
            if (RemoveIn >= 0 && RemoveIn-- == 0) Groups.Remove(5);
        }

        public string InUse() => Use;

        public PlacemakerView View()
        {
            Act("View");
            return new PlacemakerView
            {
                Active = Opened && !Building, WasRunning = Opened, AssetsReady = true, Building = Building, HasPlan = Plan >= 0, Planning = Outline && Plan != Revision && !NeedsEntrance,
                PlanStale = Plan >= 0 && Plan != Revision, PlanRevision = Plan, InputRevision = Revision, GhostShown = Plan == Revision, GhostPending = GhostHangs, HasSelection = Outline,
                DefaultTool = !Opened && !Building, BuildsDone = BuildsDone, LastGroup = LastGroup, Primary = NeedsEntrance ? "placeMarkers" : "build",
            };
        }

        public void Open()
        {
            Original = ClearExisting;
            InputOnly = true;
            Opening = 2;
            Act("Open");
        }

        public void Hold(bool keepExisting)
        {
            InputOnly = true;
            if (keepExisting) ClearExisting = false;
        }

        public void KeepClearingOff() => ClearExisting = false;
        public bool ClearingOff => !ClearExisting;
        public bool PlayerMovedOn(PlacemakerDesign design) => PlayerDrew;
        public bool IsDesign(int group, PlacemakerDesign design) => group == 7 && design == Drawn;
        public PlacemakerStop Reset() => null;

        public PlacemakerStop Design(PlacemakerRequest request)
        {
            Seed = request.Seed;
            Recipe = request.Recipe;
            ClearExisting = true;
            Act("Design");
            if (Refuses != null) return Refuses;
            Outline = History = true;
            PlanIn = NeedsEntrance ? -1 : PlanFrames;
            return null;
        }

        public bool AddEntrance()
        {
            if (!EntranceWorks) return false;
            NeedsEntrance = false;
            Revision++;
            PlanIn = PlanFrames;
            return true;
        }

        public PlacemakerDesign Read(PlacemakerRequest request)
        {
            Act("Read");
            Drawn.Recipe = Recipe;
            Drawn.PlanRevision = Plan;
            return Drawn;
        }

        public List<PlacemakerThing> Survey(PlacemakerDesign design) => City;

        public void Build()
        {
            Building = true;
            BuildIn = BuildFrames;
            Act("Build");
        }

        public string BuildFailure() => "Placemaker.Build.Interrupted";

        public void CancelBuild()
        {
            Act("Cancel");
            CancelSeen = true;
            if (Deaf) return;
            NeverBuilds = false;
            BuildFails = true;
            BuildIn = Math.Min(BuildIn, 3);
        }

        public Dictionary<string, object> DescribeBuilt(int group, string name) => new Dictionary<string, object> { ["present"] = Groups.Contains(group), ["name"] = name };

        public void PutBack(bool close)
        {
            PutBacks++;
            History |= Outline;
            Outline = false;
            Plan = -1;
            PlanIn = -1;
            ClearExisting = true;
            Recipe = "";
            if (Opened && close) Closing = 2;
            Act("PutBack");
        }

        public void ForgetHistory() => History = Outline;
        public void ForceDefaultTool() => Opened = false;

        public void RestoreSwitches(bool clearing)
        {
            InputOnly = false;
            Seed = null;
            ClearExisting = clearing && Original;
        }

        public string SwitchesLeft() => InputOnly || Seed != null || ClearExisting != Original ? "left on" : null;
        public int TempLeft() => Temp;
        public string GroupName(int group) => Groups.Contains(group) ? Name : null;

        public bool StartRemoval(int group)
        {
            if (RemoveIn != -2) RemoveIn = 10;
            return true;
        }

        public (bool group, int tagged) RemovalLeft(int group) => Groups.Contains(group) ? (true, 4) : (false, Tagged);
        public List<object> LeftBehind() => Enumerable.Range(0, Nodes).Select(i => Thing(50 + i, "node").Describe()).ToList();
        public List<int> AllGroups() => Groups.ToList();
        public List<PlacemakerThing> Inside(PlacemakerDesign design) => City.Where(t => t.Kind is "tree" or "prop").ToList();

        public bool StillBuilding()
        {
            Act("Building");
            return Building;
        }

        public void Reply(BridgeRequest request, BridgeResponse response)
        {
            if (!Replies.TryGetValue(request, out List<BridgeResponse> sent)) Replies[request] = sent = new List<BridgeResponse>();
            sent.Add(response);
        }
    }

    private static PlacemakerDesign Park() => new PlacemakerDesign
    {
        Recipe = "park", Preset = "formal", Ring = new[] { (0f, 0f), (40f, 0f), (40f, 25f), (0f, 25f) }, Area = 1000, RequestedArea = 1000, Objects = 12, Trees = 4, Nets = 2, PrimaryKind = "build", PrimaryEnabled = true,
    };

    private static PlacemakerThing Thing(int index, string kind) => new PlacemakerThing { Index = index, Version = 1, Kind = kind, Prefab = kind + "01", X = index, Z = 5 };
    private static PlacemakerThing Road(int index, float from, float to)
        => new PlacemakerThing { Index = index, Version = 1, Kind = "road", Prefab = "Small Road", X = (from + to) / 2, Z = -8, Line = new[] { (from, -8f), ((from + to) / 2, -8f), (to, -8f) } };

    private const string Good = "{\"id\":\"isle\",\"recipe\":\"park\",\"preset\":\"formal\",\"polygon\":[[0,0],[40,0],[40,25],[0,25]]}";

    private static JObject Body(BridgeResponse response) => JObject.Parse(Encoding.UTF8.GetString(response.Body));

    /// <summary>一局：一个状态机、一个替身，和发请求、推帧的办法。</summary>
    private sealed class Play
    {
        internal readonly Game Game = new Game();
        internal readonly PlacemakerJobs Jobs = new PlacemakerJobs();
        internal BridgeRequest Last;

        private BridgeRequest Ask() => Last = new BridgeRequest { TerrainCityGeneration = 7 };

        internal BridgeResponse Preview(string body = Good, string refusal = null)
        {
            PlacemakerRequest asked = PlacemakerRequest.Parse(PlacemakerRequest.PreviewPath, body, out string problem);
            if (problem != null) throw new Exception(problem);
            return Jobs.Submit(asked, refusal, Ask(), Game);
        }

        internal BridgeResponse Confirm(string job, string fingerprint) => Jobs.Confirm(new PlacemakerRequest { Job = job, Fingerprint = fingerprint }, Ask(), Game);
        internal BridgeResponse Cancel(string job) => Jobs.Cancel(new PlacemakerRequest { Job = job }, Ask(), Game);
        internal BridgeResponse Remove(int group, string name = "green") => Jobs.SubmitRemoval(new PlacemakerRequest { Group = group, Name = name }, Ask(), Game);

        internal void Run(int frames = 400, Func<bool> until = null)
        {
            for (int i = 0; i < frames && (until == null || !until()); i++)
            {
                Game.Frame();
                Jobs.Pump(Game);
            }
        }

        internal BridgeResponse Answer(BridgeRequest request = null) => Game.Replies.TryGetValue(request ?? Last, out List<BridgeResponse> sent) ? sent.Single() : null;

        /// <summary>推到停在预览，返回预览回执。</summary>
        internal JObject Previewed(string body = Good)
        {
            if (Preview(body) != null) throw new Exception("the preview did not start");
            BridgeRequest asked = Last;
            Run(until: () => Game.Replies.ContainsKey(asked));
            return Body(Answer(asked));
        }

        internal JObject Status => JObject.FromObject(Jobs.DescribeJob(Game));
        internal JObject Guard => Jobs.DescribeGuard(Game) is object guard ? JObject.FromObject(guard) : null;

        internal void Settled(Action<bool, string> check, string name, int requests)
        {
            check(!Jobs.Active && !Game.InputOnly && Game.Seed == null && Game.ClearExisting == Game.Original, $"placemaker: {name}: every switch is back");
            check(!Game.Opened && !Game.Building && !Game.Outline && !Game.History, $"placemaker: {name}: the default tool is back, and no outline is left on screen or behind its undo");
            check(Game.Replies.Count == requests && Game.Replies.Values.All(sent => sent.Count == 1), $"placemaker: {name}: each request was answered exactly once");
        }
    }

    internal static void Run(Action<bool, string> check)
    {
        Bodies(check);
        Gate(check);
        Losses(check);
        Values(check);
        BuildsAndRemoves(check);
        Endings(check);
        Refusals(check);
    }

    private static void Bodies(Action<bool, string> check)
    {
        PlacemakerRequest Read(string path, string body, out string problem) => PlacemakerRequest.Parse(path, body, out problem);
        string more = Good.TrimEnd('}') + ",\"values\":{\"furniture\":2.5,\"treeSpecies\":[\"CherryBlossom01\"],\"lamps\":true,\"when\":\"2027-01-02T00:00:00\"},\"features\":{\"playground\":false},\"seed\":4294967295,\"allowClear\":true}";
        PlacemakerRequest full = Read(PlacemakerRequest.PreviewPath, more, out string problem);
        check(problem == null && full.Values.Count == 4 && full.Values[3].Value.ToString() == "2027-01-02T00:00:00" && full.Features.Single().Key == "playground" && !full.Features.Single().Value
            && full.Seed == uint.MaxValue && full.AllowClear && !full.AllowTerraform, "placemaker body: values, features, seed and flags are read as given");
        check(Read(PlacemakerRequest.PreviewPath, Good, out problem).Seed == 1 && problem == null, "placemaker body: everything but id, recipe and outline may be left out");

        string Polygon(string points) => Good.Replace("[[0,0],[40,0],[40,25],[0,25]]", points);
        string ring = string.Join(",", Enumerable.Range(0, 65).Select(i => FormattableString.Invariant($"[{100 * Math.Cos(i * Math.PI * 2 / 65)},{100 * Math.Sin(i * Math.PI * 2 / 65)}]")));
        var refused = new Dictionary<string, string>
        {
            ["an unknown field"] = more.Replace("\"seed\"", "\"dryRun\":true,\"seed\""),
            ["a repeated key"] = Good.Insert(1, "\"id\":\"x\","),
            ["no recipe"] = Good.Replace("\"recipe\":\"park\",", ""),
            ["two points"] = Polygon("[[0,0],[40,0]]"),
            ["65 points"] = Polygon("[" + ring + "]"),
            ["a crossing outline"] = Polygon("[[0,0],[40,25],[40,0],[0,25]]"),
            ["the first point repeated"] = Polygon("[[0,0],[40,0],[40,25],[0,25],[0,0]]"),
            ["an outline under 60 m2"] = Polygon("[[0,0],[7,0],[7,8],[0,8]]"),
            ["an outline over 60000 m2"] = Polygon("[[0,0],[250,0],[250,241],[0,241]]"),
            ["a point off the map"] = Polygon("[[7100,0],[7200,0],[7200,25],[7100,25]]"),
            ["a flag given as text"] = Good.TrimEnd('}') + ",\"allowClear\":\"true\"}",
            ["a feature that is not true or false"] = Good.TrimEnd('}') + ",\"features\":{\"playground\":null}}",
            ["a value that is an object"] = Good.TrimEnd('}') + ",\"values\":{\"furniture\":{}}}",
            ["a negative seed"] = Good.TrimEnd('}') + ",\"seed\":-1}",
        };
        foreach (KeyValuePair<string, string> item in refused)
        {
            Read(PlacemakerRequest.PreviewPath, item.Value, out problem);
            check(!string.IsNullOrEmpty(problem), "placemaker body: refuses " + item.Key);
        }
        check(Read(PlacemakerRequest.ConfirmPath, "{\"job\":\"j\",\"fingerprint\":\"f\"}", out problem).Fingerprint == "f" && problem == null, "placemaker body: confirm names the job and the fingerprint");
        foreach ((string path, string body) in new[]
        {
            (PlacemakerRequest.ConfirmPath, "{\"job\":\"j\"}"), (PlacemakerRequest.CancelPath, "{}"), (PlacemakerRequest.CancelPath, "{\"job\":\"j\",\"fingerprint\":\"f\"}"),
            (PlacemakerRequest.RemovePath, "{\"group\":0,\"name\":\"a\"}"), (PlacemakerRequest.RemovePath, "{\"group\":\"5\",\"name\":\"a\"}"), (PlacemakerRequest.RemovePath, "{\"group\":99999999999,\"name\":\"a\"}"),
            (PlacemakerRequest.RemovePath, "{\"group\":5}"), (PlacemakerRequest.RemovePath, "{\"group\":5,\"name\":\" \"}"),
        })
        {
            Read(path, body, out problem);
            check(!string.IsNullOrEmpty(problem), $"placemaker body: {path} refuses {body}");
        }
        foreach (string path in new[] { PlacemakerRequest.PreviewPath, PlacemakerRequest.ConfirmPath, PlacemakerRequest.CancelPath, PlacemakerRequest.RemovePath })
        {
            BuildBatchRequest.Parse("{\"job\":\"j\",\"expectFrame\":1,\"items\":[{\"id\":\"a\",\"route\":\"" + path + "\",\"body\":{}}]}", false, _ => false, out problem);
            check(problem != null && problem.Contains("cannot run in a batch"), "placemaker: a build batch does not take " + path);
        }
        bool Counts(string path) => SessionRules.CountsAsEdit(new SessionRules.EditFacts { Path = path, Mutating = true, HandedToGame = true });
        check(!Counts(PlacemakerRequest.PreviewPath) && !Counts(PlacemakerRequest.CancelPath) && Counts(PlacemakerRequest.ConfirmPath) && Counts(PlacemakerRequest.RemovePath),
            "placemaker: building and removing count as edits, previewing and cancelling do not");
    }

    private static void Gate(Action<bool, string> check)
    {
        string Codes(Action<PlacemakerDesign> change, bool allowClear = false)
        {
            PlacemakerDesign design = Park();
            change(design);
            return string.Join(",", PlacemakerRules.Gate(design, allowClear).Select(row => (string)JObject.FromObject(row)["code"]));
        }
        check(Codes(d => { }) == "", "placemaker gate: a plain park passes");
        check(Codes(d => { d.Paint = 9; d.Permanent.Add(new PlacemakerNote { Key = PlacemakerRules.PermanentPaint }); }) == "", "placemaker gate: ground paint alone is reported, not refused");
        check(Codes(d => d.Terraform = 1) == "TERRAFORM" && Codes(d => d.Water = 1) == "TERRAFORM" && Codes(d => d.WaterSources = 1) == "TERRAFORM"
            && Codes(d => d.Permanent.Add(new PlacemakerNote { Key = "Placemaker.Permanent.Terraform" })) == "TERRAFORM", "placemaker gate: ground shaping, pools, water sources and declared permanence are refused");
        check(Codes(d => d.Zoning = 1) == "ZONING" && Codes(d => d.ZoneQuads = 1) == "ZONING" && Codes(d => d.RemoveNets = 1) == "REMOVES_NETS" && Codes(d => d.Buildings = 1) == "PLACES_BUILDINGS"
            && Codes(d => d.VehicleNets = 1) == "VEHICLE_LANES" && Codes(d => d.Crosswalks = 1) == "CROSSWALKS", "placemaker gate: zoning, removed roads, buildings, lanes and crossings are refused");
        check(Codes(d => d.WillClear.Add(Thing(2, "tree"))) == "WOULD_CLEAR" && Codes(d => d.WillClearReported = 1) == "WOULD_CLEAR" && Codes(d => { d.WillClear.Add(Thing(2, "tree")); d.WillClearReported = 1; d.Ghost = true; }, true) == "",
            "placemaker gate: clearing needs allowClear, also when only its own count says so");
        check(Codes(d => { }, true) == "CLEAR_LIST_INCOMPLETE" && Codes(d => { d.WillClear.Add(Thing(2, "tree")); d.WillClearReported = 2; d.Ghost = true; }, true) == "CLEAR_LIST_INCOMPLETE",
            "placemaker gate: nothing is cleared while the list of what would go is not complete");
        PlacemakerDesign painted = Park();
        check(PlacemakerRules.Permanent(painted).Count == 0, "placemaker permanent: a design without paint has none");
        painted.Paint = 3;
        string Effects() => string.Join("|", PlacemakerRules.Permanent(painted).Select(row => JObject.FromObject(row)).Select(row => (string)row["key"] + ":" + row["effect"]));
        string undeclared = Effects();
        painted.Permanent.Add(new PlacemakerNote { Key = PlacemakerRules.PermanentPaint });
        check(undeclared.StartsWith(PlacemakerRules.PermanentPaint) && undeclared.Contains("removing the group") && Effects() == undeclared,
            "placemaker permanent: ground paint is listed once, declared or not, with what removing the group does to it");
        (float x, float z)[] bent = { (0, 0), (40, 0), (40, 40), (20, 10), (0, 40) };
        check(DecorGeometry.Contains(bent, 5, 5) && DecorGeometry.Contains(bent, 36, 30) && !DecorGeometry.Contains(bent, 20, 30) && !DecorGeometry.Contains(bent, 41, 5),
            "placemaker inside: a point in the notch of an outline is not inside it");
        PlacemakerDesign full = Park();
        full.Inside = Enumerable.Range(0, 501).Select(i => Thing(i, "tree")).Append(Thing(900, "prop")).ToList();
        JObject inside = JObject.FromObject(PlacemakerRules.DescribeInside(full));
        check(((JArray)inside["trees"]).Count == 500 && ((JArray)inside["props"]).Count == 1 && (int)inside["count"] == 502 && (bool)inside["truncated"], "placemaker inside: a long list says it was cut and still counts everything");
        check(Codes(d => d.Errors.Add(new PlacemakerNote { Key = "x" })) == "DESIGN_ERRORS" && Codes(d => d.PrimaryEnabled = false) == "NOT_BUILDABLE" && Codes(d => d.PrimaryKind = "finishEdit") == "NOT_BUILDABLE",
            "placemaker gate: its own errors and its own refusal stand");

        string Recipe(string id, string group, bool hidden = false, bool loose = false, bool roads = false) => PlacemakerRules.RecipeRefusal(id, group, hidden, loose, roads);
        check(Recipe("park", "parks") == null && Recipe("plaza", "squares") == null, "placemaker types: parks and squares are open");
        check(new[] { "zoning", "roads", "intersections", "buildings", "housing", "commercial", "parking" }.All(group => Recipe("x", group) != null)
            && Recipe("restArea", "transport") != null && Recipe("x", "parks", loose: true) != null && Recipe("x", "parks", hidden: true) != null && Recipe("x", "parks", roads: true) != null,
            "placemaker types: zoning, roads, junctions, buildings, shops, car parks, loose, hidden and road-picking types are closed");

        PlacemakerDesign same = Park(), moved = Park(), cleared = Park();
        same.PlanRevision = 99;
        moved.Layout.Add("object Tree|Oak|100,200,0");
        cleared.WillClear.Add(Thing(2, "tree"));
        check(Park().Fingerprint() == same.Fingerprint() && new[] { Park(), moved, cleared }.Select(d => d.Fingerprint()).Distinct().Count() == 3,
            "placemaker fingerprint: the same design gives the same value in another session, a moved piece or another cleared tree does not");

        foreach (string path in new[] { "/build/place", "/build/preview/place", "/build/batch", "/build/grid", "/game/save", "/game/load", "/game/new", "/sim/control", "/sim/run", "/build/terraform", "/build/decor/batch", "/city/fees/set" })
        {
            check(PlacemakerRules.BlocksRoute(path, true), "placemaker: an open job blocks " + path);
        }
        foreach (string path in new[] { "/camera/set", PlacemakerRequest.ConfirmPath, PlacemakerRequest.CancelPath }) check(!PlacemakerRules.BlocksRoute(path, true), "placemaker: an open job lets through " + path);
        check(!PlacemakerRules.BlocksRoute("/screenshot", false) && !PlacemakerRules.BlocksRoute("/city/decor", false), "placemaker: an open job lets every read through");
    }

    private static void Losses(Action<bool, string> check)
    {
        string Compare(PlacemakerThing[] after, params PlacemakerThing[] willClear)
        {
            var result = PlacemakerRules.Compare(new[] { Thing(1, "building"), Thing(2, "tree"), Road(3, 0, 40) }, after, willClear);
            string Ids(List<PlacemakerThing> things) => string.Join("+", things.Select(t => t.Index));
            return Ids(result.Lost) + "/" + Ids(result.Rebuilt) + "/" + Ids(result.NewlyHidden);
        }
        PlacemakerThing hidden = Thing(2, "tree");
        hidden.Hidden = true;
        check(Compare(new[] { Thing(1, "building"), Thing(2, "tree"), Road(3, 0, 40), Thing(9, "prop") }) == "//", "placemaker losses: new things are not losses");
        check(Compare(new[] { Thing(2, "tree"), Road(3, 0, 40) }) == "1//", "placemaker losses: a missing building is reported");
        check(Compare(new[] { Thing(1, "building"), Road(3, 0, 40) }, Thing(2, "tree")) == "//", "placemaker losses: a tree announced in willClear is not a surprise");
        check(Compare(new[] { Thing(1, "building"), hidden, Road(3, 0, 40) }) == "//2", "placemaker losses: a tree still there but hidden is listed apart");
        check(Compare(new[] { Thing(1, "building"), Thing(2, "tree"), Road(10, 0, 18), Road(11, 18, 40) }) == "/3/", "placemaker losses: a road split in two where a path joins is not lost");
        check(Compare(new[] { Thing(1, "building"), Thing(2, "tree"), Road(10, 0, 18) }) == "3//", "placemaker losses: a road missing half its length is lost");
        PlacemakerThing Path(int index, float from, float to)
        {
            PlacemakerThing path = Road(index, from, to);
            path.Kind = "member";
            return path;
        }
        check(PlacemakerRules.Compare(new[] { Path(3, 0, 40), Thing(5, "surface") }, new[] { Path(10, 0, 18), Path(11, 18, 40) }, new PlacemakerThing[0]).Lost.Single().Index == 5,
            "placemaker losses: a path of another group may be split by a new one, a surface that vanished is lost");
        check(PlacemakerRules.Compare(new[] { Thing(2, "tree") }, new[] { Thing(4, "tree") }, new[] { Thing(2, "tree"), Thing(4, "tree") }).Cleared.Single().Index == 2, "placemaker losses: of the announced things only those really gone count as cleared");
    }

    private static void Values(Action<bool, string> check)
    {
        bool Same(string asked, object got) => PlacemakerRules.SameValue(JToken.Parse(asked), got);
        check(Same("2.5", 2.5) && Same("3", 3f) && Same("true", true) && Same("\"wide\"", "wide") && Same("[\"a\",\"b\"]", new[] { "a", "b" }) && Same("\"a\"", new[] { "a" }),
            "placemaker values: a taken value is recognized whatever its stored type");
        check(!Same("250", 150.0) && !Same("\"wide\"", "mixed") && !Same("true", false) && !Same("[\"a\"]", new[] { "b" }) && !Same("1", null) && !Same("1", true),
            "placemaker values: a clamped, ignored or missing value is not");
    }

    private static void BuildsAndRemoves(Action<bool, string> check)
    {
        var play = new Play();
        JObject preview = play.Previewed();
        check(play.Answer().Status == 200 && (string)preview["verdict"] == "pass" && (string)preview["state"] == "previewed" && (bool)preview["ghost"] && play.Jobs.Active && play.Game.Opened && play.Game.InputOnly,
            "placemaker: a passing preview stays on screen");
        check(play.Jobs.StillRunning && (bool)play.Status["stillRunning"], "placemaker: an open job counts as still running");
        check((int)preview["existingInside"]["count"] == 1 && (int)preview["existingInside"]["trees"][0]["entity"]["index"] == 2 && !(bool)preview["existingInside"]["truncated"],
            "placemaker: a passing preview still lists the trees standing inside the outline");
        check(play.Game.Seed == 1 && !play.Game.ClearExisting, "placemaker: existing trees are kept and the seed is fixed while the preview is up");
        check((string)Body(play.Preview())["code"] == "PLACEMAKER_BUSY" && (string)Body(play.Remove(5))["code"] == "PLACEMAKER_BUSY", "placemaker: a second job has to wait");
        string job = (string)preview["job"], fingerprint = (string)preview["fingerprint"];
        check((string)Body(play.Confirm(job, "other"))["code"] == "FINGERPRINT_MISMATCH" && play.Game.Opened, "placemaker: a wrong fingerprint builds nothing and leaves the preview");
        check((string)Body(play.Confirm("other", fingerprint))["code"] == "PLACEMAKER_JOB_UNKNOWN", "placemaker: an unknown job builds nothing");
        play.Game.Paused = false;
        check((string)Body(play.Confirm(job, fingerprint))["code"] == "preview_requires_pause", "placemaker: confirming needs a paused city");
        play.Game.Paused = true;
        play.Game.City = new List<PlacemakerThing>(play.Game.City);
        check(play.Confirm(job, fingerprint) == null, "placemaker: a good confirm starts the build");
        play.Run();
        JObject built = Body(play.Answer());
        check(play.Answer().Status == 200 && (string)built["state"] == "built" && (int)built["group"] == 7 && (bool)built["complete"] && (bool)built["applied"] && (string)built["name"] == "isle"
            && (bool)built["cleanup"]["ok"] && !play.Game.Exposed, "placemaker: a built design reports its group, and trees stayed protected on every frame");
        play.Settled(check, "built", 2);
        check((string)Body(play.Confirm(job, fingerprint))["code"] == "PLACEMAKER_JOB_ENDED", "placemaker: confirming twice does not build twice");
        check((string)play.Status["result"]["state"] == "built" && !play.Jobs.StillRunning && !(bool)play.Status["stillRunning"], "placemaker: the result stays readable, and nothing is running any more");

        play = new Play();
        check((string)Body(play.Remove(6))["code"] == "GROUP_UNKNOWN" && (string)Body(play.Remove(5, "other"))["code"] == "GROUP_NAME_MISMATCH", "placemaker: removing checks the group and its name");
        check(play.Remove(5, "green") == null, "placemaker: a removal starts");
        play.Run(5);
        check(play.Answer() == null && play.Jobs.Active, "placemaker: a removal is not answered while members are left");
        play.Run();
        check((bool)Body(play.Answer())["removed"] && play.Game.PutBacks == 0, "placemaker: a removal is answered once everything is gone and never touches the tool");
        check((int)Body(play.Answer())["leftBehindCount"] == 0, "placemaker: a clean removal leaves nothing behind");
        play.Settled(check, "removed", 1);

        play = new Play();
        play.Game.Name = "";
        check((string)Body(play.Remove(5, "park"))["code"] == "GROUP_NAME_MISMATCH", "placemaker: a group nobody named is never the one in the ledger, whatever its type is called");

        play = new Play();
        play.Game.Nodes = 2;
        play.Remove(5);
        play.Run(40);
        built = Body(play.Answer());
        check(play.Answer().Status == 200 && (bool)built["removed"] && (int)built["leftBehindCount"] == 2 && built["leftBehind"][0]["entity"] != null,
            "placemaker: nodes another path still uses are listed as left behind and do not fail the removal");

        foreach (bool groupStays in new[] { false, true })
        {
            play = new Play();
            play.Game.RemoveIn = groupStays ? -2 : -1;
            play.Game.Tagged = 1;
            play.Remove(5);
            play.Run(700);
            built = (JObject)JObject.FromObject(play.Jobs.DescribeJob(play.Game))["result"];
            check(groupStays ? (string)built["code"] == "REMOVE_TIMEOUT" : (bool)built["removed"], "placemaker: after the time limit a removal fails only if the group itself is " + (groupStays ? "still there" : "gone"));
        }

        play = new Play();
        play.Game.After = new List<PlacemakerThing> { Thing(2, "tree"), Road(3, 0, 40) };
        preview = play.Previewed();
        play.Confirm((string)preview["job"], (string)preview["fingerprint"]);
        play.Run();
        built = Body(play.Answer());
        check((bool)built["built"] && !(bool)built["complete"] && (int)built["unexpectedLoss"][0]["entity"]["index"] == 1, "placemaker: a building that vanished makes the receipt incomplete");

        play = new Play();
        play.Game.ClearExisting = true;
        play.Game.Drawn.WillClear.Add(Thing(2, "tree"));
        play.Game.Drawn.WillClearReported = 1;
        preview = play.Previewed(Good.TrimEnd('}') + ",\"allowClear\":true}");
        check(play.Game.ClearExisting, "placemaker: allowClear leaves its own clearing switch alone");
        // 落地后才取消：树已经清掉，组还要好多帧才撤完。
        play.Game.After = new List<PlacemakerThing> { Thing(1, "building"), Road(3, 0, 40) };
        play.Game.ApplyIn = 4;
        if (play.Confirm((string)preview["job"], (string)preview["fingerprint"]) != null) throw new Exception("the confirm did not start");
        play.Run(8);
        play.Cancel((string)preview["job"]);
        play.Run(20);
        check(play.Jobs.Active && play.Answer() == null && play.Game.Groups.Contains(7) && !play.Game.Building, "placemaker: a cancelled build keeps other writes out until its half-built group is gone");
        play.Run(60);
        built = Body(play.Answer());
        check(!play.Game.Groups.Contains(7) && built["applied"].Type == JTokenType.Null && !(bool)built["built"] && (int)built["clearedCount"] == 1 && (int)built["cleared"][0]["entity"]["index"] == 2
            && (int)built["unexpectedLossCount"] == 0 && (bool)built["cleanup"]["ok"], "placemaker: a build that was not finished still says which trees it cleared, and does not claim nothing happened");
        play.Settled(check, "cancelled after it was applied", 3);

        play = new Play();
        play.Game.GhostHangs = true;
        play.Preview();
        BridgeRequest hung = play.Last;
        play.Run(600);
        JObject shown = (JObject)JObject.FromObject(play.Jobs.DescribeJob(play.Game))["preview"];
        check(play.Answer(hung).Status == 202 && !(bool)shown["ghost"] && !(bool)shown["willClearComplete"], "placemaker: a preview that never leaves the sketch says its clearing list is not complete");

        play = new Play();
        play.Game.PlanFrames = 400;
        play.Preview();
        BridgeRequest slow = play.Last;
        play.Run(300);
        check(play.Answer(slow).Status == 202 && (bool)Body(play.Answer(slow))["pending"] && play.Jobs.Active, "placemaker: a slow design is answered 202 before the connection gives up");
        play.Run(200);
        JObject status = JObject.FromObject(play.Jobs.DescribeJob(play.Game));
        check((string)status["state"] == "previewed" && (string)status["preview"]["verdict"] == "pass" && play.Game.Replies[slow].Count == 1, "placemaker: its result then shows in the status");
    }

    private static void Endings(Action<bool, string> check)
    {
        void Ends(string name, string state, string code, Action<Play> before, Action<Play, JObject> during = null, int requests = 1, bool reply = true, bool readPreview = true)
        {
            var play = new Play();
            before(play);
            JObject preview = null;
            if (readPreview) preview = play.Previewed();
            else if (play.Preview() != null) throw new Exception(name + ": did not start");
            during?.Invoke(play, preview);
            play.Run(7000, () => !play.Jobs.Active);
            play.Settled(check, name, requests);
            JObject result = (JObject)JObject.FromObject(play.Jobs.DescribeJob(play.Game))["result"];
            check((string)result["state"] == state && (string)result["code"] == code, $"placemaker: {name}: ends as {state} {code}, got {result["state"]} {result["code"]} {result["detail"]}");
            if (reply) check(JToken.DeepEquals(result["state"], Body(play.Answer())["state"]) && play.Answer().Status == (state == "cancelled" ? 200 : 409), $"placemaker: {name}: the caller is told");
        }
        void Confirm(Play play, JObject preview)
        {
            if (play.Confirm((string)preview["job"], (string)preview["fingerprint"]) != null) throw new Exception("the confirm did not start");
        }

        Ends("design timeout", "failed", "DESIGN_TIMEOUT", p => p.Game.PlanFrames = 100000, reply: false, readPreview: false);
        Ends("type refused by Placemaker", "failed", "UNKNOWN_PRESET", p => p.Game.Refuses = new PlacemakerStop("UNKNOWN_PRESET", "no such style"), readPreview: false);
        Ends("no entrance", "failed", "NEEDS_ENTRANCE", p => { p.Game.NeedsEntrance = true; p.Game.EntranceWorks = false; }, readPreview: false);
        Ends("preview left standing", "expired", "PREVIEW_EXPIRED", p => { }, reply: false);
        Ends("player closes the panel", "closed", "TOOL_CLOSED", p => { }, (p, _) => p.Game.Opened = false, reply: false);
        Ends("player presses Build", "taken_over", "BUILT_BY_PLAYER", p => { }, (p, _) => p.Game.Build(), reply: false);
        Ends("design changed before confirm", "failed", "DESIGN_CHANGED", p => { }, (p, preview) => { p.Game.Drawn.Layout.Add("object Tree|Oak|1,1,0"); Confirm(p, preview); }, 2);
        Ends("design still changing at confirm", "failed", "DESIGN_CHANGED", p => { }, (p, preview) => { p.Game.Revision++; Confirm(p, preview); }, 2);
        Ends("build failure", "failed", "BUILD_FAILED", p => p.Game.BuildFails = true, Confirm, 2);
        Ends("build that never ends", "failed", "BUILD_TIMEOUT", p => p.Game.NeverBuilds = true, Confirm, 2, reply: false);
        Ends("cancelled preview", "cancelled", "CANCELLED", p => { }, (p, preview) => p.Cancel((string)preview["job"]), 2);
        foreach (string step in new[] { "Open", "Design", "Read" }) Ends("exception in " + step, "failed", "EXCEPTION", p => p.Game.ThrowAt = step, readPreview: false);
        Ends("exception in Build", "failed", "EXCEPTION", p => p.Game.ThrowAt = "Build", Confirm, 2);

        {
            // 收尾自己出错也要把开关还原，并照实说没收拾干净。
            var play = new Play();
            JObject preview = play.Previewed();
            play.Game.ThrowAt = "PutBack";
            play.Cancel((string)preview["job"]);
            play.Run();
            play.Settled(check, "exception while putting back", 2);
            check(!(bool)Body(play.Answer())["cleanup"]["ok"] && (bool)Body(play.Answer())["cleanup"]["switchesRestored"], "placemaker: an incomplete cleanup says so");

            play = new Play();
            preview = play.Previewed();
            play.Game.ThrowAt = "View Building";
            play.Run();
            check(!play.Jobs.Active && !play.Game.InputOnly && play.Game.Seed == null && play.Game.ClearExisting && play.Game.Replies.Values.All(sent => sent.Count == 1),
                "placemaker: a tool that cannot be read at all still gets its switches back");
        }
        {
            var play = new Play();
            JObject preview = play.Previewed();
            Confirm(play, preview);
            BridgeRequest confirm = play.Last;
            play.Run(3);
            play.Cancel((string)preview["job"]);
            play.Run();
            play.Settled(check, "cancelled while building", 3);
            check(play.Game.CancelSeen && !play.Game.Exposed && play.Answer().Status == 200 && play.Answer(confirm).Status == 409 && (bool)Body(play.Answer())["built"] == false,
                "placemaker: cancelling a build stops it first, keeps trees protected until it stopped, and answers both callers");
        }
        {
            // 建造中什么都读不到：按仍在建处理，先取消，清除开关一直关着，直到看见它停下。
            var play = new Play();
            JObject preview = play.Previewed();
            Confirm(play, preview);
            play.Run(3);
            play.Game.ThrowAt = "View Building Cancel";
            play.Run(1);
            check(play.Jobs.Active && !play.Game.CancelSeen && !play.Game.ClearExisting, "placemaker: a cancel that did not get through is no reason to let go");
            play.Game.ThrowAt = "View Building";
            play.Run(1);
            check(play.Jobs.Active && play.Game.CancelSeen && !play.Game.ClearExisting, "placemaker: a build that cannot be read is cancelled first, again if need be, and its clearing stays off");
            play.Game.ThrowAt = "View";
            play.Run(30);
            check(!play.Jobs.Active && !play.Game.Exposed, "placemaker: whether it is still building is read on its own, so the job ends once that is known");
            play.Game.ThrowAt = null;
            play.Settled(check, "state unreadable while building", 2);
        }
        foreach (bool unreadable in new[] { false, true })
        {
            // 取消了也不停：30 秒后回执说清楚，别的写入放开，清除开关继续守着。
            string name = unreadable ? "build state unreadable for good" : "build that ignores the cancel";
            var play = new Play();
            JObject preview = play.Previewed();
            string job = (string)preview["job"];
            play.Game.NeverBuilds = play.Game.Deaf = true;
            Confirm(play, preview);
            play.Run(3);
            if (unreadable) play.Game.ThrowAt = "Building Cancel";
            play.Cancel(job);
            play.Run(290);
            check(play.Jobs.Active && !play.Game.ClearExisting, $"placemaker: {name}: everything waits for 30 s");
            play.Run(50);
            JObject result = (JObject)JObject.FromObject(play.Jobs.DescribeJob(play.Game))["result"], guard = JObject.FromObject(play.Jobs.DescribeGuard(play.Game));
            check(!play.Jobs.Active && !play.Game.ClearExisting && !play.Game.Exposed, $"placemaker: {name}: other writes open again but clearing stays off");
            check(!play.Game.InputOnly && play.Game.Seed == null, $"placemaker: {name}: the player gets mouse, keyboard and his own seed back");
            check(play.Jobs.StillRunning && (bool)play.Status["stillRunning"], $"placemaker: {name}: the status says it is still running");
            check(unreadable == ((string)guard["exits"]).Contains("cancelling again does not end this") && ((string)guard["exits"]).Contains("load the city again"), $"placemaker: {name}: the way out named is one that works");
            check((string)result["code"] == "PLACEMAKER_NOT_STOPPED" && (string)result["cause"] == "CANCELLED" && !(bool)result["cancelled"] && result["applied"].Type == JTokenType.Null && result["built"].Type == JTokenType.Null
                && !(bool)result["cleanup"]["ok"] && !(bool)result["cleanup"]["buildStopped"] && !(bool)result["cleanup"]["switchesRestored"] && (bool)guard["clearExistingHeldOff"] && (string)guard["job"] == job
                && unreadable == (guard["problem"].Type != JTokenType.Null), $"placemaker: {name}: the receipt and the status both say so");
            play.Run(500);
            check(!play.Game.ClearExisting && !play.Game.Exposed && play.Jobs.DescribeGuard(play.Game) != null, $"placemaker: {name}: the guard does not tire");
            check((string)Body(play.Preview())["code"] == "PLACEMAKER_NOT_STOPPED" && (string)Body(play.Remove(5))["code"] == "PLACEMAKER_NOT_STOPPED", $"placemaker: {name}: no new Placemaker job meanwhile");
            play.Game.ThrowAt = null;
            play.Game.Deaf = false;
            check((bool)Body(play.Cancel(job))["cancelSentAgain"], $"placemaker: {name}: cancelling again is passed on");
            play.Run(20);
            result = (JObject)JObject.FromObject(play.Jobs.DescribeJob(play.Game))["result"];
            check(play.Jobs.DescribeGuard(play.Game) == null && (bool)result["cleanup"]["ok"] && (string)result["code"] == "CANCELLED" && !(bool)result["built"] && result["applied"].Type == JTokenType.Null && !play.Jobs.StillRunning,
                $"placemaker: {name}: once it stops the receipt is brought up to date");
            play.Settled(check, name, 3);
            check(play.Preview() == null, $"placemaker: {name}: the next job can start");
        }
        Guarded(check);
        PlayerBuilds(check);
        foreach (bool stopping in new[] { false, true })
        {
            // 守着的时候换城或停桥。停桥时还取消不了，就把清除开关留在关着。
            var play = new Play();
            JObject preview = play.Previewed();
            Confirm(play, preview);
            play.Game.NeverBuilds = play.Game.Deaf = true;
            play.Run(3);
            play.Game.ThrowAt = "View Building Cancel";
            play.Run(400);
            if (play.Jobs.DescribeGuard(play.Game) == null) throw new Exception("the guard did not start");
            play.Jobs.Interrupt(play.Game, "left", stopping);
            check(play.Jobs.DescribeGuard(play.Game) == null && !play.Game.InputOnly && play.Game.ClearExisting != stopping && play.Game.Replies.Values.All(sent => sent.Count == 1),
                "placemaker: a guarded build ends with the " + (stopping ? "bridge; what could not be cancelled is left unable to clear" : "city"));
        }
        {
            // 换城：马上还原开关并回执；旧边界等新城就绪后清，清完才能开始下一件。
            var play = new Play();
            play.Game.PlanFrames = 100000;
            play.Game.ClearExisting = false;
            play.Preview();
            play.Run(20);
            play.Game.CityReady = false;
            play.Game.CityGeneration = 8;
            play.Run(1);
            check(!play.Jobs.Active && !play.Game.InputOnly && play.Game.Seed == null && !play.Game.ClearExisting && play.Game.PutBacks == 0 && (string)Body(play.Answer())["state"] == "interrupted",
                "placemaker: another city: switches are back at once and the tool is left alone while it loads");
            play.Run(50);
            check(play.Game.PutBacks == 0 && play.Game.Outline, "placemaker: another city: nothing is touched before it is ready");
            play.Game.CityReady = true;
            var request = new BridgeRequest { TerrainCityGeneration = 8 };
            PlacemakerRequest asked = PlacemakerRequest.Parse(PlacemakerRequest.PreviewPath, Good, out _);
            check((string)Body(play.Jobs.Submit(asked, null, request, play.Game))["code"] == "PLACEMAKER_IN_USE", "placemaker: another city: no new job before the old outline is gone");
            play.Run(20);
            play.Settled(check, "another city", 1);
            check(play.Jobs.Submit(asked, null, request, play.Game) == null, "placemaker: another city: the next job starts clean");
        }
        {
            var play = new Play();
            JObject preview = play.Previewed();
            Confirm(play, preview);
            play.Run(3);
            play.Jobs.Interrupt(play.Game, "the bridge stopped", true);
            check(!play.Jobs.Active && !play.Game.InputOnly && play.Game.ClearExisting && play.Game.CancelSeen && !play.Game.History && Body(play.Answer())["applied"].Type == JTokenType.Null,
                "placemaker: a stopping bridge cancels the build, puts everything back at once and does not claim to know the outcome");
        }
    }

    /// <summary>取消不掉又读不到、桥守着的时候，市长和别的施工照常做自己的事。</summary>
    private static void Guarded(Action<bool, string> check)
    {
        Play Guarding(Action<Play> before = null, string body = Good)
        {
            var play = new Play();
            before?.Invoke(play);
            JObject preview = play.Previewed(body);
            if (play.Confirm((string)preview["job"], (string)preview["fingerprint"]) != null) throw new Exception("the confirm did not start");
            play.Game.NeverBuilds = play.Game.Deaf = true;
            play.Run(3);
            play.Cancel((string)preview["job"]);
            play.Run(20);
            play.Game.ThrowAt = "View Building Cancel";
            play.Run(300);
            if (play.Guard == null) throw new Exception("the guard did not start");
            return play;
        }
        foreach (bool drew in new[] { true, false })
        {
            // 其实早停了，只是读不到；市长打开面板，也许还画了新边界。
            Play play = Guarding();
            play.Game.Building = false;
            play.Game.Opened = true;
            play.Game.Outline = play.Game.History = true;
            play.Game.PlayerDrew = drew;
            play.Run(50);
            play.Game.ThrowAt = null;
            play.Run(200);
            JObject result = (JObject)play.Status["result"];
            string name = "placemaker: a guard that ends while the player " + (drew ? "draws" : "only opened the panel");
            check(play.Guard == null && play.Game.Opened && !play.Game.InputOnly && play.Game.ClearExisting, name + ": leaves the panel open and gives the switches back");
            check(play.Game.Outline == drew && play.Game.History == drew && (bool)result["cleanup"]["leftToPlayer"] == drew && (bool)result["cleanup"]["ok"], name + ": " + (drew ? "his outline stays" : "takes its own outline away"));
        }
        {
            // 看得见它停下，面板是它自己回来的：照常关掉。
            Play play = Guarding();
            play.Game.ThrowAt = null;
            play.Run(5);
            play.Game.Deaf = false;
            play.Game.CancelBuild();
            play.Run(50);
            check(play.Guard == null && !play.Game.Opened && !play.Game.Outline && !play.Game.History, "placemaker: a guard that saw the build stop closes the panel Placemaker came back to");
        }
        foreach (bool ours in new[] { true, false })
        {
            // 读不到的时候这件落了地（或没成），市长接着又自己建了一组，正在建第二组。
            Play play = Guarding();
            play.Game.Groups.Add(8);
            if (ours) play.Game.Groups.Add(7);
            play.Game.BuildsDone += ours ? 2 : 1;
            play.Game.LastGroup = 8;
            play.Game.CancelSeen = false;
            play.Game.ThrowAt = null;
            play.Run(5);
            JObject result = (JObject)play.Status["result"];
            check(play.Guard == null && play.Game.Building && !play.Game.CancelSeen && play.Game.ClearExisting, "placemaker: a build the player started after the guarded one ended is neither waited for nor cancelled");
            check(ours ? (int)result["group"] == 7 && (bool)result["applied"] && (string)result["name"] == "isle" : result["group"].Type == JTokenType.Null && result["applied"].Type == JTokenType.Null && result["name"] == null,
                "placemaker: a group the player built meanwhile is not taken for the job's " + (ours ? "own" : "own, nor renamed"));
        }
        {
            // 放开以前清掉的树算这件的；守着时别人拆的楼不算。
            Play play = Guarding(p =>
            {
                p.Game.Drawn.WillClear.Add(Thing(2, "tree"));
                p.Game.Drawn.WillClearReported = 1;
                p.Game.After = new List<PlacemakerThing> { Thing(1, "building"), Road(3, 0, 40) };
                p.Game.ApplyIn = 1;
            }, Good.TrimEnd('}') + ",\"allowClear\":true}");
            JObject released = (JObject)play.Status["result"];
            check((int)released["unexpectedLossCount"] == 0 && (int)released["clearedCount"] == 1 && released["comparisonSkipped"] == null, "placemaker: until other writes open the comparison is the job's own");
            play.Game.City = new List<PlacemakerThing> { Road(3, 0, 40) };
            play.Game.ThrowAt = null;
            play.Game.Building = false;
            play.Run(100);
            JObject result = (JObject)play.Status["result"];
            check(play.Guard == null && (bool)result["comparisonSkipped"] && result["unexpectedLoss"] == null && result["applied"].Type == JTokenType.Null && !(bool)result["built"] && !(bool)result["complete"],
                "placemaker: what others demolished while the bridge was guarding is not this job's loss");
            check((int)result["clearedCount"] == 1 && (int)result["cleared"][0]["entity"]["index"] == 2, "placemaker: what it had cleared by then is still listed");
        }
    }

    /// <summary>市长自己点的建造：只等，不取消，也不先放开别的写入。</summary>
    private static void PlayerBuilds(Action<bool, string> check)
    {
        foreach (bool allowClear in new[] { false, true })
        {
            string name = "placemaker: a build the player pressed" + (allowClear ? " with clearing allowed" : "");
            string body = allowClear ? Good.TrimEnd('}') + ",\"allowClear\":true}" : Good;
            void Clears(Play p)
            {
                if (!allowClear) return;
                p.Game.Drawn.WillClear.Add(Thing(2, "tree"));
                p.Game.Drawn.WillClearReported = 1;
            }
            var play = new Play();
            Clears(play);
            string job = (string)play.Previewed(body)["job"];
            play.Game.NeverBuilds = true;
            play.Game.Build();
            play.Run(5000);
            check(play.Jobs.Active && play.Guard == null && !play.Game.CancelSeen && (string)play.Status["state"] == "player_building" && (bool)play.Status["stillRunning"] && play.Status["result"].Type == JTokenType.Null,
                name + ": is waited for however long it takes, with a state of its own");
            check(play.Game.ClearExisting == allowClear, name + ": clears only what was agreed");
            BridgeResponse refused = play.Cancel(job);
            check(refused.Status == 409 && (string)Body(refused)["code"] == "PLACEMAKER_PLAYER_BUILDING" && (bool)Body(refused)["stillRunning"] && !play.Game.CancelSeen && play.Jobs.Active, name + ": is not cancelled through the bridge");
            play.Game.NeverBuilds = false;
            play.Game.BuildIn = 3;
            play.Run(50);
            JObject result = (JObject)play.Status["result"];
            check(!play.Jobs.Active && !play.Jobs.StillRunning && (string)result["code"] == "BUILT_BY_PLAYER" && (bool)result["applied"] && (int)result["group"] == 7 && result["name"].Type == JTokenType.Null, name + ": ends as his, with his group");

            // 一直读不到他建没建完：不能永远挡着，但也不取消。
            play = new Play();
            Clears(play);
            job = (string)play.Previewed(body)["job"];
            play.Game.NeverBuilds = true;
            play.Game.Build();
            play.Run(50);
            play.Game.ThrowAt = "View Building";
            play.Run(290);
            check(play.Jobs.Active, name + ": unreadable: other writes wait for 30 s");
            play.Run(20);
            result = (JObject)play.Status["result"];
            check(!play.Jobs.Active && play.Jobs.StillRunning && (string)result["code"] == "PLACEMAKER_PLAYER_BUILDING" && (string)result["cause"] == "BUILT_BY_PLAYER" && (string)play.Guard["code"] == "PLACEMAKER_PLAYER_BUILDING",
                name + ": unreadable: is not called a build that will not stop");
            check((bool)play.Guard["clearExistingHeldOff"] == !allowClear && play.Game.ClearExisting == allowClear, name + ": unreadable: the guard says whether it really holds clearing off");
            check((string)Body(play.Cancel(job))["code"] == "PLACEMAKER_PLAYER_BUILDING" && !play.Game.CancelSeen, name + ": unreadable: cancelling still does not touch it");
        }
        foreach (bool confirm in new[] { false, true })
        {
            // 市长刚点了建造，桥还没轮到看，cancel 或 confirm 就到了。
            var play = new Play();
            JObject preview = play.Previewed();
            play.Game.Build();
            BridgeResponse said = confirm ? play.Confirm((string)preview["job"], (string)preview["fingerprint"]) : play.Cancel((string)preview["job"]);
            check(confirm ? said == null : (string)Body(said)["code"] == "PLACEMAKER_PLAYER_BUILDING", "placemaker: a " + (confirm ? "confirm" : "cancel") + " that crosses the player's Build is not taken for the bridge's own build");
            play.Run(60);
            check(!play.Game.CancelSeen && (string)play.Status["result"]["code"] == "BUILT_BY_PLAYER" && (bool)play.Status["result"]["applied"], "placemaker: the build that crossed a " + (confirm ? "confirm" : "cancel") + " is finished as his");
        }
        {
            // 预览正在取消、收尾读不到的那一帧他点了建造：已经收下的取消也不算数。
            var play = new Play();
            JObject preview = play.Previewed();
            play.Game.ThrowAt = "Building";
            if (play.Cancel((string)preview["job"]) != null) throw new Exception("the cancel did not start");
            play.Game.ThrowAt = null;
            play.Game.Build();
            play.Run(60);
            check(!play.Game.CancelSeen && play.Answer().Status == 409 && (string)Body(play.Answer())["code"] == "BUILT_BY_PLAYER", "placemaker: a cancel the player's Build overtook is not reported as done");
        }
    }

    private static void Refusals(Action<bool, string> check)
    {
        void Refuses(string name, string code, Action<Play> before, string body = Good, string refusal = null)
        {
            var play = new Play();
            before(play);
            BridgeResponse response = play.Preview(body, refusal);
            JObject said = Body(response);
            string got = (string)said["code"] ?? (string)said["refusals"][0]["code"];
            check(got == code && !(bool)said["applied"] && !play.Jobs.Active && play.Game.Opening < 0 && !play.Game.InputOnly && (response.Status == 409 || (string)said["verdict"] == "refused"),
                $"placemaker: {name} is refused as {code} without opening anything, got {got}");
        }
        Refuses("a player at work", "PLACEMAKER_IN_USE", p => p.Game.Use = "the player has the Placemaker panel open");
        Refuses("a running city", "preview_requires_pause", p => p.Game.Paused = false);
        Refuses("a loading city", "CITY_NOT_READY", p => p.Game.CityReady = false);
        Refuses("a request queued for the previous city", "CITY_NOT_READY", p => p.Game.CityGeneration = 8);
        Refuses("a closed type", "RECIPE_NOT_ALLOWED", p => { }, refusal: "changes zoning");
        Refuses("allowTerraform", "TERRAFORM_NOT_OPEN", p => { }, Good.TrimEnd('}') + ",\"allowTerraform\":true}");

        var held = new Play();
        held.Game.Drawn.Terraform = 3;
        JObject preview = held.Previewed();
        check((string)preview["verdict"] == "refused" && (string)preview["refusals"][0]["code"] == "TERRAFORM" && held.Jobs.Active, "placemaker: a refused design is still shown");
        check((string)Body(held.Confirm((string)preview["job"], (string)preview["fingerprint"]))["code"] == "PLACEMAKER_REFUSED" && !held.Game.Building, "placemaker: a refused design cannot be confirmed");
        held.Cancel((string)preview["job"]);
        held.Run();
        held.Settled(check, "refused design", 2);
    }
}
