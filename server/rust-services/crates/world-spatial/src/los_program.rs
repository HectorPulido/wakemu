//! Interpreter for the integer subset of the published Sf.bfZ raster.
//! Resolve stack slots and validate branch joins once, at publication time.

use crate::{engine::NativeError, los::Columns};
use serde_json::Value;
use std::collections::HashSet;

const MAX_BYTES: usize = 128 * 1024;
const MAX_CODE: usize = 4096;
const MAX_STACK: usize = 32;
const MAX_STEPS: usize = 2_000_000;
const LOCALS: usize = 21;
const FIELDS: &[u8; 10] = b"OPQRSTUVWX";
type Point = (i32, i32);
type Ray = (bool, Vec<Point>);

fn invalid(message: &'static str) -> NativeError {
    NativeError::new("invalid", message)
}

#[derive(Clone, Copy, Debug)]
enum Comparison {
    Eq,
    Ne,
    Lt,
    Le,
    Gt,
    Ge,
}

impl Comparison {
    fn parse(name: &str) -> Option<Self> {
        Some(match name {
            "eq" => Self::Eq,
            "ne" => Self::Ne,
            "lt" => Self::Lt,
            "le" => Self::Le,
            "gt" => Self::Gt,
            "ge" => Self::Ge,
            _ => return None,
        })
    }

    fn test(self, a: i64, b: i64) -> bool {
        match self {
            Self::Eq => a == b,
            Self::Ne => a != b,
            Self::Lt => a < b,
            Self::Le => a <= b,
            Self::Gt => a > b,
            Self::Ge => a >= b,
        }
    }
}

#[derive(Clone, Copy, Debug)]
enum Op {
    Constant(i32),
    Receiver,
    Load(usize),
    Store(usize),
    Get(usize),
    Put(usize),
    Increment(usize, i32),
    Add,
    Sub,
    Mul,
    Shl,
    Ushr,
    Neg,
    Short,
    Jump(usize),
    Compare(Comparison, usize),
    CompareZero(Comparison, usize),
    Step,
    Check,
    Return,
}

fn int(v: &Value) -> Option<i32> {
    v.as_i64()?.try_into().ok()
}

fn local(v: &Value) -> Option<usize> {
    let index = int(v)? as usize;
    (1..LOCALS).contains(&index).then_some(index)
}

fn field(v: &Value) -> Option<usize> {
    let [b'b', b'n', name] = v.as_str()?.as_bytes() else {
        return None;
    };
    FIELDS.iter().position(|c| c == name)
}

impl Op {
    fn parse(row: &Value, length: usize) -> Option<Self> {
        use Op::*;
        let (name, args) = row.as_array()?.split_first()?;
        let target = |v: &Value| {
            let dst = int(v)? as usize;
            (dst < length).then_some(dst)
        };
        Some(match (name.as_str()?, args) {
            ("constant", [v]) => Constant(int(v)?),
            ("aload", [v]) if int(v)? == 0 => Receiver,
            ("iload", [v]) => Load(local(v)?),
            ("istore", [v]) => Store(local(v)?),
            ("iinc", [v, delta]) => Increment(local(v)?, int(delta)?),
            ("getfield", [v]) => Get(field(v)?),
            ("putfield", [v]) => Put(field(v)?),
            ("iadd", []) => Add,
            ("isub", []) => Sub,
            ("imul", []) => Mul,
            ("ishl", []) => Shl,
            ("iushr", []) => Ushr,
            ("ineg", []) => Neg,
            ("i2s", []) => Short,
            ("goto", [v]) => Jump(target(v)?),
            ("invokevirtual", [v]) => match v.as_str()? {
                "m" => Step,
                "bfX" => Check,
                _ => return None,
            },
            ("ireturn", []) => Return,
            (name, [v]) => {
                if let Some(suffix) = name.strip_prefix("if_icmp") {
                    Compare(Comparison::parse(suffix)?, target(v)?)
                } else {
                    CompareZero(Comparison::parse(name.strip_prefix("if")?)?, target(v)?)
                }
            }
            _ => return None,
        })
    }

    fn signature(self) -> (&'static [Slot], Option<Slot>) {
        use Op::*;
        use Slot::*;
        match self {
            Receiver => (&[], Some(This)),
            Constant(_) | Load(_) => (&[], Some(Int)),
            Store(_) | CompareZero(..) | Return => (&[Int], None),
            Get(_) | Check => (&[This], Some(Int)),
            Put(_) => (&[This, Int], None),
            Increment(..) | Jump(_) => (&[], None),
            Add | Sub | Mul | Shl | Ushr => (&[Int, Int], Some(Int)),
            Neg | Short => (&[Int], Some(Int)),
            Compare(..) => (&[Int, Int], None),
            Step => (&[This, Int, Int, Int], Some(Int)),
        }
    }
}

