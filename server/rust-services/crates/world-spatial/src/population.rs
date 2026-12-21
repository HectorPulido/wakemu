//! Count already admitted and located entities, preserving encounter order.
//! Callers own eligibility, the region lookup and any unresolved observations.
use crate::engine::NativeError;
use std::collections::HashMap;

const AGGREGATE: u32 = 140;
const INPUT_BYTES: usize = 3 * size_of::<i64>();
const MAX_ROWS: usize = 4096;

#[derive(Clone, Copy, Debug, Eq, Hash, PartialEq)]
pub enum Kind {
    Plant,
    Monster,
}

impl Kind {
    pub fn name(self) -> &'static str {
        match self {
            Self::Plant => "plant",
            Self::Monster => "monster",
        }
    }
}

#[derive(Debug)]
pub struct FamilyCount {
    pub region: i64,
    pub kind: Kind,
    pub family: i64,
    pub count: usize,
    first: usize,
}

#[derive(Default)]
pub struct Population {
    positions: HashMap<(i64, Kind, i64), usize>,
    counts: Vec<FamilyCount>,
    len: usize,
}

impl Population {
    pub fn add(&mut self, region: i64, kind: Kind, family: i64) {
        let index = *self
            .positions
            .entry((region, kind, family))
            .or_insert_with(|| {
                let index = self.counts.len();
                self.counts.push(FamilyCount {
                    region,
                    kind,
                    family,
                    count: 0,
                    first: self.len,
                });
                index
            });
        self.counts[index].count += 1;
        self.len += 1;
    }

    pub fn into_counts(self) -> Vec<FamilyCount> {
        self.counts
    }
}

/// One fixed-width little-endian (region, kind, family) i64 triple per entity.
/// Return the first input index and multiplicity as two little-endian u32s.
/// Python can retain its own exact keys without receiving them a second time.
pub fn call(op: u32, buffers: &[&[u8]], integers: &[i64]) -> Result<Vec<u8>, NativeError> {
    if op != AGGREGATE || buffers.len() != 1 || !integers.is_empty() {
        return Err(NativeError::new(
            "invalid",
            "Invalid population descriptors",
        ));
    }
    let input = buffers[0];
    if input.len() > MAX_ROWS * INPUT_BYTES || input.len() % INPUT_BYTES != 0 {
        return Err(NativeError::new("invalid", "Invalid population batch size"));
    }
    let mut population = Population::default();
    for row in input.chunks_exact(INPUT_BYTES) {
        let region = i64::from_le_bytes(row[..8].try_into().unwrap());
        if region <= 0 {
            return Err(NativeError::new("invalid", "Unresolved population region"));
        }
        let kind = match i64::from_le_bytes(row[8..16].try_into().unwrap()) {
            0 => Kind::Plant,
            1 => Kind::Monster,
            _ => return Err(NativeError::new("invalid", "Invalid population kind")),
        };
        let family = i64::from_le_bytes(row[16..].try_into().unwrap());
        population.add(region, kind, family);
    }
    let counts = population.into_counts();
    let mut result = Vec::with_capacity(counts.len() * 8 + 1);
    for count in counts {
        result.extend_from_slice(&(count.first as u32).to_le_bytes());
        result.extend_from_slice(&(count.count as u32).to_le_bytes());
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn encode(rows: &[[i64; 3]]) -> Vec<u8> {
        rows.iter()
            .flatten()
            .flat_map(|v| v.to_le_bytes())
            .collect()
    }

    #[test]
    fn population_retains_first_occurrences_and_separates_kinds_and_regions() {
        let input = encode(&[
            [88, 1, i64::MIN],
            [2, 0, 0],
            [88, 0, i64::MIN],
            [88, 1, i64::MIN],
            [2, 1, i64::MIN],
            [2, 0, 0],
            [88, 1, i64::MAX],
        ]);
        let result = crate::wire_codec::call(AGGREGATE, &[&input], &[]).unwrap();
        let expected: Vec<u8> = [0u32, 2, 1, 2, 2, 1, 4, 1, 6, 1]
            .into_iter()
            .flat_map(u32::to_le_bytes)
            .collect();
        assert_eq!(result, expected);
        let mut population = Population::default();
        population.add(7, Kind::Plant, 42);
        population.add(7, Kind::Monster, 42);
        population.add(7, Kind::Plant, 42);
        let counts = population.into_counts();
        assert_eq!(counts[0].kind.name(), "plant");
        assert_eq!(counts[0].count, 2);
        assert_eq!(counts[1].kind.name(), "monster");
        assert_eq!(
            (counts[1].region, counts[1].family, counts[1].count),
            (7, 42, 1)
        );
    }

    #[test]
    fn population_rejects_unresolved_or_incomplete_batches_atomically() {
        assert!(call(AGGREGATE, &[&[]], &[]).unwrap().is_empty());
        assert!(call(AGGREGATE, &[], &[]).is_err());
        assert!(call(AGGREGATE, &[&[], &[]], &[]).is_err());
        assert!(call(AGGREGATE, &[&[]], &[0]).is_err());
        assert!(call(AGGREGATE + 1, &[&[]], &[]).is_err());
        assert!(call(AGGREGATE, &[&[0; INPUT_BYTES - 1]], &[]).is_err());
        for row in [[-1, 0, 1], [0, 1, 1], [1, -1, 1], [1, 2, 1]] {
            let input = encode(&[[1, 0, 1], row]);
            assert!(call(AGGREGATE, &[&input], &[]).is_err());
        }
        let input = encode(&vec![[1, 0, 7]; MAX_ROWS + 1]);
        assert!(call(AGGREGATE, &[&input], &[]).is_err());
        let result = call(AGGREGATE, &[&input[..INPUT_BYTES * MAX_ROWS]], &[]).unwrap();
        assert_eq!(&result[4..], &(MAX_ROWS as u32).to_le_bytes());
    }
}
