//! Directed encounter components over the exact published terrain. The packed
//! projection is immutable, portable and owned by the caller, not the engine.
use crate::engine::NativeError;
use crate::geometry::{checked_point, published_graph, GeometryDocument, Point};
use anyhow::{ensure, Context, Result};
use sha2::{Digest, Sha256};
use std::collections::HashMap;

const MAGIC: &[u8; 4] = b"EC01";
const LIMIT: usize = 8 * 1024 * 1024;
const HEADER: usize = 48; // magic, source digest, map, vertex count, edge count
const POINT: usize = 10; // signed x, y, z
const SELECTED: u8 = 0;
const OUTSIDE: u8 = 1;
const AMBIGUOUS: u8 = 2;
const EXCLUDED: u8 = 3;

fn size(n: usize, m: usize) -> Result<usize> {
    ensure!(
        n <= LIMIT / POINT && m <= LIMIT / 8,
        "Oversized encounter graph"
    );
    let total = HEADER + n * POINT + 8 * (n + 1 + m);
    ensure!(total <= LIMIT, "Oversized encounter graph");
    Ok(total)
}

fn put_point(out: &mut Vec<u8>, p: Point) {
    out.extend_from_slice(&(p[0] as i32).to_be_bytes());
    out.extend_from_slice(&(p[1] as i32).to_be_bytes());
    out.extend_from_slice(&(p[2] as i16).to_be_bytes());
}

// Offsets followed by destination indices in each direction. Duplicate edges
// in source JSON are harmless for reachability, and never create new vertices.
fn pack(
    map: i32,
    digest: &[u8; 32],
    cells: &[Point],
    edges: impl Iterator<Item = (Point, Point)>,
) -> Result<Vec<u8>> {
    let n = cells.len();
    size(n, 0)?;
    let mut ids = HashMap::with_capacity(n);
    for (i, &p) in cells.iter().enumerate() {
        checked_point(p)?;
        ids.insert(p, i as u32);
    }
    let mut arcs = Vec::new();
    for (a, b) in edges {
        let i = *ids.get(&a).context("Missing edge origin")?;
        let j = *ids.get(&b).context("Missing edge destination")?;
        ensure!(
            (a[0] - b[0]).abs() + (a[1] - b[1]).abs() == 1,
            "Nonadjacent edge"
        );
        size(n, arcs.len() + 1)?;
        arcs.push([i, j]);
    }
    let mut out = Vec::with_capacity(size(n, arcs.len())? + 1);
    out.extend_from_slice(MAGIC);
    out.extend_from_slice(digest);
    out.extend_from_slice(&map.to_be_bytes());
    out.extend_from_slice(&(n as u32).to_be_bytes());
    out.extend_from_slice(&(arcs.len() as u32).to_be_bytes());
    for &p in cells {
        put_point(&mut out, p);
    }
    for from in [0, 1] {
        let mut offsets = vec![0u32; n + 1];
        for pair in &arcs {
            offsets[pair[from] as usize + 1] += 1;
        }
        for i in 0..n {
            offsets[i + 1] += offsets[i];
        }
        for value in &offsets {
            out.extend_from_slice(&value.to_be_bytes());
        }
        let mut targets = vec![0u32; arcs.len()];
        for pair in &arcs {
            let cursor = &mut offsets[pair[from] as usize];
            targets[*cursor as usize] = pair[1 - from];
            *cursor += 1;
        }
        for value in targets {
            out.extend_from_slice(&value.to_be_bytes());
        }
    }
    Ok(out)
}

fn prepare(map: i32, digest: &[u8; 32], raw: Option<&[u8]>) -> Result<Vec<u8>> {
    if let Some(graph) = published_graph(map, digest) {
        return pack(map, digest, &graph.cells, graph.edges.iter());
    }
    // A missing resident graph is a normal cache miss. Never request database
    // I/O or reconstruct a map from Python objects just for this optimization.
    let Some(raw) = raw else {
        return Ok(Vec::new());
    };
    ensure!(
        &Sha256::digest(raw)[..] == digest,
        "Encounter source mismatch"
    );
    let doc: GeometryDocument = serde_json::from_slice(raw)?;
    ensure!(doc.map_id == map, "Encounter map mismatch");
    size(doc.cells.len(), doc.edges.len())?;
    let mut cells: Vec<Point> = doc.cells.into_iter().map(|p| p.map(i64::from)).collect();
    cells.sort_unstable();
    cells.dedup();
    pack(
        map,
        digest,
        &cells,
        doc.edges
            .into_iter()
            .map(|[a, b]| (a.map(i64::from), b.map(i64::from))),
    )
}

fn word(bytes: &[u8], i: usize) -> usize {
    // Callers have checked the complete section length.
    u32::from_be_bytes(bytes[4 * i..4 * i + 4].try_into().unwrap()) as usize
}

struct Arcs<'a> {
    offsets: &'a [u8],
    targets: &'a [u8],
}

