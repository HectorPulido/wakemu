using System.Text.Json;
using Jondo.Unity.Server.Managers;
using Jondo.Unity.World.Fights;
using Jondo.Unity.World.Maps;

namespace Wakfu.Jondo;

/// <summary>Native support advice only. Never simulates a summon or grants a state.</summary>
internal static class NativeSupportCandidates
{
    internal const double PartialConfidence = 0.25;
    internal sealed record Candidate(object Action, int SpellId, double Score, string Reason);
    private static string Text(JsonElement v, string key) => v.TryGetProperty(key, out var p) && p.ValueKind == JsonValueKind.String ? p.GetString()! : "";
    private static int Int(JsonElement v, string key, int fallback = 0) => v.TryGetProperty(key, out var p) && p.ValueKind == JsonValueKind.Number && p.TryGetInt32(out int n) ? n : fallback;
    private static bool Flag(JsonElement v, string key) => v.TryGetProperty(key, out var p) && p.ValueKind == JsonValueKind.True;
    private static IEnumerable<JsonElement> Array(JsonElement v, string key) => v.TryGetProperty(key, out var p) && p.ValueKind == JsonValueKind.Array ? p.EnumerateArray() : Enumerable.Empty<JsonElement>();
    private static bool Names(JsonElement v, string key, string name) => Array(v, key).Any(p => p.ValueKind == JsonValueKind.String && p.GetString() == name);

