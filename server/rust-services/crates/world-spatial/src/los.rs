//! Immutable, publication-scoped LOS programs and ordered topology columns.
//! A query holds an Arc while rasterizing, so eviction never blocks live actors.
use crate::{engine::NativeError, los_program::Program};
use std::{
    collections::{HashMap, HashSet, VecDeque},
    sync::{Arc, Mutex},
};

type Point = (i32, i32);
type Surface = (i32, i32, bool);
type Result<T> = std::result::Result<T, NativeError>;

pub(crate) struct Columns {
    index: HashMap<Point, u32>,
    stacks: Vec<Box<[Surface]>>,
}

fn invalid() -> NativeError {
    NativeError::new("invalid", "Invalid static LOS projection")
}

fn word(bytes: &[u8]) -> u32 {
    u32::from_le_bytes(bytes[..4].try_into().unwrap())
}

impl Columns {
    pub(crate) fn get(&self, xy: Point) -> Option<&[Surface]> {
        self.stacks
            .get(*self.index.get(&xy)? as usize)
            .map(AsRef::as_ref)
    }

    // Each distinct surface stack appears once, in original Vz order.
    fn decode(points: &[u8], mut data: &[u8]) -> Result<Self> {
        if points.len() % 12 != 0 || points.len() > 12 * 1_000_000 || data.len() > 16 * 1024 * 1024
        {
            return Err(invalid());
        }
        let mut stacks = Vec::new();
        while !data.is_empty() {
            if data.len() < 4 || stacks.len() >= points.len() / 12 {
                return Err(invalid());
            }
            let count = word(data) as usize;
            data = &data[4..];
            if count > data.len() / 9 {
                return Err(invalid());
            }
            let mut stack = Vec::with_capacity(count);
            for row in data[..count * 9].chunks_exact(9) {
                if row[8] > 1 {
                    return Err(invalid());
                }
                stack.push((word(row) as i32, word(&row[4..]) as i32, row[8] == 1));
            }
            stacks.push(stack.into_boxed_slice());
            data = &data[count * 9..];
        }
        let mut index = HashMap::with_capacity(points.len() / 12);
        for row in points.chunks_exact(12) {
            let xy = (word(row) as i32, word(&row[4..]) as i32);
            let stack = word(&row[8..]);
            if stack as usize >= stacks.len() || index.insert(xy, stack).is_some() {
                return Err(invalid());
            }
        }
        Ok(Self { index, stacks })
    }

    #[cfg(test)]
    pub(crate) fn fixture(rows: &[(Point, &[Surface])]) -> Self {
        Self {
            index: rows
                .iter()
                .enumerate()
                .map(|(i, (xy, _))| (*xy, i as u32))
                .collect(),
            stacks: rows.iter().map(|(_, s)| (*s).into()).collect(),
        }
    }
}

struct Scene {
    columns: Columns,
    program: Program,
}

struct Registry {
    next: i64,
    scenes: VecDeque<(i64, Arc<Scene>)>,
}

static REGISTRY: Mutex<Registry> = Mutex::new(Registry {
    next: 1,
    scenes: VecDeque::new(),
});

fn lookup(id: i64) -> Result<Option<Arc<Scene>>> {
    let mut registry = REGISTRY.lock().map_err(|_| invalid())?;
    let Some(idx) = registry.scenes.iter().position(|(key, _)| *key == id) else {
        return Ok(None);
    };
    let entry = registry.scenes.remove(idx).ok_or_else(invalid)?;
    let scene = Arc::clone(&entry.1);
    registry.scenes.push_back(entry);
    Ok(Some(scene))
}

fn points(raw: &[u8], max: usize) -> Result<HashSet<Point>> {
    if raw.len() % 8 != 0 || raw.len() > max * 8 {
        return Err(invalid());
    }
    Ok(raw
        .chunks_exact(8)
        .map(|row| (word(row) as i32, word(&row[4..]) as i32))
        .collect())
}

// One sealed, stationary origin. Both native rays must succeed even when
// the first is clear. Never retain the caller's arena or live QI blockers.
fn forward(
    scene: &Scene,
    source: [i32; 3],
    targets: &[u8],
    terrain: &[u8],
    obstacles: &[u8],
) -> Result<Vec<u8>> {
    if targets.is_empty() || targets.len() % 16 != 0 || targets.len() > 64 * 16 {
        return Err(invalid());
    }
    let mut permitted = points(terrain, 4096)?;
    for blocked in points(obstacles, 512)? {
        permitted.remove(&blocked);
    }
    let [sx, sy, sz] = source;
    let mut results = Vec::with_capacity(targets.len() / 16);
    for row in targets.chunks_exact(16) {
        let tx = word(row) as i32;
        let ty = word(&row[4..]) as i32;
        let mut clear = false;
        for z in row[8..].chunks_exact(4) {
            let q = [sx, sy, sz, tx, ty, word(z) as i32];
            let (visible, probes) = scene.program.run(q, &scene.columns)?;
            clear |= visible && probes.iter().all(|xy| permitted.contains(xy));
        }
        results.push(u8::from(clear));
    }
    Ok(results)
}

