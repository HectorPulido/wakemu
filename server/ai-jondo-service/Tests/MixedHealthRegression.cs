using Jondo.Unity.Server.Managers;
using System.Text.Json;
using Jondo.Unity.World.Fights;
using Jondo.Unity.World.Maps;
using Wakfu.Jondo;

// Focused regression for sequential direct-health valuation and its fallback.
internal static class MixedHealthRegression
{
    public static void Run()
    {
        using var geometry=MapGeometry.BeginScope(new GeometryContext(
            new[]{new CellXYZ(0,0,0),new CellXYZ(1,0,0)},new[]{(0,1),(1,0)}));
        Fighter Actor(long id,int team,int cell)=>new(){Id=id,TeamId=team,CellId=cell,
            CurrentHP=100,MaxHP=100,CurrentAP=6,MaxAP=6,CurrentMP=0,MaxMP=0,
            NativeHpMinimum=0,NativeHpFrozen=false,NativeHpRawMode="bounded",NativeUndead=false,
            NativeIsCarried=false,NativeHealingResistanceEnabled=false,NativeVirtualHpFrozen=false,
            NativeStats=new Dictionary<int,int>{{87,0},{32,0},{92,0},{97,0},{100,0}},IsMonster=true,
            NativeArmorAuthority=new NativePoolAuthority(0,int.MaxValue,false),
            NativeBarrierAuthority=new NativePoolAuthority(0,int.MaxValue,false),
            NativeVirtualHpAuthority=new NativePoolAuthority(0,0,false)};
        var caster=Actor(1,0,0);var enemy=Actor(2,1,1);var fighters=new[]{caster,enemy};
        var board=new MonsterTactics.Board{Fighters=fighters,Sees=(_,_)=>true,NativeHealthReachStable=true,
            Reach=(row,source,from,aim)=>Planner.NativeReach(fighters,row,source,from,aim)};
        var hit=SemanticRows.Create("damage",10,"enemy",nativeCoefficientMask:0);
        var heal=SemanticRows.Create("heal",10,"enemy",nativeCoefficientMask:0);
        NativeEffectAmounts.Bind(hit,0,10);NativeEffectAmounts.Bind(heal,0,10,1);
        enemy.NativeProperty75=true;
        if(NativeEffectAmounts.Estimate(hit,caster,enemy)?.Mean!=0
            ||NativeEffectAmounts.Estimate(heal,caster,enemy)?.Mean!=0
            ||NativeEffectAmounts.Estimate(hit,enemy,caster)?.Mean!=10)
            throw new Exception("PB75 applies to the native health recipient only");
        enemy.NativeProperty75=false;
        var spell=new MonsterTactics.Spell{Id=9190,Grade=1,Cost=3,MinRange=0,MaxRange=3,
            Damage=10,Heal=10,NativeDirectHealthSequence=true,Rows=new[]{hit,heal}};
        var step=new MonsterTactics.Action(new[]{0},spell,enemy,1,1,ActionPoints:6,MovementPoints:0);
        using(var replay=MonsterTactics.Simulation.Replay(board,caster,new[]{step}))
            if(enemy.CurrentHP!=100)throw new Exception("Expected damage 10 and healing 10 to leave enemy HP at 100");
        double value=MonsterTactics.ValueOfRows(board,spell,caster,0,1,new(){enemy});
        if(Math.Abs(value)>1e-9)
            throw new Exception($"Expected net-zero health value; got {value}");
        var reverse=new MonsterTactics.Spell{Id=9191,Grade=1,Cost=3,MinRange=0,MaxRange=3,
            Damage=10,Heal=10,NativeDirectHealthSequence=true,Rows=new[]{heal,hit}};
        if(MonsterTactics.ValueOfRows(board,reverse,caster,0,1,new(){enemy})!=10)
            throw new Exception("Healing a full enemy before damage must preserve damage value");
        if(MonsterTactics.ValueOfRows(board,spell,caster,0,1,new(){enemy},allowHealthSequence:false)!=10)
            throw new Exception("Portal and other disabled contexts must keep the existing valuation");
        var uncertain=SemanticRows.Create("damage",10,"enemy",nativeCoefficientMask:0);
        NativeEffectAmounts.Bind(uncertain,0,10,probability:.5);
        var risky=new MonsterTactics.Spell{Id=9192,Grade=1,Cost=3,MinRange=0,MaxRange=3,
            Damage=10,Heal=10,NativeDirectHealthSequence=true,Rows=new[]{uncertain,heal}};
        double fallback=MonsterTactics.ValueOfRows(board,risky,caster,0,1,new(){enemy},allowHealthSequence:false);
        if(MonsterTactics.ValueOfRows(board,risky,caster,0,1,new(){enemy})!=fallback)
            throw new Exception("Uncertain damage must retain probabilistic fallback");
        var groupedHit=new SpellEffect{EffectId=96,NativeCoefficientMask=0,DiceNum=10,DiceSide=10,
            TargetMask="A",Forma='P',Triggers="I",Sorteo=1};
        NativeEffectAmounts.Bind(groupedHit,0,10);
        var grouped=new MonsterTactics.Spell{Id=9193,Grade=1,Cost=3,MinRange=0,MaxRange=3,
            Damage=10,Heal=10,NativeDirectHealthSequence=true,Rows=new[]{groupedHit,heal}};
        fallback=MonsterTactics.ValueOfRows(board,grouped,caster,0,1,new(){enemy},allowHealthSequence:false);
        if(fallback<=0 || MonsterTactics.ValueOfRows(board,grouped,caster,0,1,new(){enemy})!=fallback)
            throw new Exception("Random-group damage must retain the existing fallback");
        enemy.CurrentHP=5;
        fallback=MonsterTactics.ValueOfRows(board,spell,caster,0,1,new(){enemy},allowHealthSequence:false);
        if(MonsterTactics.ValueOfRows(board,spell,caster,0,1,new(){enemy})!=fallback)
            throw new Exception("Lethal damage must retain the existing fallback");
        if(enemy.CurrentHP!=5||caster.CurrentHP!=100)
            throw new Exception("Sequential scoring must not mutate fighters");
        if (HostChoice(true,false)!=2 || HostChoice(true,true)!=1 || HostChoice(false,false)!=1)
            throw new Exception("Host must use certified root order and preserve fallback without the certificate");
        if (HostChoice(true,false,classic:true)!=2)
            throw new Exception("An unwrapped fixed damage root must participate in certified health order");
        FixedDamage();
        Console.WriteLine("Sequential health valuation regression passed");
    }

