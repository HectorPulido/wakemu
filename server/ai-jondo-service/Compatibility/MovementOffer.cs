using System.Text.Json;
using Jondo.Unity.World.Maps;

namespace Wakfu.Jondo;

/// <summary>Only the first, executable segment of a route is offered to World.</summary>
internal static class MovementOffer
{
    private sealed record Walk(List<int[]> path) { public string type => "move"; }
    private sealed record Portal(int[] destination) { public string type => "portal_travel"; }

    internal static object Create(IReadOnlyList<int> path, CellXYZ[] cells, HashSet<(int, int)> gates)
    {
        int[] XYZ(int i) => new[] { cells[i].X, cells[i].Y, cells[i].Z };
        if (gates.Contains((path[0], path[1]))) return new Portal(XYZ(path[1]));
        var walked = new List<int[]>();
        for (int i = 1; i < path.Count; i++)
        {
            if (gates.Contains((path[i - 1], path[i]))) break;
            walked.Add(XYZ(path[i]));
        }
        return new Walk(walked);
    }

    internal static HashSet<CellXYZ>? Visited(JsonElement native)
    {
        if (native.ValueKind != JsonValueKind.Object
            || !native.TryGetProperty("visitedDestinations", out var entries)) return null;
        var visited = new HashSet<CellXYZ>();
        foreach (var xyz in entries.EnumerateArray())
        {
            if (xyz.GetArrayLength() != 3) throw new ArgumentException("Invalid movement destination");
            visited.Add(new CellXYZ(xyz[0].GetInt32(), xyz[1].GetInt32(), xyz[2].GetInt32()));
        }
        return visited;
    }

    // Intermediate cells can be crossed again. World clears the history on
    // a committed cast, so never impose this restriction on simulated tails.
    internal static bool CanVisit(object action, HashSet<CellXYZ>? visited)
    {
        if (visited == null) return true;
        var xyz = action switch
        {
            Walk walk => walk.path[^1],
            Portal portal => portal.destination,
            _ => null,
        };
        return xyz == null || !visited.Contains(new CellXYZ(xyz[0], xyz[1], xyz[2]));
    }
}
