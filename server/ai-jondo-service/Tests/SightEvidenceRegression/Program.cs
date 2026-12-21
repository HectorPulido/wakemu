using System.Text.Json;
using Jondo.Unity.Server.Managers;
using Jondo.Unity.World.Fights;
using Jondo.Unity.World.Maps;
using Wakfu.Jondo;

// Cells 1 and 2 are equally far from the enemy. Cell 1 is observed in sight;
// cell 2 is either unobserved or confirmed hidden. A critically injured actor
// should not treat a missing observation as proof of cover.
JsonElement Request(bool? secondRay, string id)
{
    var rays = new List<object> { new object[] {3,0,true}, new object[] {3,1,true} };
    if (secondRay is bool value) rays.Add(new object[] {3,2,value});
    return JsonSerializer.SerializeToElement(new {
        protocol=1, requestId=id,
        source=new {actorId=1L,fightInstanceId=id,turnId=1,catalogRevision="sight-evidence"},
        board=new {
            cells=new[] {new{id=0,xyz=new[]{0,0,0}},new{id=1,xyz=new[]{-1,0,0}},
                new{id=2,xyz=new[]{1,0,0}},new{id=3,xyz=new[]{0,3,0}}},
            edges=new[]{new[]{0,1},new[]{1,0},new[]{0,2},new[]{2,0}},
            actors=new[]{new{id=1L,team=0,cell=0,hp=10,maxHp=100,ap=0,maxAp=0,mp=1,maxMp=1},
                new{id=2L,team=1,cell=3,hp=100,maxHp=100,ap=6,maxAp=6,mp=0,maxMp=0}},
            lineOfSight=rays,
        },
        spells=Array.Empty<object>(), native=new{usage=Array.Empty<object>()},
        limits=new{budgetMs=500}, excludedActions=Array.Empty<string>()
    });
}
int Destination(bool? secondRay, string id)
{
    var reply=JsonSerializer.SerializeToElement(Planner.Decide(Request(secondRay,id)));
    var action=reply.GetProperty("action");
    if(action.GetProperty("type").GetString()!="move")
        throw new Exception("Expected reposition movement: "+action);
    return action.GetProperty("path").EnumerateArray().Last()[0].GetInt32();
}
if(Destination(null,"unknown") != -1)
    throw new Exception("Unobserved sight was incorrectly treated as confirmed cover");
if(Destination(false,"blocked") != 1)
    throw new Exception("Confirmed blocked sight did not prefer cover");
if(Destination(true,"visible") != -1)
    throw new Exception("Visible alternatives should retain their regular tie ordering");
Console.WriteLine("PASS: unknown, blocked and visible rays remain distinct in host repositioning");

JsonElement AdjacentRequest(string id, bool? visible, bool staticBlocked,
                           bool nativeRule, bool needsLineOfSight)
{
    var board = new Dictionary<string,object> {
        ["cells"] = new[] {
            new { id=0, xyz=new[] { 5,-21,6 } },
            new { id=1, xyz=new[] { 6,-21,1 } },
        },
        ["edges"] = Array.Empty<int[]>(),
        ["actors"] = new[] {
            new { id=1L, team=0, cell=0, hp=100, maxHp=100, ap=3, maxAp=3, mp=0, maxMp=0 },
            new { id=2L, team=1, cell=1, hp=100, maxHp=100, ap=0, maxAp=0, mp=0, maxMp=0 },
        },
    };
    if (visible is bool ray) board["lineOfSight"] = new[] { new object[] { 0,1,ray } };
    if (staticBlocked) board["nativeStaticLosBlocked"] = new[] { new object[] { 0,1,2L } };
    var spell = new Dictionary<string,object> {
        ["id"] = 5767, ["grade"] = 1, ["cost"] = 3, ["minRange"] = 1,
        ["maxRange"] = 1, ["damage"] = 20, ["needsLineOfSight"] = needsLineOfSight,
        ["nativeDirectLosRule"] = nativeRule,
    };
    return JsonSerializer.SerializeToElement(new Dictionary<string,object> {
        ["protocol"] = 1, ["requestId"] = id,
        ["source"] = new { actorId=1L, fightInstanceId=id, turnId=1, catalogRevision="map-1385" },
        ["board"] = board, ["spells"] = new[] { spell },
        ["native"] = new { usage=Array.Empty<object>() },
        ["limits"] = new { budgetMs=500 }, ["excludedActions"] = Array.Empty<string>(),
    });
}
string ActionType(JsonElement request) => JsonSerializer.SerializeToElement(Planner.Decide(request))
    .GetProperty("action").GetProperty("type").GetString()!;