pub fn call(op: u32, buffers: &[&[u8]], integers: &[i64]) -> Result<Vec<u8>> {
    match (op, buffers, integers) {
        (100, [program, points, stacks], []) => {
            let scene = Arc::new(Scene {
                program: Program::decode(program)?,
                columns: Columns::decode(points, stacks)?,
            });
            let mut registry = REGISTRY.lock().map_err(|_| invalid())?;
            let id = registry.next;
            registry.next = id.checked_add(1).ok_or_else(invalid)?;
            registry.scenes.push_back((id, scene));
            // Match the number of simultaneously loaded Python topologies.
            if registry.scenes.len() > 4 {
                let retired = registry.scenes.pop_front();
                drop(registry);
                drop(retired);
            }
            Ok(id.to_le_bytes().to_vec())
        }
        (101, [], [id, coords @ ..]) if coords.len() == 6 => {
            let mut q = [0; 6];
            for (i, &v) in coords.iter().enumerate() {
                q[i] = i32::try_from(v).map_err(|_| invalid())?;
                if i % 3 == 2 && i16::try_from(v).is_err() {
                    return Err(invalid());
                }
            }
            let Some(scene) = lookup(*id)? else {
                // Retired handles are never recycled. Empty requests a reload.
                return Ok(Vec::new());
            };
            let (visible, probes) = scene.program.run(q, &scene.columns)?;
            let mut result = Vec::with_capacity(2 + 8 * probes.len());
            result.push(u8::from(visible));
            for (x, y) in probes {
                result.extend_from_slice(&x.to_le_bytes());
                result.extend_from_slice(&y.to_le_bytes());
            }
            Ok(result)
        }
        (102, [targets, terrain, obstacles], [id, x, y, z]) => {
            let source = [
                i32::try_from(*x).map_err(|_| invalid())?,
                i32::try_from(*y).map_err(|_| invalid())?,
                i16::try_from(*z).map_err(|_| invalid())? as i32,
            ];
            let Some(scene) = lookup(*id)? else {
                return Ok(Vec::new());
            };
            forward(&scene, source, targets, terrain, obstacles)
        }
        _ => Err(invalid()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn forward_checks_both_elevations_and_the_current_domain() {
        let scene = Scene {
            columns: Columns::fixture(&[((1, 0), &[(0, 0, true)])]),
            program: Program::decode(
                br#"[
                ["aload",0],["constant",2147483647],["putfield","bnU"],
                ["aload",0],["constant",1],["constant",0],["constant",1],["invokevirtual","m"],
                ["ifeq",15],["aload",0],["invokevirtual","bfX"],["ifeq",15],
                ["aload",0],["getfield","bnT"],["ireturn"],["constant",0],["ireturn"]
                ]"#,
            )
            .unwrap(),
        };
        let terrain = [1i32, 0].map(i32::to_le_bytes).concat();
        let rows = [2i32, 0, 0, 6, 3, 0, 0, 0].map(i32::to_le_bytes).concat();
        let test = |targets: &[u8], domain: &[u8], blocked: &[u8]| {
            forward(&scene, [0; 3], targets, domain, blocked)
        };
        assert_eq!(test(&rows, &terrain, &[]).unwrap(), [1, 0]);
        assert_eq!(test(&rows, &terrain, &terrain).unwrap(), [0, 0]);
        assert_eq!(test(&rows, &[], &[]).unwrap(), [0, 0]);
        // The same XY is an endpoint for row one and a probe for row two.
        // A point target moving between these rows never blocks its own ray.
        let relocated = [1i32, 0, 0, 6, 2, 0, 0, 6].map(i32::to_le_bytes).concat();
        assert_eq!(test(&relocated, &terrain, &[]).unwrap(), [1, 1]);
        assert_eq!(test(&relocated, &terrain, &terrain).unwrap(), [1, 0]);
        let invalid = [2i32, 0, 1, 32768].map(i32::to_le_bytes).concat();
        assert!(test(&invalid, &terrain, &[]).is_err());
        assert!(test(&rows[1..], &terrain, &[]).is_err());
        assert!(test(&rows, &terrain[1..], &[]).is_err());
        assert!(test(&[0; 65 * 16], &terrain, &[]).is_err());
    }

    #[test]
    fn rejects_incomplete_and_unknown_columns() {
        assert!(Columns::decode(&[0; 11], &[0; 4]).is_err());
        assert!(Columns::decode(&[0; 12], &[1, 0, 0, 0]).is_err());
        assert!(Columns::decode(&[0; 12], &[]).is_err());
        assert!(Columns::decode(&[0; 24], &[0; 4]).is_err());
        assert!(call(101, &[], &[1, 0, 0, 32768, 1, 1, 0]).is_err());
        assert!(call(101, &[], &[-1, 0, 0, 0, 1, 1, 0]).unwrap().is_empty());
    }
}