    private static void FixedDamage()
    {
        using var sdk = JsonDocument.Parse(File.ReadAllText(Path.Combine(
            AppContext.BaseDirectory, "Fixtures", "NativeAmountSdkGoldens.json")));
        var hit = sdk.RootElement.GetProperty("bookProjections").GetProperty("1533")
            .GetProperty("semantic").EnumerateArray().Single(r => r.GetProperty("nativeReference").GetInt32()==166936);
        if (hit.TryGetProperty("nativeHealthGeometry",out _) || NativeEffectAmounts.ReadDescriptor(hit)!=null)
            throw new Exception("The original fixed damage area must remain available to legacy snapshots");
        var descriptor = NativeEffectAmounts.ReadDescriptor(hit, forecastFixedDamage:true)
            ?? throw new Exception("Expected a source-bound damage row");
        object Actor(int id,int team,int cell,int hp,int armor) => new {
            id,team,cell,hp,maxHp=100,ap=3,mp=0,armor,
            stats=new Dictionary<string,int>{{"87",0},{"97",armor},{"100",0},{"92",0}},
            nativeHp=new{version=1,minimum=0,frozen=false,rawCurrentMode="bounded",rawCurrent=(int?)null},
            nativeArmor=new{version=1,minimum=0,maximum=100,frozen=false},
        };
        long Choice(int armor)
        {
            var request=JsonSerializer.SerializeToElement(new {
                protocol=1,requestId="sdk-damage",source=new{actorId=1L},
                board=new{
                    cells=new[]{new{id=0,xyz=new[]{0,0,0}},new{id=1,xyz=new[]{1,0,0}},new{id=2,xyz=new[]{0,1,0}}},
                    edges=Array.Empty<int[]>(),
                    actors=new[]{Actor(1,0,0,100,0),Actor(2,1,1,23,armor),Actor(3,1,2,35,0)}},
                spells=new[]{new{id=1533,grade=83,cost=3,minRange=1,maxRange=1,damage=23,rows=new[]{hit}}},
                native=new{usage=Array.Empty<object>()},excludedActions=Array.Empty<string>(),limits=new{budgetMs=1000}});
            return JsonSerializer.SerializeToElement(Planner.Decide(request))
                .GetProperty("action").GetProperty("targetId").GetInt64();
        }
        if (Choice(0)!=2 || Choice(23)!=3)
            throw new Exception("A fully absorbed SDK hit must lose its kill bonus");

        using var geometry=MapGeometry.BeginScope(new GeometryContext(
            new[]{new CellXYZ(0,0,0),new CellXYZ(3,0,0),new CellXYZ(4,0,0)},Array.Empty<(int,int)>()));
        var caster=new Fighter{Id=1,TeamId=0,CellId=0,CurrentHP=100,MaxHP=100,
            NativeStats=new Dictionary<int,int>{{103,100}}};
        var enemy=new Fighter{Id=2,TeamId=1,CellId=1,CurrentHP=100,MaxHP=100,
            NativeHpMinimum=0,NativeHpFrozen=false,NativeHpRawMode="bounded",NativeDirection=5,
            NativeStats=new Dictionary<int,int>{{87,0},{97,0},{92,0}}};
        var board=new MonsterTactics.Board{Fighters=new[]{caster,enemy},
            Reach=(_,_,_,_)=>new[]{enemy}};
        var row=SemanticRows.Create("damage",descriptor.Value,"enemy",ElementType.Water,nativeLocalization:true);
        var spell=new MonsterTactics.Spell{Id=1533,Grade=83,Cost=3,Damage=23,Rows=new[]{row}};
        double Value(int from)=>MonsterTactics.ValueOfRows(board,spell,caster,from,1,new(){enemy});
        void VerifyOrigins(double expectedRearHit)
        {
            if(Math.Abs(Value(0)-23)>1e-6 || Math.Abs(Value(2)-expectedRearHit)>1e-6
                || caster.CellId!=0 || enemy.CurrentHP!=100)
                throw new Exception("Score from the candidate cell for both melee and rear-hit bonuses, then restore source");
        }
        VerifyOrigins(57); // Scalar HP application rounds down.
        NativeEffectAmounts.Bind(row,descriptor.Kind,descriptor.Value);
        VerifyOrigins(57.5); // The typed forecast retains both rounding outcomes.
        Console.WriteLine("SDK fixed damage, armor, candidate mastery and facing passed");
    }

