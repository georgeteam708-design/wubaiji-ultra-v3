//! Wubaiji ULTRA standalone IO, persistent undo, temporal journal, unencrypted XML interchange, and WASAPI crate.

pub mod depence_xml;
pub mod error;
pub mod frame_blob;
pub mod journal;
pub mod undo_store;
pub mod wasapi;

pub use error::WubaijiIoError;