if (ActionType(AdjacentRequest("map1385-blocked", false, true, true, true)) == "cast")
    throw new Exception("Certified blocked static rays must forbid the adjacent LOS cast");
if (ActionType(AdjacentRequest("map1385-visible", true, false, true, true)) != "cast")
    throw new Exception("Mixed native rays proving visibility must permit the adjacent LOS cast");
if (ActionType(AdjacentRequest("map1385-unknown", null, false, true, true)) != "cast")
    throw new Exception("Unmeasured static rays must retain the compatibility fallback");
if (ActionType(AdjacentRequest("map1385-cache-hit", false, false, true, true)) != "cast")
    throw new Exception("A cache hit without static-ray evidence must retain the compatibility fallback");
if (ActionType(AdjacentRequest("map1385-override", false, true, false, true)) != "cast")
    throw new Exception("A target/rule override must not apply the direct-LOS certificate");
if (ActionType(AdjacentRequest("map1385-no-los", false, true, true, false)) != "cast")
    throw new Exception("A spell that does not require LOS must ignore the direct-LOS evidence");
Console.WriteLine("PASS: map 1385 adjacent LOS uses blocked proof, visible proof, unknown/cache fallback, overrides, and no-LOS behavior");

// On map 527, both the current cell and the short approach south of the
// target are blocked. Only the longer path to its north has a clear ray.
JsonElement ApproachRequest(string id, int[]? receipt, bool? shortRay=false, int targetHp=100)
{
    var rays = new List<object> {
        new object[] {0,7,false}, new object[] {1,7,false}, new object[] {6,7,true},
    };
    if (shortRay is bool visible) rays.Add(new object[] {2,7,visible});
    var board = new Dictionary<string,object> {
        ["cells"] = new[] {
            new[] {-17,113,0}, new[] {-17,114,0}, new[] {-16,114,0},
            new[] {-18,113,0}, new[] {-18,112,0}, new[] {-17,112,0},
            new[] {-16,112,0}, new[] {-16,113,0},
        }.Select((xyz,i) => new {id=i,xyz}).ToArray(),
        ["edges"] = new[] {
            new[] {0,1}, new[] {1,2}, new[] {0,3},
            new[] {3,4}, new[] {4,5}, new[] {5,6},
        },
        ["actors"] = new[] {
            new {id=1L, team=0, cell=0, hp=100, maxHp=100, ap=4, maxAp=4, mp=4, maxMp=4},
            new {id=2L, team=1, cell=7, hp=targetHp, maxHp=100, ap=0, maxAp=0, mp=0, maxMp=0},
        },
        ["lineOfSight"] = rays,
    };
    if (targetHp > 0) board["nativeStaticLosBlocked"] = new[] {new[] {0,7,2}};
    if (receipt != null) board["nativeApproachLosBlocked"] = new[] {receipt};
    return JsonSerializer.SerializeToElement(new {
        protocol=1, requestId=id, board,
        source=new {actorId=1L, fightInstanceId=id, turnId=1, catalogRevision="map527"},
        spells=new[] {new {id=3027, grade=113, cost=4, minRange=1, maxRange=1,
            damage=20, needsLineOfSight=true, nativeDirectLosRule=true}},
        native=new {usage=Array.Empty<object>()},
        limits=new {budgetMs=500}, excludedActions=Array.Empty<string>(),
    });
}
void CheckApproach(string id, int[]? receipt, int expectedY)
{
    var result = JsonSerializer.SerializeToElement(Planner.Decide(ApproachRequest(id,receipt)));
    var action = result.GetProperty("action");
    if (action.GetProperty("type").GetString() != "move"
        || result.GetProperty("plannedCasts").GetInt32() != 1
        || !action.GetProperty("path").EnumerateArray().Last().EnumerateArray()
            .Select(v => v.GetInt32()).SequenceEqual(new[] {-16,expectedY,0}))
        throw new Exception("Unexpected melee approach for " + id + ": " + result);
}
CheckApproach("approach-missing", null, 114);
CheckApproach("approach-blocked", new[] {2,7,2}, 112);
foreach (var request in new[] {
    ApproachRequest("approach-origin", new[] {0,7,2}),
    ApproachRequest("approach-outside", new[] {8,7,2}),
    ApproachRequest("approach-incomplete", new[] {2,7}),
    ApproachRequest("approach-distant", new[] {1,7,2}),
    ApproachRequest("approach-wrong-target", new[] {2,7,3}),
    ApproachRequest("approach-dead", new[] {2,7,2}, targetHp:0),
    ApproachRequest("approach-visible", new[] {2,7,2}, shortRay:true),
    ApproachRequest("approach-unobserved", new[] {2,7,2}, shortRay:null),
})
{
    try { Planner.Decide(request); }
    catch (ArgumentException) { continue; }
    throw new Exception("Accepted invalid approach evidence: " + request.GetProperty("requestId"));
}
Console.WriteLine("PASS: map 527 melee approach avoids proven blocks, keeps legacy fallback and validates evidence");