    internal static IReadOnlyList<Candidate> Propose(JsonElement request, MonsterTactics.Board board, Fighter actor,
        IReadOnlyList<MonsterTactics.Spell> spells, CellXYZ[] cells,
        Func<MonsterTactics.Spell, (int Ap, int Mp, int Wp)> costs, HashSet<(int, int)> gates, Func<bool>? canExplore = null,
        HashSet<CellXYZ>? visited = null)
    {
        var rawActors = request.GetProperty("board").GetProperty("actors").EnumerateArray()
            .ToDictionary(a => a.GetProperty("id").GetInt64());
        var self = rawActors[actor.Id];
        int wp = Int(self, "wp");
        var history = request.TryGetProperty("native", out var native) ? Array(native, "turnActions").ToArray() : System.Array.Empty<JsonElement>();
        KeyValuePair<int, MonsterTactics.Route>[]? origins = null;
        var candidates = new List<Candidate>();
        IReadOnlyList<Candidate> Finish() => candidates.OrderByDescending(c => c.Score).Take(16).ToArray();
        var enemies = board.Fighters.Where(f => f.IsAlive && f.TeamId != actor.TeamId && !board.Hidden(f)).ToList();
        var allies = board.Fighters.Where(f => f.IsAlive && f.TeamId == actor.TeamId).ToList();
        // Host snapshots may explicitly mark an opposing actor hidden. Its
        // current position and identity must not generate aims or recipients.
        var visibleFighters = board.Fighters.Where(f => f.TeamId == actor.TeamId || !board.Hidden(f)).ToList();
        foreach (var rawSpell in request.GetProperty("spells").EnumerateArray().Take(64))
        {
            if (canExplore?.Invoke() == false) return Finish();
            int id = Int(rawSpell, "id");
            var spell = spells.FirstOrDefault(s => s.Id == id);
            if (spell == null || !rawSpell.TryGetProperty("nativeSupport", out var support)
                || Int(support, "version") != 1 || actor.Recarga.GetValueOrDefault(id) > 0) continue;
            int count = Math.Max(actor.LanzadosEsteTurno.GetValueOrDefault(id), history.Count(a => Text(a, "type") == "cast" && Int(a, "spellId") == id));
            var cost = costs(spell);
            // A zero-AP spell may still pay MP or WP. Only an action with no
            // resource cost and no finite per-turn bound needs the conservative
            // repeat guard; native usage limits remain decisive.
            bool unboundedFree = cost.Ap == 0 && cost.Mp == 0 && cost.Wp == 0
                && spell.PerTurn <= 0;
            if (cost.Ap > actor.CurrentAP || cost.Mp > actor.CurrentMP || cost.Wp > wp
                || spell.PerTurn > 0 && count >= spell.PerTurn || (unboundedFree || spell.Interval < 0) && count > 0) continue;
            // This provider supplies missing support semantics; ordinary numeric
            // rows retain their existing multi-action planner and healing logic.
            var projected = Array(rawSpell, "rows").Select(r => Int(r, "nativeReference", -1)).Where(r => r >= 0).ToHashSet();
            var effects = Array(support, "effects").Where(e => !projected.Contains(Int(e, "nativeReference", -2))).Take(32).ToArray();
            var summons = Array(support, "summons").Take(8).ToArray();
            int replacementBreed = summons.Length == 1 ? Int(support, "replacementTargetBreed") : 0;
            var traps = NativeTrapForecast.Read(request, rawSpell, support, board, actor)
                .GroupBy(t => t.Aim).ToDictionary(g => g.Key, g => g.OrderBy(t => t.Value).First());
            bool needsAnchor = Flag(support, "castAnchorRequired");
            bool anchorOnly = needsAnchor && (spell.HasRows || spell.Utility > 0);
            if (effects.Length == 0 && summons.Length == 0 && traps.Count == 0 && !anchorOnly) continue;
            origins ??= MonsterTactics.CastingRoutes(board, actor).OrderBy(p => p.Value.Steps).ThenBy(p => p.Value.Danger).Take(128).ToArray();
            var aims = new HashSet<int>();
            foreach (var target in visibleFighters.Where(f => f.IsAlive))
            {
                string relation = target.Id == actor.Id ? "self" : target.TeamId == actor.TeamId ? "ally" : "enemy";
                if (Names(support, "aimKinds", relation) || needsAnchor && !spell.NeedsFreeCell
                    || replacementBreed > 0 && Int(rawActors[target.Id], "monsterRef") == replacementBreed)
                    foreach (int cell in MonsterTactics.FootprintAt(target, target.CellId).Where(MapGeometry.IsValid)) aims.Add(cell);
            }
            // A global self effect needs an anchor, but a fighter on that cell
            // can trigger a separate native selector check. World may have only
            // partial rejection evidence. Break ties in favor of vacant cells
            // without dropping occupied alternatives or changing cast scores.
            bool pureSelfUtilityAnchor = anchorOnly && !spell.HasRows && !spell.Offensive
                && spell.Heal <= 0 && spell.Buff <= 0 && !spell.UtilityOnEnemies;
            var vacantAnchors = pureSelfUtilityAnchor && !spell.NeedsFreeCell && !Flag(support, "requiresNativeRecipient")
                && summons.Length == 0 && !Flag(rawSpell, "summons") && effects.Length > 0
                && effects.All(e => e.TryGetProperty("inArea", out var area) && area.ValueKind == JsonValueKind.False
                    && e.TryGetProperty("targets", out var targets) && targets.ValueKind == JsonValueKind.Array
                    && targets.GetArrayLength() == 1 && targets[0].ValueKind == JsonValueKind.String && targets[0].ValueEquals("self"))
                && !Names(support, "aimKinds", "ally") && !Names(support, "aimKinds", "enemy")
                ? new HashSet<int>() : null;
            if (Names(support, "aimKinds", "emptyCell"))
                foreach (var c in Array(support, "candidateCells").Take(32))
                    if (c.TryGetInt32(out int cell) && MapGeometry.IsValid(cell) && aims.Add(cell))
                        vacantAnchors?.Add(cell);
            foreach (int cell in traps.Keys) aims.Add(cell);
            var rejected = Array(support, "rejectedCurrentCells")
                .Where(c => c.ValueKind == JsonValueKind.Number && c.TryGetInt32(out _))
                .Take(12).Select(c => c.GetInt32()).ToHashSet();
            var bestByAim = new Dictionary<int, Candidate>();
            // The caster's current cell is a fixed aim. Keep it while adding
            // a distinct self anchor for each hypothetical movement route.
            // -1 is internal only and never reaches geometry or the response.
            var fixedAims = aims.OrderBy(c => MapGeometry.Distance(actor.CellId, c)).Take(48);
            if (vacantAnchors is { Count: > 0 })
                fixedAims = fixedAims.OrderByDescending(vacantAnchors.Contains);
            bool movedSelfAim = spell.NativeAllowSelf == true && spell.MinRange > 0
                && Names(support, "aimKinds", "self");
            foreach (int fixedAim in movedSelfAim ? new[] { -1 }.Concat(fixedAims) : fixedAims)
            foreach (var (from, route) in origins)
            {
                if (canExplore?.Invoke() == false)
                {
                    candidates.AddRange(bestByAim.Values);
                    return Finish();
                }
                if (cost.Ap > route.ActionPoints || cost.Mp > route.MovementPoints) continue;
                // A zero-range aura is aimed at the hypothetical source anchor,
                // regardless of its effect recipient relations.
                int aim = fixedAim == -1 || spell.MaxRange == 0 && Names(support, "aimKinds", "self") ? from : fixedAim;
                // The cell criterion belongs to this snapshot. Movement can
                // change occupants and areas before a later cast is proposed.
                if (from == actor.CellId && rejected.Contains(aim)) continue;
                int distance = MapGeometry.Distance(from, aim);
                int maximum = spell.MaxRange + (spell.RangeBoostable ? actor.Range : 0);
                if (!MonsterTactics.RangeAccepts(spell, distance, maximum)) continue;
                var p = cells[from]; var q = cells[aim];
                if (!MonsterTactics.AlignmentAccepts(spell, from, aim)) continue;
                if (spell.NeedsLineOfSight && from != aim && !board.Sees(from, aim)) continue;
                Fighter? target = visibleFighters.FirstOrDefault(f => f.IsAlive
                    && MonsterTactics.FootprintAt(f, f == actor ? from : f.CellId).Contains(aim));
                if (!MonsterTactics.NativeLinearPathAllows(board, spell, actor, from, aim, target)) continue;
                if (spell.NeedsFreeCell && target != null) continue;
                if (target != null && spell.PerTarget > 0
                    && actor.LanzadosPorObjetivo.GetValueOrDefault((id, target.Id)) >= spell.PerTarget) continue;
                int previousDirection=actor.NativeDirection;
                actor.NativeDirection=NativeDirectionalArea.DirectionAfterPath(board,route.Path,previousDirection);
                try
                {
                    double supportValue = Value(support, effects, summons, target, actor, rawActors,
                        visibleFighters, from, aim, count, replacementBreed);
                    NativeTrapForecast.Candidate trap = default;
                    bool forecastUsed = from == actor.CellId && target == null && traps.TryGetValue(aim, out trap);
                    if (forecastUsed) supportValue += trap.Value;
                    // A self cleanse can still be useful without a matching
                    // transformation. Require its own positive contribution.
                    if (!double.IsFinite(supportValue)
                        || (supportValue <= 0 && (!anchorOnly || replacementBreed > 0))) continue;
                    // Existing pure-mechanic utility is exploration, not proof of a
                    // repeatable benefit. Do not spend paid AP on that same unknown
                    // effect again this turn; fresh typed benefit can still qualify.
                    if (supportValue <= 0 && !spell.HasRows && count > 0) continue;
                    // Existing damage/heal rows retain their normal native-aware
                    // estimate, including harm to allies; never score a mixed cast
                    // as though only its beneficial support component existed.
                    // A global self effect still benefits its caster when its legal
                    // cast anchor is occupied by somebody else. Preserve that
                    // existing utility valuation, but keep the real action target.
                    var valueTarget = pureSelfUtilityAnchor ? actor : target ?? actor;
                    double value = supportValue + MonsterTactics.ValueOfCast(board, spell, actor, from, aim, enemies, allies, valueTarget,
                        route.ActionPoints, route.MovementPoints);
                    if (!(value > 0) || !double.IsFinite(value)) continue;
                    double score = value / Math.Max(1, cost.Ap)
                        * Math.Max(0.1, 1 - 0.06 * (route.Steps + route.LostToTackles(actor))) / (1 + 0.06 * route.Danger);
                    object action = route.Path.Count > 1 ? MovementOffer.Create(route.Path, cells, gates)
                        : new { type = "cast", spellId = id, level = spell.Grade, target = new[] { q.X, q.Y, q.Z }, targetId = target?.Id };
                    if (!MovementOffer.CanVisit(action, visited)) continue;
                    string reason = forecastUsed
                        ? trap.Partial ? "Partial native trap counterfactual; existing confidence discount applies"
                            : "Native trap counterfactual; future movement remains uncertain"
                        : supportValue > 0 ? "Typed native support candidate; benefit is advisory, effects remain native"
                        : "Native cast-anchor candidate; preserves existing utility without predicting unknown effects";
                    var proposal = new Candidate(action, id, score, reason);
                    if (!bestByAim.TryGetValue(aim, out var best) || score > best.Score) bestByAim[aim] = proposal;
                }
                finally { actor.NativeDirection=previousDirection; }
            }
            candidates.AddRange(bestByAim.Values);
        }
        return Finish();
    }

