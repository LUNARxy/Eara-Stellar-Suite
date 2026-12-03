#![no_std]

//! TEST-ONLY fixture. This is not a product token: it has a single admin, no
//! supply cap, no pause, no SEP-41 events and no compliance check. It is
//! excluded from `scripts/production-contracts.txt`. See README.md for the
//! conditions any product use would have to meet first.

mod contract;
mod test;

pub use contract::SimpleToken;