var footprintCells=Enumerable.Range(0,49).Select(i=>new CellXYZ(i%7,i/7,0)).ToArray();
int Foot(int x,int y)=>y*7+x;
var footprintEdges=Enumerable.Range(0,49).SelectMany(i=>Enumerable.Range(0,49)
    .Where(j=>Math.Abs(footprintCells[i].X-footprintCells[j].X)
        +Math.Abs(footprintCells[i].Y-footprintCells[j].Y)==1).Select(j=>(i,j))).ToArray();
using(MapGeometry.BeginScope(new GeometryContext(footprintCells,footprintEdges)))
{
    var attacker=new Fighter { Id=101,TeamId=0,CellId=Foot(0,3),CurrentHP=100,MaxHP=100,
        CurrentAP=3,MaxAP=3,CurrentMP=0,MaxMP=0 };
    var giant=new Fighter { Id=102,TeamId=1,CellId=Foot(2,3),CurrentHP=100,MaxHP=100,
        CurrentAP=0,MaxAP=0,CurrentMP=0,MaxMP=0,NativePhysicalRadius=1,MonsterId=1345 };
    var sideAim=Foot(1,3);
    var giantSpell=new MonsterTactics.Spell { Id=77,Grade=1,Cost=3,MinRange=1,MaxRange=1,Damage=20 };
    var giantBoard=new MonsterTactics.Board { Fighters=new[]{attacker,giant} };
    var giantPlan=new MonsterTactics.Action(new[]{attacker.CellId},giantSpell,giant,sideAim,1,
        Value:20,ActionPoints:3,MovementPoints:0);
    JsonElement PlanRequest(string id)=>JsonSerializer.SerializeToElement(new {
        source=new {actorId=attacker.Id,fightInstanceId=id,turnId=1,catalogRevision="large-target"},
        board=new {cells=footprintCells.Select((p,i)=>new{id=i,xyz=new[]{p.X,p.Y,p.Z}}).ToArray(),
            edges=footprintEdges.Select(e=>new[]{e.i,e.j}).ToArray(),portalEdges=Array.Empty<int[]>()},
        spells=new[]{new{id=77,grade=1,cost=3,minRange=1,maxRange=1,damage=20}},
    });
    bool Reuse(string id,MonsterTactics.Board current,out MonsterTactics.Action? step)
    {
        var request=PlanRequest(id);
        TurnPlans.Store(request,new[]{giantPlan});
        return TurnPlans.TryGet(request,current,attacker,new[]{giantSpell},out step);
    }
    if(!Reuse("large-target-same",giantBoard,out var rebound)
        || rebound==null || rebound.Target.Id!=giant.Id || rebound.TargetCell!=sideAim
        || rebound.From!=attacker.CellId)
        throw new Exception("Same-anchor large-target side-cell continuation was not rebound");
    Console.WriteLine("PASS: TurnPlans reuses a side-cell aim occupied by the same large target at its anchor");

    giant.CellId=Foot(5,5);
    if(Reuse("large-target-moved",giantBoard,out _))
        throw new Exception("Moved large target incorrectly retained the stale side-cell plan");
    Console.WriteLine("PASS: TurnPlans rejects a stale side-cell plan after the large target moves away");

    giant.CellId=Foot(2,3); giant.CurrentHP=0;
    if(Reuse("large-target-dead",giantBoard,out _))
        throw new Exception("Dead large target incorrectly retained the plan");
    Console.WriteLine("PASS: TurnPlans rejects a dead large target");

    giant.CurrentHP=100; giant.CellId=Foot(5,5);
    var replacement=new Fighter { Id=103,TeamId=1,CellId=sideAim,CurrentHP=100,MaxHP=100 };
    var occupiedBoard=new MonsterTactics.Board { Fighters=new[]{attacker,giant,replacement} };
    if(Reuse("large-target-occupied",occupiedBoard,out _))
        throw new Exception("Another actor occupying the stale side aim incorrectly preserved the plan");
    Console.WriteLine("PASS: TurnPlans rejects an old side aim occupied by a different actor");
}