    private static double Confidence(JsonElement effect)
    {
        double probability = effect.TryGetProperty("probability", out var p) && p.ValueKind == JsonValueKind.Number
            ? Math.Clamp(p.GetDouble(), 0, 100) / 100.0 : 0;
        string confidence = Text(effect, "confidence");
        return probability * (confidence == "known" && !Flag(effect, "conditional") && !Flag(effect, "triggered") && !Flag(effect, "fromState") ? 1 : confidence is "known" or "conditional" ? PartialConfidence : 0);
    }

    private static double Value(JsonElement support, JsonElement[] effects, JsonElement[] summons, Fighter? target,
        Fighter actor, IReadOnlyDictionary<long, JsonElement> rawActors, IReadOnlyList<Fighter> fighters,
        int from, int aim, int castCount, int replacementBreed)
    {
        double value = 0;
        // Multiple native support rows can heal the same recipient. Track
        // their expected credited amounts so later rows cannot reward health
        // that is already covered by earlier rows of this cast.
        var creditedHealing = new Dictionary<long, double>();
        string relation = target == null ? "emptyCell" : target.Id == actor.Id ? "self" : target.TeamId == actor.TeamId ? "ally" : "enemy";
        // A role bonus ranks only real authored summon capabilities; it is not
        // a prediction of an invented creature's HP, spells or future damage.
        bool summonAim = replacementBreed > 0
            ? target != null && Int(rawActors[target.Id], "monsterRef") == replacementBreed
            : target == null || target.Id == actor.Id && Names(support, "aimKinds", "self")
                || target != null && Flag(support, "requiresNativeRecipient") && Names(support, "aimKinds", relation);
        if (summonAim)
            foreach (var summon in summons.Where(s => Int(s, "reference") > 0
                && Text(s, "benefit") is "beneficial" or "harmful"))
            {
                double sign = Text(summon, "benefit") == "beneficial" ? 1 : -1;
                double duplicate = 1;
                if (sign > 0 && support.TryGetProperty("facts", out var facts)
                    && Array(facts, "ownedLiving").Any(a => Int(a, "reference") == Int(summon, "reference"))) duplicate = 0.5;
                value += sign * (40 + actor.Level * 0.5) * Confidence(summon) * duplicate / (1 + castCount);
            }
        foreach (var effect in effects)
        {
            var geometry=NativeEffectAmounts.Geometry(effect,true);
            bool wrapped=effect.TryGetProperty("nativeHealthGeometry",out _);
            bool hasCenter=geometry.TryGetProperty("nativeAreaCenterOnCaster",out var nativeCenter);
            bool hasRadius=geometry.TryGetProperty("nativeAreaUseTargetRadius",out var nativeRadius);
            if((hasCenter||hasRadius)&&(!hasCenter||!hasRadius
                ||nativeCenter.ValueKind is not (JsonValueKind.True or JsonValueKind.False)
                ||nativeRadius.ValueKind is not (JsonValueKind.True or JsonValueKind.False)
                ||nativeCenter.GetBoolean()==nativeRadius.GetBoolean()))
                throw new ArgumentException("Incomplete native support area anchor/radius contract");
            var recipients = target == null ? Enumerable.Empty<Fighter>() : new[] { target }.AsEnumerable();
            if (geometry.TryGetProperty(wrapped?"nativeInArea":"inArea", out var inArea) && inArea.ValueKind == JsonValueKind.False)
                recipients = fighters.Where(f => f.IsAlive);
            else if(geometry.TryGetProperty("nativeDirectionalArea",out var directionalDescriptor))
            {
                var native=NativeDirectionalArea.Parse(directionalDescriptor);
                if(!hasCenter||!hasRadius||native.CenterOnCaster!=nativeCenter.GetBoolean()
                    ||native.UseTargetRadius!=nativeRadius.GetBoolean())
                    throw new ArgumentException("Conflicting native support area anchor/radius contract");
                recipients=fighters.Where(f=>f.IsAlive&&native.Contains(MapGeometry.Context.Cells[native.CenterOnCaster?from:aim],
                    MapGeometry.Context.Cells[native.CenterOnCaster?aim:from],actor.NativeDirection,
                    MapGeometry.Context.Cells[f==actor?from:f.CellId],native.UseTargetRadius?f.NativePhysicalRadius:0));
            }
            else if (geometry.TryGetProperty("fixedCells", out var offsets) && offsets.ValueKind == JsonValueKind.Array)
            {
                var center = MapGeometry.CellToPoint(hasCenter&&nativeCenter.GetBoolean()?from:aim);
                var area = offsets.EnumerateArray().Where(p => p.ValueKind == JsonValueKind.Array && p.GetArrayLength() == 2)
                    .Select(p => (X: center.X + p[0].GetInt32(), Y: center.Y + p[1].GetInt32())).ToHashSet();
                if(hasCenter)
                    recipients=fighters.Where(f=>
                    {
                        if(!f.IsAlive)return false;
                        int radius=nativeRadius.GetBoolean()?f.NativePhysicalRadius:0;
                        if(radius is <-128 or >127)return false;
                        radius=Math.Max(0,radius);var point=MapGeometry.CellToPoint(f==actor?from:f.CellId);
                        return area.Any(p=>Math.Abs((long)point.X-p.X)<=radius&&Math.Abs((long)point.Y-p.Y)<=radius);
                    });
                else recipients = fighters.Where(f => f.IsAlive && MonsterTactics.FootprintAt(f, f == actor ? from : f.CellId)
                        .Where(MapGeometry.IsValid).Any(c => area.Contains(MapGeometry.CellToPoint(c))));
            }
            foreach (var recipient in recipients)
            {
                if (!rawActors.TryGetValue(recipient.Id, out var raw)) continue;
                relation = recipient.Id == actor.Id ? "self" : recipient.TeamId == actor.TeamId ? "ally" : "enemy";
                if (!Names(effect, "targets", relation)) continue;
                string benefit = Text(effect, "benefit"), kind = Text(effect, "kind");
                bool beneficial = benefit == "beneficial", harmful = benefit == "harmful";
                if (!beneficial && !harmful) continue;
                double sign = relation == "enemy" ? (harmful ? 1 : -1) : (beneficial ? 1 : -1);
                double weight = Confidence(effect);
                if (weight <= 0) continue;
                if (kind is "add_state" or "remove_state")
                {
                    int state = Int(effect, "stateId");
                    var existing = Array(raw, "states").Where(s => Int(s, "reference") == state).ToArray();
                    bool present = existing.Length > 0 || Array(effect, "presentOn").Any(a => a.ValueKind == JsonValueKind.Number && a.GetInt64() == recipient.Id);
                    bool increaseProven = Array(effect, "increaseOn").Any(a => a.ValueKind == JsonValueKind.Number && a.GetInt64() == recipient.Id);
                    bool removable = !effect.TryGetProperty("removableOn", out _) || Array(effect, "removableOn").Any(a => a.ValueKind == JsonValueKind.Number && a.GetInt64() == recipient.Id);
                    // Presence and level are distinct: level zero can still be
                    // a real native buff. Existing states earn additional value
                    // only from a source-attested stacking increase for this target.
                    if (state <= 0 || kind == "add_state" && present && !increaseProven || kind == "remove_state" && (!present || !removable)) continue;
                    value += sign * 16 * weight;
                }
                else if (kind == "heal")
                {
                    double amount = Math.Max(0, Int(effect, "amount"));
                    if (Flag(effect, "percent"))
                    {
                        if (Text(effect, "percentBase") != "maximum_hp") continue;
                        amount = recipient.MaxHP * amount / 100.0;
                    }
                    double missing = Math.Max(0, (double)recipient.MaxHP - recipient.CurrentHP);
                    double expected = Math.Min(missing, amount) * weight;
                    double credited = Math.Min(Math.Max(0, missing - creditedHealing.GetValueOrDefault(recipient.Id)), expected);
                    creditedHealing[recipient.Id] = creditedHealing.GetValueOrDefault(recipient.Id) + credited;
                    value += sign * credited * (recipient.CurrentHP * 2L < recipient.MaxHP ? 1.5 : 1);
                }
                else if (kind is "stat_gain" or "stat_loss")
                {
                    if (effect.TryGetProperty("amountKnown", out var known) && known.ValueKind == JsonValueKind.False) continue;
                    double amount = Math.Abs((double)Int(effect, "amount"));
                    int stat = Int(effect, "statId", -1);
                    if (Flag(effect, "percent"))
                    {
                        if (!raw.TryGetProperty("stats", out var stats) || !stats.TryGetProperty(stat.ToString(), out var current)) continue;
                        amount = Math.Abs(current.GetDouble() * amount / 100.0);
                    }
                    if (stat == 2) amount = Math.Min(amount, Math.Max(0, kind == "stat_loss" ? recipient.CurrentAP : recipient.MaxAP - recipient.CurrentAP));
                    if (stat == 3) amount = Math.Min(amount, Math.Max(0, kind == "stat_loss" ? recipient.CurrentMP : recipient.MaxMP - recipient.CurrentMP));
                    value += sign * Math.Min(40, amount * (stat == 2 ? 20 : stat == 3 ? 12 : 1)) * weight;
                }
            }
        }
        return value;
    }
}
