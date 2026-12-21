//! Batch XY membership for one already resolved native effect area.
//! Python retains actor order, availability, relations and selector authority.
use crate::engine::NativeError;

const MEMBERSHIP: u32 = 120;
const MAX_ROWS: usize = 4096;

fn invalid(message: &'static str) -> NativeError {
    NativeError::new("invalid", message)
}

fn xy(record: &[u8]) -> (i64, i64) {
    let x = i32::from_be_bytes([record[0], record[1], record[2], record[3]]);
    let y = i32::from_be_bytes([record[4], record[5], record[6], record[7]]);
    (i64::from(x), i64::from(y))
}

/// Op 120 takes raw area offsets (>ii), ordered actor footprints (>iib)
/// and the center plus native direction vector. Return one byte per actor.
pub fn call(op: u32, buffers: &[&[u8]], integers: &[i64]) -> Result<Vec<u8>, NativeError> {
    let ([points, actors], &[cx, cy, dx, dy]) = (buffers, integers) else {
        return Err(invalid("Missing combat area inputs"));
    };
    if op != MEMBERSHIP
        || points.len() % 8 != 0
        || actors.len() % 9 != 0
        || points.len() > MAX_ROWS * 8
        || actors.len() > MAX_ROWS * 9
        || i32::try_from(cx).is_err()
        || i32::try_from(cy).is_err()
        || !(-1..=1).contains(&dx)
        || !(-1..=1).contains(&dy)
        || (dx == 0 && dy == 0)
    {
        return Err(invalid("Invalid combat area geometry"));
    }
    let mut offsets: Vec<_> = points.chunks_exact(8).map(xy).collect();
    offsets.sort_unstable();
    let mut result = Vec::with_capacity(actors.len() / 9 + 1);
    for actor in actors.chunks_exact(9) {
        let (x, y) = xy(actor);
        let (x, y) = (x - cx, y - cy);
        // ana.o uses the transpose, including diagonal self-facing. Apply
        // the square footprint in local coordinates after the transform.
        let (x, y) = (dx * x + dy * y, -dy * x + dx * y);
        let radius = i64::from((actor[8] as i8).max(0));
        let first = offsets.partition_point(|&(a, _)| a < x - radius);
        let inside = offsets[first..]
            .iter()
            .take_while(|&&(a, _)| a <= x + radius)
            .any(|&(_, b)| (b - y).abs() <= radius);
        result.push(u8::from(inside));
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rows(actors: &[(i32, i32, i8)]) -> Vec<u8> {
        let mut bytes = Vec::new();
        for &(x, y, radius) in actors {
            bytes.extend(x.to_be_bytes());
            bytes.extend(y.to_be_bytes());
            bytes.push(radius as u8);
        }
        bytes
    }

    #[test]
    fn transposes_before_radius_and_preserves_order() {
        let points = [2_i32, 0, 0, 0, 2, 0].map(i32::to_be_bytes).concat();
        let actors = rows(&[(1, -1, 0), (2, -2, 0), (1, 0, 1), (1, 0, -128), (1, -1, 0)]);
        assert_eq!(
            call(120, &[&points, &actors], &[0, 0, 1, -1]).unwrap(),
            [1, 0, 1, 0, 1]
        );
        assert_eq!(call(120, &[&[], &actors], &[0, 0, 1, 0]).unwrap(), [0; 5]);
    }

    #[test]
    fn widened_coordinates_and_rejected_wire_shapes() {
        let actors = rows(&[(i32::MIN, i32::MIN, 127), (i32::MAX, i32::MAX, -1)]);
        let args = [i64::from(i32::MAX), i64::from(i32::MAX), -1, -1];
        assert_eq!(call(120, &[&[0; 8], &actors], &args).unwrap(), [0, 1]);
        assert!(call(121, &[&[], &actors], &args).is_err());
        assert!(call(120, &[&[], &actors], &[0, 0, 0, 0]).is_err());
        assert!(call(120, &[&[], &actors], &[0, 0, 2, 0]).is_err());
        assert!(call(120, &[&[], &actors], &[i64::MAX, 0, 1, 0]).is_err());
        assert!(call(120, &[&[], &actors[1..]], &args).is_err());
        assert!(call(120, &[&[0; 7], &actors], &args).is_err());
        assert!(call(120, &[&[], &vec![0; 9 * (MAX_ROWS + 1)]], &args).is_err());
        assert!(call(120, &[&[]], &args).is_err());
    }
}