    private static long HostChoice(bool certified, bool reverse, bool classic=false)
    {
        Dictionary<string,object> Health(string kind)
        {
            var row=new Dictionary<string,object>{["kind"]=kind,["amount"]=10,["target"]="enemy",
                ["element"]="physical",["fixedCells"]=Array.Empty<int[]>(),["nativeInArea"]=true,
                ["probability"]=100,["conditional"]=false,["nativeCoefficientMask"]=0,
                ["nativeBase"]=new{version=1,kind=0,value=10,sourceBindingKnown=true},
                ["nativeHealthGeometry"]=new{version=1,fixedCells=new[]{new[]{0,0}},nativeInArea=true,
                    nativeAreaCenterOnCaster=false,nativeAreaUseTargetRadius=true}};
            if(kind=="heal") row["nativeHealing"]=new{version=1,element=1};
            return row;
        }
        var hit=Health("damage");var heal=Health("heal");
        if(classic)
        {
            hit.Remove("nativeHealthGeometry");
            hit["fixedCells"]=new[]{new[]{0,0}};
            hit["nativeAreaCenterOnCaster"]=false;
            hit["nativeAreaUseTargetRadius"]=true;
        }
        var mixed=new Dictionary<string,object>{["id"]=1,["grade"]=1,["cost"]=3,["minRange"]=1,
            ["maxRange"]=1,["damage"]=10,["heal"]=10,["element"]="physical",
            ["rows"]=reverse?new[]{heal,hit}:new[]{hit,heal}};
        if(certified)mixed["nativeDirectHealthSequence"]=true;
        var attack=new{id=2,grade=1,cost=3,minRange=1,maxRange=1,damage=6,element="physical",
            rows=new[]{new{kind="damage",amount=6,target="enemy",fixedCells=new[]{new[]{0,0}}}}};
        Dictionary<string,object> Actor(long id,int team,int cell)=>new(){["id"]=id,["team"]=team,["cell"]=cell,
            ["hp"]=100,["maxHp"]=100,["ap"]=3,["maxAp"]=3,["mp"]=0,["maxMp"]=0,["wp"]=0,
            ["stats"]=new Dictionary<string,int>{{"87",0},{"32",0},{"92",0},{"97",0},{"100",0}},
            ["nativeHp"]=new{version=1,minimum=0,frozen=false,rawCurrentMode="bounded",rawCurrent=(int?)null},
            ["nativeUndead"]=false,["nativeIsCarried"]=false,["nativeHealingResistanceEnabled"]=false,
            ["nativeVirtualHpFrozen"]=false};
        var request=JsonSerializer.SerializeToElement(new {protocol=1,requestId="direct-health-order",
            source=new{actorId=1L},board=new{cells=new[]{new{id=0,xyz=new[]{0,0,0}},new{id=1,xyz=new[]{1,0,0}}},
                edges=new[]{new[]{0,1},new[]{1,0}},round=1,actors=new[]{Actor(1,0,0),Actor(2,1,1)},
                lineOfSight=new[]{new object[]{0,1,true},new object[]{1,0,true}}},
            spells=new object[]{mixed,attack},native=new{usage=Array.Empty<object>()},
            excludedActions=Array.Empty<string>(),limits=new{budgetMs=1000}});
        var result=JsonSerializer.SerializeToElement(Planner.Decide(request));
        return result.GetProperty("action").GetProperty("spellId").GetInt64();
    }
}
