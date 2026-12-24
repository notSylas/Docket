//! The orchestration half of document ingestion that runs natively: which files a folder offers, what is refused before
//! anything is read, the library's locks, settling an interrupted import, and the boundary to the Python extractors.
//!
//! Chunking, embedding and index writes stay with the Python pipeline (`import-run`). Everything here reads and writes
//! exactly the formats that pipeline uses; where it cannot, it says so and the Python path does the work.

pub mod discover;
pub mod filecheck;
pub mod locks;
pub mod preflight;
pub mod recovery;
pub mod specialist;