#[derive(Clone, Copy, PartialEq)]
enum Slot {
    This,
    Int,
}

#[derive(Debug)]
pub(crate) struct Program(Vec<(Op, usize)>);

impl Program {
    pub(crate) fn decode(raw: &[u8]) -> Result<Self, NativeError> {
        if raw.len() > MAX_BYTES {
            return Err(invalid("LOS program too large"));
        }
        let rows: Vec<Value> =
            serde_json::from_slice(raw).map_err(|_| invalid("Invalid LOS program JSON"))?;
        if rows.is_empty() || rows.len() > MAX_CODE {
            return Err(invalid("Invalid LOS instruction count"));
        }
        let mut code = Vec::with_capacity(rows.len());
        for row in &rows {
            let op =
                Op::parse(row, rows.len()).ok_or_else(|| invalid("Invalid LOS instruction"))?;
            code.push((op, 0));
        }
        // Every successor must agree on the entire stack, including the receiver.
        // Its value is implicit, so the interpreter never handles object pointers.
        let mut entry = vec![None; code.len()];
        entry[0] = Some(Vec::new());
        let mut pending = vec![0];
        let mut returns = false;
        while let Some(pc) = pending.pop() {
            let mut stack = entry[pc]
                .clone()
                .ok_or_else(|| invalid("Missing LOS entry state"))?;
            let (op, base) = &mut code[pc];
            let (args, result) = op.signature();
            if !stack.ends_with(args) {
                return Err(invalid("Invalid LOS stack operands"));
            }
            *base = stack.len() - args.len();
            stack.truncate(*base);
            stack.extend(result);
            if stack.len() > MAX_STACK {
                return Err(invalid("LOS stack overflow"));
            }
            let mut successor = |dst: usize| -> Result<(), NativeError> {
                match entry.get_mut(dst) {
                    None => return Err(invalid("LOS program falls through")),
                    Some(Some(prev)) if *prev != stack => {
                        return Err(invalid("Invalid LOS stack join"))
                    }
                    Some(Some(_)) => (),
                    Some(slot) => {
                        *slot = Some(stack.clone());
                        pending.push(dst);
                    }
                }
                Ok(())
            };
            match *op {
                Op::Return if *base != 0 => return Err(invalid("Invalid LOS return stack")),
                Op::Return => returns = true,
                Op::Jump(dst) => successor(dst)?,
                Op::Compare(_, dst) | Op::CompareZero(_, dst) => {
                    successor(dst)?;
                    successor(pc + 1)?;
                }
                _ => successor(pc + 1)?,
            }
        }
        if !returns {
            return Err(invalid("No reachable LOS return"));
        }
        Ok(Self(code))
    }

    pub(crate) fn run(&self, q: [i32; 6], columns: &Columns) -> Result<Ray, NativeError> {
        use Op::*;
        if i16::try_from(q[2]).is_err() || i16::try_from(q[5]).is_err() {
            return Err(invalid("Invalid LOS elevation"));
        }
        let mut ray = Raster::new(q, columns);
        // Python keeps iushr unsigned even for a masked shift of zero. Retain
        // that extra bit until an operation with Java int/short wrapping.
        let mut local = [0i64; LOCALS];
        let mut s = [0i64; MAX_STACK];
        let mut pc = 0;
        for _ in 0..MAX_STEPS {
            let (op, i) = self.0[pc];
            pc += 1;
            match op {
                Receiver => (),
                Constant(n) => s[i] = n.into(),
                Load(k) => s[i] = local[k],
                Store(k) => local[k] = s[i],
                Increment(k, n) => local[k] = (local[k] as i32).wrapping_add(n) as i64,
                Get(k) => {
                    ray.require(1 << k)?;
                    s[i] = ray.fields[k];
                }
                Put(k) => {
                    ray.fields[k] = s[i + 1];
                    ray.initialized |= 1 << k;
                }
                Add => s[i] = (s[i] + s[i + 1]) as i32 as i64,
                Sub => s[i] = (s[i] - s[i + 1]) as i32 as i64,
                Mul => s[i] = s[i].wrapping_mul(s[i + 1]) as i32 as i64,
                Shl => s[i] = (s[i] as i32).wrapping_shl(s[i + 1] as u32) as i64,
                Ushr => s[i] = (s[i] as u32).wrapping_shr(s[i + 1] as u32) as i64,
                Neg => s[i] = -s[i] as i32 as i64,
                Short => s[i] = s[i] as i16 as i64,
                Jump(dst) => pc = dst,
                Compare(cmp, dst) => {
                    if cmp.test(s[i], s[i + 1]) {
                        pc = dst
                    }
                }
                CompareZero(cmp, dst) => {
                    if cmp.test(s[i], 0) {
                        pc = dst
                    }
                }
                Step => s[i] = ray.step(s[i + 1], s[i + 2], s[i + 3])? as i64,
                Check => s[i] = ray.check()? as i64,
                Return => return Ok((s[i] != 0, ray.probes)),
            }
        }
        Err(invalid("LOS ray exceeded instruction limit"))
    }
}