impl<'a> Arcs<'a> {
    fn parse(bytes: &'a [u8], n: usize, m: usize) -> Result<Self> {
        let (offsets, targets) = bytes.split_at(4 * (n + 1));
        ensure!(
            word(offsets, 0) == 0 && word(offsets, n) == m,
            "Invalid encounter offsets"
        );
        ensure!(
            (0..n).all(|i| word(offsets, i) <= word(offsets, i + 1)),
            "Invalid encounter range"
        );
        ensure!(
            (0..m).all(|i| word(targets, i) < n),
            "Invalid encounter destination"
        );
        Ok(Self { offsets, targets })
    }

    fn reach(&self, origin: usize, allowed: &[bool]) -> Vec<bool> {
        let mut seen = vec![false; allowed.len()];
        let mut work = vec![origin];
        seen[origin] = true;
        while let Some(i) = work.pop() {
            for edge in word(self.offsets, i)..word(self.offsets, i + 1) {
                let j = word(self.targets, edge);
                if allowed[j] && !seen[j] {
                    seen[j] = true;
                    work.push(j);
                }
            }
        }
        seen
    }
}

fn query(map: i32, digest: &[u8; 32], bytes: &[u8], origin: Point) -> Result<Vec<u8>> {
    checked_point(origin)?;
    ensure!(
        bytes.len() >= HEADER
            && &bytes[..4] == MAGIC
            && &bytes[4..36] == digest
            && bytes[36..40] == map.to_be_bytes(),
        "Wrong encounter projection"
    );
    let (n, m) = (word(bytes, 10), word(bytes, 11));
    ensure!(bytes.len() == size(n, m)?, "Truncated encounter projection");
    let (cells, arcs) = bytes[HEADER..].split_at(n * POINT);
    let (forward, reverse) = arcs.split_at(arcs.len() / 2);
    let outgoing = Arcs::parse(forward, n, m)?;
    let incoming = Arcs::parse(reverse, n, m)?;
    let mut point = Vec::with_capacity(POINT);
    put_point(&mut point, origin);
    let Some(start) = cells
        .chunks_exact(POINT)
        .position(|p| p == point.as_slice())
    else {
        return Ok(vec![OUTSIDE]);
    };
    let mutual = |allowed: &mut [bool]| {
        let f = outgoing.reach(start, allowed);
        let b = incoming.reach(start, allowed);
        for i in 0..n {
            allowed[i] = f[i] && b[i];
        }
    };
    let mut keep = vec![true; n];
    mutual(&mut keep);
    let mut ambiguous = Vec::new();
    // Sorted coordinates keep each XY column contiguous. Only floors inside
    // the first strong component participate in ambiguity detection.
    let mut i = 0;
    while i < n {
        let xy = &cells[i * POINT..i * POINT + 8];
        let mut end = i + 1;
        while end < n && &cells[end * POINT..end * POINT + 8] == xy {
            end += 1;
        }
        if end > i + 1 && keep[i..end].iter().filter(|&&v| v).count() > 1 {
            if (i..end).contains(&start) {
                return Ok(vec![AMBIGUOUS]);
            }
            keep[i..end].fill(false);
            ambiguous.extend_from_slice(xy);
        }
        i = end;
    }
    if !ambiguous.is_empty() {
        mutual(&mut keep);
    }
    // Encoding the smaller side lets dense components retain Python's existing
    // coordinate tuples. Include the full selected count even for an empty
    // complement so a truncated reply cannot silently add or remove cells.
    let count = keep.iter().filter(|&&selected| selected).count();
    let complement = count > n / 2;
    let emitted = count.min(n - count);
    let mut output = Vec::with_capacity(10 + emitted * POINT + ambiguous.len());
    output.push(if complement { EXCLUDED } else { SELECTED });
    output.extend_from_slice(&(count as u32).to_be_bytes());
    output.extend_from_slice(&((ambiguous.len() / 8) as u32).to_be_bytes());
    output.extend_from_slice(&ambiguous);
    for (p, selected) in cells.chunks_exact(POINT).zip(keep) {
        if selected != complement {
            output.extend_from_slice(p);
        }
    }
    Ok(output)
}

pub fn call(op: u32, buffers: &[&[u8]], integers: &[i64]) -> Result<Vec<u8>, NativeError> {
    let run = || -> Result<Vec<u8>> {
        let digest: &[u8; 32] = buffers
            .first()
            .copied()
            .context("Missing encounter source")?
            .try_into()
            .map_err(|_| anyhow::anyhow!("Invalid encounter digest"))?;
        let map = i32::try_from(*integers.first().context("Missing encounter map")?)?;
        ensure!(map > 0, "Invalid encounter map");
        match (op, buffers, integers) {
            (110, [_], [_]) => prepare(map, digest, None),
            (110, [_, raw], [_]) => prepare(map, digest, Some(raw)),
            (111, [_, packed], [_, x, y, z]) => query(map, digest, packed, [*x, *y, *z]),
            _ => anyhow::bail!("Invalid encounter operation"),
        }
    };
    run().map_err(|e| NativeError::new("invalid", e.to_string()))
}