JsonElement LinearPathRequest(string id,int mp,bool includeEvidence,bool rule,bool moved)
{
    var cells=new[] {
        new{id=0,xyz=new[]{-6,-13,88}},
        new{id=1,xyz=new[]{-6,-17,88}},
        new{id=2,xyz=new[]{-6,-12,88}},
    };
    var edges=moved?new[]{new[]{0,2},new[]{2,0}}:Array.Empty<int[]>();
    var board=new Dictionary<string,object> {
        ["cells"]=cells,["edges"]=edges,["portalEdges"]=Array.Empty<int[]>(),
        ["actors"]=new[] {
            new{id=1L,team=0,cell=0,hp=100,maxHp=100,ap=3,maxAp=3,mp,maxMp=mp,physicalRadius=0},
            new{id=2L,team=1,cell=1,hp=100,maxHp=100,ap=0,maxAp=0,mp=0,maxMp=0,physicalRadius=0},
        },
        ["lineOfSight"]=new[]{new object[]{0,1,true},new object[]{2,1,true}},
    };
    if(includeEvidence) board["nativeLinearPathBlocked"]=new[]{new object[]{0,1,2L}};
    var spell=new Dictionary<string,object> {
        ["id"]=5777,["grade"]=1,["cost"]=3,["minRange"]=1,["maxRange"]=8,
        ["damage"]=20,["needsLineOfSight"]=true,["inLine"]=true,
    };
    if(rule) spell["nativeLinearPathRule"]=true;
    return JsonSerializer.SerializeToElement(new Dictionary<string,object> {
        ["protocol"]=1,["requestId"]=id,
        ["source"]=new{actorId=1L,fightInstanceId=id,turnId=1,catalogRevision="map363-sn"},
        ["board"]=board,["spells"]=new[]{spell},["native"]=new{usage=Array.Empty<object>()},
        ["limits"]=new{budgetMs=500,maxActions=1},["excludedActions"]=Array.Empty<string>(),
    });
}
JsonElement LinearAction(string id,int mp,bool evidence,bool rule,bool moved)
    => JsonSerializer.SerializeToElement(Planner.Decide(LinearPathRequest(id,mp,evidence,rule,moved)))
        .GetProperty("action");
var blockedLinear=LinearAction("map363-sn-blocked",0,true,true,false);
if(blockedLinear.GetProperty("type").GetString()=="cast")
    throw new Exception("Map 363 confirmed Sn path failure must block the original linear cast");
var missingLinear=LinearAction("map363-sn-missing",0,false,true,false);
if(missingLinear.GetProperty("type").GetString()!="cast")
    throw new Exception("Missing Sn evidence must preserve the previous cast fallback");
