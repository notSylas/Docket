//! Docket's Rust intelligence core: typed contracts, exact decimal execution with provenance and semantic checks, and the
//! fail-closed verification policy. Pure: no model, no storage, no clock, no network.

pub mod audit;
pub mod citations;
pub mod contract;
pub mod decimal;
pub mod derive;
pub mod execute;
pub mod plan;
pub mod query;
pub mod serve;
pub mod verify;