struct Raster<'a> {
    columns: &'a Columns,
    endpoints: [Point; 2],
    fields: [i64; 10],
    initialized: u16,
    probes: Vec<Point>,
    seen: HashSet<Point>,
    surfaces_left: usize,
}

impl<'a> Raster<'a> {
    fn new(q: [i32; 6], columns: &'a Columns) -> Self {
        let mut fields = [0; 10];
        fields[..6].copy_from_slice(&q.map(i64::from));
        Self {
            columns,
            endpoints: [(q[0], q[1]), (q[3], q[4])],
            fields,
            initialized: 0x3f, // bnO..bnT are the six input coordinates.
            probes: Vec::new(),
            seen: HashSet::new(),
            surfaces_left: MAX_STEPS,
        }
    }

    fn require(&self, mask: u16) -> Result<(), NativeError> {
        if self.initialized & mask != mask {
            return Err(invalid("Uninitialized LOS field"));
        }
        Ok(())
    }

    fn step(&mut self, x: i64, y: i64, z: i64) -> Result<bool, NativeError> {
        self.require(1 << 6)?;
        if self.fields[6] != i32::MAX as i64 {
            self.require(0x3c0)?;
            if (self.fields[6], self.fields[7]) == (x, y) {
                self.fields[8] = self.fields[8].min(z);
                self.fields[9] = self.fields[9].max(z);
                return Ok(true);
            }
            if !self.check()? {
                return Ok(false);
            }
        }
        self.fields[6..].copy_from_slice(&[x, y, z, z]);
        self.initialized |= 0x3c0;
        Ok(true)
    }

