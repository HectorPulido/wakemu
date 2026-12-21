//! Public ctE12608 groups. World owns membership, eligibility and world identity.
use crate::engine::NativeError;
use crate::wire_codec::MAX_BYTES;

const APPEARANCE_BASE: usize = 96; // format 11, excluding name, roster and optional property
const ENTRY_HEADER: usize = 11;
const VISIBLE: u8 = 1;
const ACTION_ONLY: u8 = 2;

fn invalid(message: &'static str) -> NativeError {
    NativeError::new("invalid_npc_scene", message)
}

fn take<'a>(input: &mut &'a [u8], size: usize) -> Result<&'a [u8], NativeError> {
    if size > input.len() {
        return Err(invalid("Truncated NPC scene"));
    }
    let (value, rest) = input.split_at(size);
    *input = rest;
    Ok(value)
}

struct Actor<'a> {
    id: &'a [u8],
    breed_level: &'a [u8],
    xyz: &'a [u8],
    direction: u8,
    flags: u8,
    name: &'a [u8],
}

impl<'a> Actor<'a> {
    fn read(input: &mut &'a [u8], count: usize) -> Result<Self, NativeError> {
        // >qhhiihBBH, followed by UTF-8 name bytes.
        let fields = take(input, 26)?;
        let name = take(input, u16::from_be_bytes([fields[24], fields[25]]) as usize)?;
        let actor = Self {
            id: &fields[..8],
            breed_level: &fields[8..12],
            xyz: &fields[12..22],
            direction: fields[22],
            flags: fields[23],
            name,
        };
        if fields[0] & 0x80 == 0
            || i16::from_be_bytes([fields[10], fields[11]]) <= 0
            || actor.direction > 7
            || actor.flags & !(VISIBLE | ACTION_ONLY) != 0
            || name.is_empty()
            || std::str::from_utf8(name).is_err()
            || actor.size(count) > u16::MAX as usize
        {
            return Err(invalid("Invalid public NPC appearance"));
        }
        Ok(actor)
    }

    fn size(&self, count: usize) -> usize {
        let extra = if self.flags & ACTION_ONLY != 0 { 4 } else { 0 };
        APPEARANCE_BASE + self.name.len() + count * 4 + extra
    }

    fn write(&self, out: &mut Vec<u8>, group: &[u8], world: &[u8], roster: &[u8]) {
        let count = roster.len() / 4;
        out.push(1);
        out.extend_from_slice(self.id);
        out.extend_from_slice(&(self.size(count) as u16).to_be_bytes());
        out.push(11);
        out.extend_from_slice(self.id);
        out.push(1);
        out.extend_from_slice(&(-1i64).to_be_bytes());
        out.extend_from_slice(&(self.name.len() as u16).to_be_bytes());
        out.extend_from_slice(self.name);
        out.extend_from_slice(&self.breed_level[..2]);
        out.extend_from_slice(self.xyz);
        out.extend_from_slice(world);
        out.extend_from_slice(&[self.direction, 0, 1]);
        out.extend_from_slice(&self.breed_level[2..]);
        out.extend_from_slice(&[0; 3]); // public characteristics and fight section tag
        out.extend_from_slice(&(-1i32).to_be_bytes());
        out.extend_from_slice(&[0, 0, 0, 0, 255, 0]);
        if self.flags & ACTION_ONLY != 0 {
            out.extend_from_slice(&[1, 0, 1, 13, 1]);
        } else {
            out.push(0);
        }
        out.extend_from_slice(group);
        out.extend_from_slice(&(count as u16).to_be_bytes());
        out.extend_from_slice(roster);
        out.extend_from_slice(&[255; 4]); // no sight or aggro override
        out.extend_from_slice(&[0; 23]); // disabled actions, movement, ownership and scale
    }
}

