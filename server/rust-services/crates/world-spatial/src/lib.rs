//! Authoritative in-process spatial, navigation and durable-position kernels.
pub mod engine;
pub mod ffi;
pub mod geometry;
pub mod navigation;
pub mod positions;
pub mod world_state;
pub mod wire_codec;
pub mod wire_scene;
mod combat_area;
mod encounter;
mod los;
mod los_program;
mod npc_scene;
pub mod population;