var legacyLinear=LinearAction("map363-sn-legacy",0,true,false,false);
if(legacyLinear.GetProperty("type").GetString()!="cast")
    throw new Exception("Absent/overridden static Sn rule must preserve the previous cast fallback");
var movedLinear=LinearAction("map363-sn-moved",1,true,true,true);
if(movedLinear.GetProperty("type").GetString()!="move")
    throw new Exception("Original-source Sn rejection must not forbid a hypothetical cast after movement");
Console.WriteLine("PASS: map 363 spell5777 blocks confirmed Sn failure, keeps missing/legacy fallback, and does not reuse proof after movement");

foreach (var snapshot in new[] {
    AdjacentRequest("adjacent-after-cast", false, true, true, true),
    LinearPathRequest("linear-after-cast", 0, true, true, false),
})
{
    var input = System.Text.Json.Nodes.JsonNode.Parse(snapshot.GetRawText())!;
    input["native"]!["usage"] = JsonSerializer.SerializeToNode(new[] {
        new { spellId=999, count=1, remainingCooldown=0 }
    });
    input["spells"]!.AsArray().Add(JsonSerializer.SerializeToNode(new {
        id=999, grade=1, cost=1, minRange=0, maxRange=0, perTurn=1, damage=1
    }));
    input["board"]!["actors"]![0]!["maxAp"] = 4;
    var result = JsonSerializer.SerializeToElement(Planner.Decide(JsonSerializer.SerializeToElement(input)));
    if (result.GetProperty("action").GetProperty("type").GetString() != "end_turn"
        || result.GetProperty("alternatives").EnumerateArray().Any(a => a.GetProperty("type").GetString() == "cast"))
        throw new Exception("An earlier committed spell invalidated a fresh native obstruction: " + result);
}
Console.WriteLine("PASS: fresh native LOS and trajectory blocks survive previous committed casts");

using (MapGeometry.BeginScope(new GeometryContext(new[] {new CellXYZ(0,0,0), new CellXYZ(1,0,0)},
    Array.Empty<(int,int)>())))
{
    var caster = new Fighter { Id=1, TeamId=0, CellId=0, CurrentHP=100, MaxHP=100, CurrentAP=4, MaxAP=4 };
    var target = new Fighter { Id=2, TeamId=1, CellId=1, CurrentHP=100, MaxHP=100 };
    caster.LanzadosEsteTurno[999] = 1;
    var blocked = new HashSet<(int,int,long)> { (0,1,2L) };
    var board = new MonsterTactics.Board {
        Fighters=new[]{caster,target}, NativeStaticLosActorId=caster.Id, NativeStaticLosOrigin=0,
        NativeObservedCastCount=MonsterTactics.CastCount(caster),
        NativeStaticLosBlocked=blocked, NativeLinearPathBlocked=blocked
    };
    var spells = new[] {
        new MonsterTactics.Spell { Id=11, Cost=3, MinRange=1, MaxRange=1, Damage=20, NativeLinearPathRule=true },
        new MonsterTactics.Spell { Id=12, Cost=3, MinRange=1, MaxRange=1, Damage=20, NeedsLineOfSight=true, NativeDirectLosRule=true },
    };
    using var sim = MonsterTactics.Simulation.Replay(board, caster, Array.Empty<MonsterTactics.Action>());
    int mark = sim.Mark();
    sim.Play(new MonsterTactics.Action(new[]{0}, new MonsterTactics.Spell{ Id=1000, Cost=1 },
        caster, 0, 0, 0, 4, 0));
    if (MonsterTactics.Options(sim.Board, caster, spells).Select(a => a.Spell.Id).Distinct().Count() != 2)
        throw new Exception("A hypothetical follow-up inherited stale obstruction evidence");
    sim.Rewind(mark);
    if (MonsterTactics.Options(sim.Board, caster, spells).Count != 0)
        throw new Exception("Simulation rewind failed to restore native obstructions");
}
Console.WriteLine("PASS: only speculative casts invalidate obstruction evidence until rewind");