/// One >H group count, then >qqB group/world/count and the original members.
/// Return the standard scene list of independently framed packet bodies.
pub fn call(op: u32, buffers: &[&[u8]], integers: &[i64]) -> Result<Vec<u8>, NativeError> {
    if op != 130 || buffers.len() != 1 || !integers.is_empty() || buffers[0].len() > MAX_BYTES {
        return Err(invalid("Invalid NPC scene request"));
    }
    let mut input = buffers[0];
    let groups = u16::from_be_bytes(take(&mut input, 2)?.try_into().unwrap());
    let mut out = (groups as u32).to_be_bytes().to_vec();
    let mut roster = Vec::new();
    let mut actors: Vec<Actor<'_>> = Vec::new();
    for _ in 0..groups {
        let group = take(&mut input, 8)?;
        let world = take(&mut input, 8)?;
        let count = take(&mut input, 1)?[0] as usize;
        if !(1..=127).contains(&count)
            || i64::from_be_bytes(group.try_into().unwrap()) <= 0
            || i64::from_be_bytes(world.try_into().unwrap()) <= 0
        {
            return Err(invalid("Invalid NPC scene group"));
        }
        roster.clear();
        actors.clear();
        for _ in 0..count {
            let actor = Actor::read(&mut input, count)?;
            if actors.iter().any(|a| a.id == actor.id) {
                return Err(invalid("Duplicate NPC identity in group"));
            }
            if actor.flags & VISIBLE != 0 {
                roster.extend_from_slice(actor.breed_level);
            }
            actors.push(actor);
        }
        let visible = roster.len() / 4;
        let body_size = 2 + actors
            .iter()
            .filter(|a| a.flags & VISIBLE != 0)
            .map(|a| ENTRY_HEADER + a.size(visible))
            .sum::<usize>();
        if out.len() + 4 + body_size > MAX_BYTES {
            return Err(invalid("NPC scene exceeds binary output limit"));
        }
        out.try_reserve(4 + body_size + 1)
            .map_err(|_| invalid("Cannot reserve NPC scene output"))?;
        out.extend_from_slice(&(body_size as u32).to_be_bytes());
        out.extend_from_slice(&[0, visible as u8]);
        for actor in actors.iter().filter(|a| a.flags & VISIBLE != 0) {
            actor.write(&mut out, group, world, &roster);
        }
    }
    if !input.is_empty() {
        return Err(invalid("Trailing NPC scene bytes"));
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample() -> Vec<u8> {
        let mut input = vec![0, 1];
        input.extend_from_slice(&i64::MAX.to_be_bytes());
        input.extend_from_slice(&1134i64.to_be_bytes());
        input.push(2);
        for (id, flags) in [(i64::MIN, 3u8), (-22, 0)] {
            input.extend_from_slice(&id.to_be_bytes());
            input.extend_from_slice(&[0, 7, 0, 4]);
            input.extend_from_slice(&[255; 10]);
            input.extend_from_slice(&[7, flags, 0, 2, 0xc3, 0xb1]);
        }
        input
    }

    #[test]
    fn validates_hidden_members_and_publishes_visible_roster() {
        let mut input = sample();
        let result = call(130, &[&input], &[]).unwrap();
        assert_eq!(&result[..11], &[0, 0, 0, 1, 0, 0, 0, 119, 0, 1, 1]);
        assert_eq!(result.len(), 127);
        assert_eq!(&result[11..19], &i64::MIN.to_be_bytes());
        assert_eq!(&result[19..21], &[0, 106]);
        assert_eq!(&result[81..86], &[1, 0, 1, 13, 1]);
        assert_eq!(&result[94..100], &[0, 1, 0, 7, 0, 4]);
        input[19 + 23] = 0;
        assert_eq!(
            call(130, &[&input], &[]).unwrap(),
            [0, 0, 0, 1, 0, 0, 0, 2, 0, 0]
        );
        input[19 + 28 + 22] = 8;
        assert!(call(130, &[&input], &[]).is_err());
    }

    #[test]
    fn rejects_incomplete_or_inconsistent_scenes() {
        let input = sample();
        for end in 0..input.len() {
            assert!(call(130, &[&input[..end]], &[]).is_err());
        }
        for (offset, value) in [(18, 128), (19, 0), (42, 4), (45, 0xff)] {
            let mut bad = input.clone();
            bad[offset] = value;
            assert!(call(130, &[&bad], &[]).is_err());
        }
        let mut bad = input.clone();
        bad.copy_within(19..27, 47);
        assert!(call(130, &[&bad], &[]).is_err());
        let mut trailing = input;
        trailing.push(0);
        assert!(call(130, &[&trailing], &[]).is_err());
    }
}