    fn check(&mut self) -> Result<bool, NativeError> {
        self.require(0xc0)?;
        let (Ok(x), Ok(y)) = (i32::try_from(self.fields[6]), i32::try_from(self.fields[7])) else {
            return Ok(false);
        };
        let xy = (x, y);
        let Some(surfaces) = self.columns.get(xy).filter(|s| !s.is_empty()) else {
            return Ok(false);
        };
        self.require(0x300)?;
        if !self.endpoints.contains(&xy) {
            // Keep first-visit order and avoid hashing on short combat rays.
            if self.probes.len() == 16 && self.seen.is_empty() {
                self.seen.extend(self.probes.iter().copied());
            }
            let fresh = if self.seen.is_empty() {
                !self.probes.contains(&xy)
            } else {
                self.seen.insert(xy)
            };
            if fresh {
                self.probes.push(xy);
            }
        }
        let (low, high) = (self.fields[8], self.fields[9]);
        for (index, &(altitude, height, transparent)) in surfaces.iter().enumerate() {
            // Hook calls can revisit a large shared surface stack in a loop.
            if self.surfaces_left == 0 {
                return Err(invalid("LOS ray exceeded surface limit"));
            }
            self.surfaces_left -= 1;
            let altitude = i64::from(altitude);
            if altitude <= low {
                continue;
            }
            if altitude - i64::from(height) >= high {
                return Ok(index > 0);
            }
            if !transparent {
                return Ok(false);
            }
        }
        Ok(true)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn rejects_invalid_opcodes_operands_and_stack_flow() {
        for rows in [
            json!([]),
            json!([["constant", true], ["ireturn"]]),
            json!([["constant", 2147483648i64], ["ireturn"]]),
            json!([["constant", 0], ["ireturn", 1]]),
            json!([["iload", 21], ["ireturn"]]),
            json!([["iinc", 0, 1], ["constant", 1], ["ireturn"]]),
            json!([["aload", 0], ["getfield", "bnY"], ["ireturn"]]),
            json!([["aload", 0], ["invokevirtual", "unknown"], ["ireturn"]]),
            json!([["constant", 1], ["getfield", "bnO"], ["ireturn"]]),
            json!([["aload", 0], ["ireturn"]]),
            json!([["goto", -1]]),
            json!([["constant", 1], ["iflt", 3], ["ireturn"]]),
            json!([["constant", 1], ["iadd"], ["ireturn"]]),
            json!([["constant", 1]]),
            json!([
                ["constant", 1],
                ["ifeq", 3],
                ["aload", 0],
                ["constant", 1],
                ["ireturn"]
            ]),
        ] {
            assert!(
                Program::decode(rows.to_string().as_bytes()).is_err(),
                "{rows}"
            );
        }
        let mut deep = vec![json!(["constant", 0]); MAX_STACK + 1];
        deep.extend(vec![json!(["iadd"]); MAX_STACK]);
        deep.push(json!(["ireturn"]));
        assert!(Program::decode(&serde_json::to_vec(&deep).unwrap()).is_err());
        assert!(Program::decode(&vec![b' '; MAX_BYTES + 1]).is_err());
    }

    #[test]
    fn fails_closed_on_loops_and_uninitialized_fields() {
        let cols = Columns::fixture(&[]);
        let looping = Program::decode(
            br#"[["constant",0],["ifne",3],["goto",0],["constant",1],["ireturn"]]"#,
        )
        .unwrap();
        assert!(looping.run([0; 6], &cols).is_err());
        let unset = Program::decode(br#"[["aload",0],["getfield","bnU"],["ireturn"]]"#).unwrap();
        assert!(unset.run([0; 6], &cols).is_err());
    }

    #[test]
    fn wraps_signed_arithmetic_and_masks_shift_counts() {
        let columns = Columns::fixture(&[]);
        for (a, b, op, expected) in [
            (i32::MAX, 1, "iadd", i32::MIN),
            (i32::MIN, 1, "isub", i32::MAX),
            (i32::MAX, i32::MAX, "imul", 1),
            (1, -1, "ishl", i32::MIN),
            (-1, 33, "iushr", i32::MAX),
        ] {
            let code = json!([
                ["constant", a],
                ["constant", b],
                [op],
                ["constant", expected],
                ["if_icmpeq", 7],
                ["constant", 0],
                ["ireturn"],
                ["constant", 1],
                ["ireturn"]
            ]);
            let p = Program::decode(code.to_string().as_bytes()).unwrap();
            assert!(p.run([0; 6], &columns).unwrap().0, "{op}");
        }
        let unsigned = Program::decode(
            br#"[
            ["constant",-1],["constant",32],["iushr"],["ifgt",6],
            ["constant",0],["ireturn"],["constant",1],["ireturn"]
        ]"#,
        )
        .unwrap();
        assert!(unsigned.run([0; 6], &columns).unwrap().0);
        let short = Program::decode(br#"[
            ["constant",65535],["i2s"],["ineg"],["istore",20],["iinc",20,-1],["iload",20],["ireturn"]
        ]"#).unwrap();
        assert!(!short.run([0; 6], &columns).unwrap().0);
    }

    #[test]
    fn collects_all_intermediate_probes_through_the_first_obstruction() {
        let program = Program::decode(
            br#"[
            ["aload",0],["constant",2147483647],["putfield","bnU"],
            ["aload",0],["iload",1],["constant",10],["constant",5],["invokevirtual","m"],
            ["ifeq",16],["iinc",1,1],["iload",1],["constant",42],["if_icmplt",3],
            ["aload",0],["invokevirtual","bfX"],["ireturn"],["constant",0],["ireturn"]
        ]"#,
        )
        .unwrap();
        let q = [0, 10, 5, 41, 10, 5];
        let mut rows: Vec<_> = (0..42).map(|x| ((x, 10), &[(0, 1, false)][..])).collect();
        let probes = |end| (1..end).map(|x| (x, 10)).collect::<Vec<_>>();
        assert_eq!(
            program.run(q, &Columns::fixture(&rows)).unwrap(),
            (true, probes(41))
        );
        rows[38].1 = &[(6, 2, false)];
        assert_eq!(
            program.run(q, &Columns::fixture(&rows)).unwrap(),
            (false, probes(39))
        );
        rows[38].1 = &[];
        assert_eq!(
            program.run(q, &Columns::fixture(&rows)).unwrap(),
            (false, probes(38))
        );
    }

    #[test]
    fn merges_vertical_steps_and_preserves_surface_and_probe_order() {
        let cols = Columns::fixture(&[
            ((1, 0), &[(0, 1, false), (12, 2, false)]),
            ((2, 0), &[(12, 2, false), (0, 1, false)]),
            ((3, 0), &[(i32::MAX, -2, true)]),
        ]);
        let mut ray = Raster::new([0; 6], &cols);
        ray.fields[6] = i32::MAX.into();
        ray.initialized |= 1 << 6;
        assert!(ray.step(1, 0, 9).unwrap());
        assert!(ray.step(1, 0, 1).unwrap());
        assert!(ray.check().unwrap());
        assert!(ray.step(2, 0, 5).unwrap());
        assert!(!ray.check().unwrap());
        assert!(!ray.step(3, 0, 1).unwrap());
        assert_eq!(ray.probes, [(1, 0), (2, 0)]);
        ray.fields[6] = 3;
        assert!(!ray.check().unwrap());
        ray.fields[6] = 1;
        assert!(ray.step(1, 0, 11).unwrap());
        assert!(!ray.check().unwrap());
        assert_eq!(ray.probes, [(1, 0), (2, 0), (3, 0)]);
    }
}
