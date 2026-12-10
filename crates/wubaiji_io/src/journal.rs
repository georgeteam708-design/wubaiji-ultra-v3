//! Pure-Rust temporal journal kernels replacing Cython `_journal_kernels.pyx`.
//!
//! Preserves exact branch semantics of `src/engine/temporal_journal.py` & `_journal_kernels.pyx`:
//! - Strict type-tag matching (`Bool` != `Int`, `Bytes` != `Str`)
//! - IEEE-754 bit-exact `f64` equality (`-0.0` != `+0.0`, NaN payloads compared bitwise)
//! - `NdArray` equality by `(dtype, shape, raw_bytes)`
//! - Prefix-free `tree_delta` ordering (removals emitted at map start, then recursive updates)
//! - Overlap-checked `apply_operations` copying each affected mapping once.

use std::collections::BTreeMap;
use std::io::Cursor;

use rmpv::Value;
use serde::{Deserialize, Serialize};

use crate::error::WubaijiIoError;

/// Map key / path segment in [`JournalValue`] and [`JournalOp`].
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub enum JournalKey {
    Null,
    Bool(bool),
    Int(i128),
    FloatBits(u64),
    Str(String),
    Bytes(Vec<u8>),
    Tuple(Vec<JournalKey>),
}

impl From<&str> for JournalKey {
    fn from(value: &str) -> Self {
        Self::Str(value.to_owned())
    }
}

impl From<String> for JournalKey {
    fn from(value: String) -> Self {
        Self::Str(value)
    }
}

impl From<i64> for JournalKey {
    fn from(value: i64) -> Self {
        Self::Int(i128::from(value))
    }
}

/// Structured temporal-journal value supporting MsgPack, JSON, and raw `NdArray` leaves.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub enum JournalValue {
    Null,
    Bool(bool),
    Int(i128),
    Float(f64),
    Str(String),
    Bytes(Vec<u8>),
    NdArray {
        dtype: String,
        shape: Vec<usize>,
        data: Vec<u8>,
    },
    Array(Vec<JournalValue>),
    Map(BTreeMap<JournalKey, JournalValue>),
}

impl JournalValue {
    /// Convert from an `rmpv::Value` (MessagePack AST).
    pub fn from_rmpv(value: &Value) -> Result<Self, WubaijiIoError> {
        match value {
            Value::Nil => Ok(Self::Null),
            Value::Boolean(b) => Ok(Self::Bool(*b)),
            Value::Integer(int) => {
                if let Some(i) = int.as_i64() {
                    Ok(Self::Int(i128::from(i)))
                } else if let Some(u) = int.as_u64() {
                    Ok(Self::Int(i128::from(u)))
                } else {
                    Err(WubaijiIoError::CorruptData(
                        "out-of-range msgpack integer".into(),
                    ))
                }
            }
            Value::F32(f) => Ok(Self::Float(f64::from(*f))),
            Value::F64(f) => Ok(Self::Float(*f)),
            Value::String(s) => Ok(Self::Str(s.as_str().unwrap_or_default().to_owned())),
            Value::Binary(b) => Ok(Self::Bytes(b.clone())),
            Value::Array(items) => {
                let mut out = Vec::with_capacity(items.len());
                for item in items {
                    out.push(Self::from_rmpv(item)?);
                }
                Ok(Self::Array(out))
            }
            Value::Map(pairs) => {
                let mut map = BTreeMap::new();
                for (k, v) in pairs {
                    let jk = rmpv_to_key(k)?;
                    map.insert(jk, Self::from_rmpv(v)?);
                }
                Ok(Self::Map(map))
            }
            Value::Ext(tag, data) => {
                let mut map = BTreeMap::new();
                map.insert(
                    JournalKey::Str("__ext_tag__".into()),
                    JournalValue::Int(i128::from(*tag)),
                );
                map.insert(
                    JournalKey::Str("__ext_data__".into()),
                    JournalValue::Bytes(data.clone()),
                );
                Ok(Self::Map(map))
            }
        }
    }

    /// Convert into an `rmpv::Value`.
    pub fn to_rmpv(&self) -> Value {
        match self {
            Self::Null => Value::Nil,
            Self::Bool(b) => Value::Boolean(*b),
            Self::Int(i) => {
                if let Ok(v) = i64::try_from(*i) {
                    Value::from(v)
                } else if let Ok(v) = u64::try_from(*i) {
                    Value::from(v)
                } else {
                    Value::from(*i as f64)
                }
            }
            Self::Float(f) => Value::F64(*f),
            Self::Str(s) => Value::String(s.as_str().into()),
            Self::Bytes(b) => Value::Binary(b.clone()),
            Self::NdArray { dtype, shape, data } => Value::Map(vec![
                (
                    Value::String("dtype".into()),
                    Value::String(dtype.as_str().into()),
                ),
                (
                    Value::String("shape".into()),
                    Value::Array(shape.iter().map(|&d| Value::from(d as u64)).collect()),
                ),
                (Value::String("data".into()), Value::Binary(data.clone())),
            ]),
            Self::Array(items) => Value::Array(items.iter().map(Self::to_rmpv).collect()),
            Self::Map(map) => Value::Map(
                map.iter()
                    .map(|(k, v)| (key_to_rmpv(k), v.to_rmpv()))
                    .collect(),
            ),
        }
    }

    /// Convert from a `serde_json::Value`.
    pub fn from_json(value: &serde_json::Value) -> Self {
        match value {
            serde_json::Value::Null => Self::Null,
            serde_json::Value::Bool(b) => Self::Bool(*b),
            serde_json::Value::Number(n) => {
                if let Some(i) = n.as_i64() {
                    Self::Int(i128::from(i))
                } else if let Some(u) = n.as_u64() {
                    Self::Int(i128::from(u))
                } else {
                    Self::Float(n.as_f64().unwrap_or(0.0))
                }
            }
            serde_json::Value::String(s) => Self::Str(s.clone()),
            serde_json::Value::Array(arr) => Self::Array(arr.iter().map(Self::from_json).collect()),
            serde_json::Value::Object(obj) => {
                let mut map = BTreeMap::new();
                for (k, v) in obj {
                    map.insert(JournalKey::Str(k.clone()), Self::from_json(v));
                }
                Self::Map(map)
            }
        }
    }

    /// Convert into a `serde_json::Value`.
    pub fn to_json(&self) -> Result<serde_json::Value, WubaijiIoError> {
        match self {
            Self::Null => Ok(serde_json::Value::Null),
            Self::Bool(b) => Ok(serde_json::Value::Bool(*b)),
            Self::Int(i) => {
                if let Ok(v) = i64::try_from(*i) {
                    Ok(serde_json::Value::Number(v.into()))
                } else if let Ok(v) = u64::try_from(*i) {
                    Ok(serde_json::Value::Number(v.into()))
                } else {
                    Err(WubaijiIoError::InvalidInput(
                        "integer out of JSON 64-bit range".into(),
                    ))
                }
            }
            Self::Float(f) => serde_json::Number::from_f64(*f)
                .map(serde_json::Value::Number)
                .ok_or_else(|| {
                    WubaijiIoError::InvalidInput(format!(
                        "non-finite float cannot serialize to JSON: {f}"
                    ))
                }),
            Self::Str(s) => Ok(serde_json::Value::String(s.clone())),
            Self::Bytes(b) => Ok(serde_json::Value::Array(
                b.iter().map(|&x| serde_json::Value::from(x)).collect(),
            )),
            Self::NdArray { dtype, shape, data } => {
                let mut obj = serde_json::Map::new();
                obj.insert("dtype".into(), serde_json::Value::String(dtype.clone()));
                obj.insert(
                    "shape".into(),
                    serde_json::Value::Array(
                        shape.iter().map(|&s| serde_json::Value::from(s)).collect(),
                    ),
                );
                obj.insert(
                    "data".into(),
                    serde_json::Value::Array(
                        data.iter().map(|&x| serde_json::Value::from(x)).collect(),
                    ),
                );
                Ok(serde_json::Value::Object(obj))
            }
            Self::Array(items) => {
                let mut out = Vec::with_capacity(items.len());
                for item in items {
                    out.push(item.to_json()?);
                }
                Ok(serde_json::Value::Array(out))
            }
            Self::Map(map) => {
                let mut obj = serde_json::Map::new();
                for (k, v) in map {
                    let ks = match k {
                        JournalKey::Str(s) => s.clone(),
                        JournalKey::Int(i) => i.to_string(),
                        JournalKey::Bool(b) => b.to_string(),
                        JournalKey::Null => "null".to_owned(),
                        JournalKey::FloatBits(bits) => f64::from_bits(*bits).to_string(),
                        JournalKey::Bytes(b) => format!("bytes:{}", b.len()),
                        JournalKey::Tuple(t) => format!("tuple:{}", t.len()),
                    };
                    obj.insert(ks, v.to_json()?);
                }
                Ok(serde_json::Value::Object(obj))
            }
        }
    }
}

fn rmpv_to_key(value: &Value) -> Result<JournalKey, WubaijiIoError> {
    match value {
        Value::Nil => Ok(JournalKey::Null),
        Value::Boolean(b) => Ok(JournalKey::Bool(*b)),
        Value::Integer(int) => {
            if let Some(i) = int.as_i64() {
                Ok(JournalKey::Int(i128::from(i)))
            } else if let Some(u) = int.as_u64() {
                Ok(JournalKey::Int(i128::from(u)))
            } else {
                Err(WubaijiIoError::CorruptData(
                    "out-of-range msgpack key integer".into(),
                ))
            }
        }
        Value::F32(f) => Ok(JournalKey::FloatBits(f64::from(*f).to_bits())),
        Value::F64(f) => Ok(JournalKey::FloatBits(f.to_bits())),
        Value::String(s) => Ok(JournalKey::Str(s.as_str().unwrap_or_default().to_owned())),
        Value::Binary(b) => Ok(JournalKey::Bytes(b.clone())),
        Value::Array(items) => {
            let mut out = Vec::with_capacity(items.len());
            for item in items {
                out.push(rmpv_to_key(item)?);
            }
            Ok(JournalKey::Tuple(out))
        }
        _ => Err(WubaijiIoError::CorruptData(
            "unsupported msgpack map key".into(),
        )),
    }
}

fn key_to_rmpv(key: &JournalKey) -> Value {
    match key {
        JournalKey::Null => Value::Nil,
        JournalKey::Bool(b) => Value::Boolean(*b),
        JournalKey::Int(i) => {
            if let Ok(v) = i64::try_from(*i) {
                Value::from(v)
            } else if let Ok(v) = u64::try_from(*i) {
                Value::from(v)
            } else {
                Value::from(*i as f64)
            }
        }
        JournalKey::FloatBits(bits) => Value::F64(f64::from_bits(*bits)),
        JournalKey::Str(s) => Value::String(s.as_str().into()),
        JournalKey::Bytes(b) => Value::Binary(b.clone()),
        JournalKey::Tuple(t) => Value::Array(t.iter().map(key_to_rmpv).collect()),
    }
}

/// Single prefix-free delta operation emitted by [`tree_delta`] and consumed by [`apply_operations`].
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct JournalOp {
    /// Path segments from the document root.
    pub path: Vec<JournalKey>,
    /// `true` to insert/replace `value`, `false` to remove key at `path`.
    pub present: bool,
    /// Replacement value when `present == true`.
    pub value: Option<JournalValue>,
}

impl PartialEq for JournalValue {
    fn eq(&self, other: &Self) -> bool {
        tree_same(self, other)
    }
}

/// Exact structural & bit-level equality matching `_journal_kernels.pyx::tree_same`.
pub fn tree_same(first: &JournalValue, second: &JournalValue) -> bool {
    match (first, second) {
        (JournalValue::Null, JournalValue::Null) => true,
        (JournalValue::Bool(a), JournalValue::Bool(b)) => a == b,
        (JournalValue::Int(a), JournalValue::Int(b)) => a == b,
        // Bitwise IEEE-754 f64 equality: preserves -0.0 != +0.0 and NaN payload differences.
        (JournalValue::Float(a), JournalValue::Float(b)) => a.to_bits() == b.to_bits(),
        (JournalValue::Str(a), JournalValue::Str(b)) => a == b,
        (JournalValue::Bytes(a), JournalValue::Bytes(b)) => a == b,
        (
            JournalValue::NdArray {
                dtype: da,
                shape: sa,
                data: ba,
            },
            JournalValue::NdArray {
                dtype: db,
                shape: sb,
                data: bb,
            },
        ) => da == db && sa == sb && ba == bb,
        (JournalValue::Array(a), JournalValue::Array(b)) => {
            a.len() == b.len() && a.iter().zip(b.iter()).all(|(x, y)| tree_same(x, y))
        }
        (JournalValue::Map(a), JournalValue::Map(b)) => {
            a.len() == b.len()
                && a.iter()
                    .all(|(k, v)| b.get(k).is_some_and(|vb| tree_same(v, vb)))
        }
        _ => false,
    }
}

/// Deep clone matching `_journal_kernels.pyx::copy_tree`.
pub fn copy_tree(value: &JournalValue) -> JournalValue {
    value.clone()
}

/// Compute prefix-free delta operations transforming `previous` into `current`.
pub fn tree_delta(previous: &JournalValue, current: &JournalValue) -> Vec<JournalOp> {
    let mut ops = Vec::new();
    let mut path = Vec::new();
    delta_rec(Some(previous), current, &mut path, &mut ops);
    ops
}

fn delta_rec(
    previous: Option<&JournalValue>,
    current: &JournalValue,
    path: &mut Vec<JournalKey>,
    ops: &mut Vec<JournalOp>,
) {
    if let (Some(JournalValue::Map(prev_map)), JournalValue::Map(cur_map)) = (previous, current) {
        mapping_delta(prev_map, cur_map, path, ops);
        return;
    }
    if previous.is_none_or(|prev| !tree_same(prev, current)) {
        ops.push(JournalOp {
            path: path.clone(),
            present: true,
            value: Some(copy_tree(current)),
        });
    }
}

fn mapping_delta(
    previous: &BTreeMap<JournalKey, JournalValue>,
    current: &BTreeMap<JournalKey, JournalValue>,
    path: &mut Vec<JournalKey>,
    ops: &mut Vec<JournalOp>,
) {
    let start = ops.len();
    let mut found = 0usize;

    for (key, cur_val) in current {
        let prev_val = previous.get(key);
        if prev_val.is_some() {
            found += 1;
        }
        path.push(key.clone());
        match (prev_val, cur_val) {
            (Some(JournalValue::Map(pm)), JournalValue::Map(cm)) => {
                mapping_delta(pm, cm, path, ops);
            }
            (Some(old), val) if tree_same(old, val) => {}
            _ => {
                ops.push(JournalOp {
                    path: path.clone(),
                    present: true,
                    value: Some(copy_tree(cur_val)),
                });
            }
        }
        path.pop();
    }

    if found != previous.len() {
        let mut removals = Vec::new();
        for key in previous.keys() {
            if !current.contains_key(key) {
                let mut rem_path = path.clone();
                rem_path.push(key.clone());
                removals.push(JournalOp {
                    path: rem_path,
                    present: false,
                    value: None,
                });
            }
        }
        ops.splice(start..start, removals);
    }
}

enum UpdateNode<'a> {
    Leaf {
        present: bool,
        value: Option<&'a JournalValue>,
    },
    Branch(BTreeMap<&'a JournalKey, UpdateNode<'a>>),
}

fn put_update<'a>(
    root: &mut UpdateNode<'a>,
    path: &'a [JournalKey],
    present: bool,
    value: Option<&'a JournalValue>,
) -> Result<(), WubaijiIoError> {
    if path.is_empty() {
        match root {
            UpdateNode::Branch(children) if children.is_empty() => {
                *root = UpdateNode::Leaf { present, value };
                return Ok(());
            }
            _ => {
                return Err(WubaijiIoError::InvalidInput(
                    "overlapping temporal replacement paths".into(),
                ));
            }
        }
    }

    let mut cur = root;
    for key in &path[..path.len() - 1] {
        cur = match cur {
            UpdateNode::Leaf { .. } => {
                return Err(WubaijiIoError::InvalidInput(
                    "overlapping temporal replacement paths".into(),
                ));
            }
            UpdateNode::Branch(children) => children
                .entry(key)
                .or_insert_with(|| UpdateNode::Branch(BTreeMap::new())),
        };
    }

    let last = &path[path.len() - 1];
    match cur {
        UpdateNode::Leaf { .. } => Err(WubaijiIoError::InvalidInput(
            "overlapping temporal replacement paths".into(),
        )),
        UpdateNode::Branch(children) => {
            if children.contains_key(last) {
                return Err(WubaijiIoError::InvalidInput(
                    "overlapping temporal replacement paths".into(),
                ));
            }
            children.insert(last, UpdateNode::Leaf { present, value });
            Ok(())
        }
    }
}

fn apply_updates(
    previous: Option<&JournalValue>,
    updates: &UpdateNode<'_>,
    mapping_copies: &mut usize,
) -> Result<(bool, JournalValue), WubaijiIoError> {
    match updates {
        UpdateNode::Leaf { present, value } => {
            if *present {
                let v = value.ok_or_else(|| {
                    WubaijiIoError::InvalidInput("present=true operation missing value".into())
                })?;
                Ok((true, copy_tree(v)))
            } else {
                Ok((false, JournalValue::Null))
            }
        }
        UpdateNode::Branch(children) => {
            let mut result = match previous {
                Some(JournalValue::Map(m)) => m.clone(),
                _ => BTreeMap::new(),
            };
            *mapping_copies += 1;
            for (&key, child_update) in children {
                let prev_child = result.get(key);
                let (present, new_val) = apply_updates(prev_child, child_update, mapping_copies)?;
                if present {
                    result.insert(key.clone(), new_val);
                } else {
                    result.remove(key);
                }
            }
            Ok((true, JournalValue::Map(result)))
        }
    }
}

/// Apply `operations` to `previous`, copying each affected mapping at most once.
pub fn apply_operations(
    previous: &JournalValue,
    operations: &[JournalOp],
) -> Result<JournalValue, WubaijiIoError> {
    let (val, _) = apply_operations_with_stats(previous, operations)?;
    Ok(val)
}

/// Apply `operations` and return `(updated_value, mapping_copies)`.
pub fn apply_operations_with_stats(
    previous: &JournalValue,
    operations: &[JournalOp],
) -> Result<(JournalValue, usize), WubaijiIoError> {
    if operations.is_empty() {
        return Ok((copy_tree(previous), 0));
    }
    let mut root = UpdateNode::Branch(BTreeMap::new());
    for op in operations {
        if op.present && op.value.is_none() {
            return Err(WubaijiIoError::InvalidInput(
                "present=true JournalOp must supply a value".into(),
            ));
        }
        put_update(&mut root, &op.path, op.present, op.value.as_ref())?;
    }
    let mut copies = 0usize;
    let (_, result) = apply_updates(Some(previous), &root, &mut copies)?;
    Ok((result, copies))
}

/// Compare two raw MessagePack documents using [`tree_same`].
pub fn tree_same_msgpack(
    first_msgpack: &[u8],
    second_msgpack: &[u8],
) -> Result<bool, WubaijiIoError> {
    let a = decode_msgpack_value(first_msgpack)?;
    let b = decode_msgpack_value(second_msgpack)?;
    Ok(tree_same(&a, &b))
}

/// Compute delta operations between two raw MessagePack documents.
pub fn tree_delta_msgpack(
    previous_msgpack: &[u8],
    current_msgpack: &[u8],
) -> Result<Vec<JournalOp>, WubaijiIoError> {
    let prev = decode_msgpack_value(previous_msgpack)?;
    let cur = decode_msgpack_value(current_msgpack)?;
    Ok(tree_delta(&prev, &cur))
}

/// Apply [`JournalOp`] slice to a raw MessagePack document and return encoded MessagePack bytes.
pub fn apply_operations_msgpack(
    previous_msgpack: &[u8],
    operations: &[JournalOp],
) -> Result<Vec<u8>, WubaijiIoError> {
    let prev = decode_msgpack_value(previous_msgpack)?;
    let next = apply_operations(&prev, operations)?;
    let rmp = next.to_rmpv();
    let mut out = Vec::new();
    rmpv::encode::write_value(&mut out, &rmp)
        .map_err(|e| WubaijiIoError::Codec(format!("msgpack encode failed: {e}")))?;
    Ok(out)
}

/// Compute delta operations between two raw MessagePack documents and serialize them as MessagePack.
pub fn tree_delta_msgpack_bytes(
    previous_msgpack: &[u8],
    current_msgpack: &[u8],
) -> Result<Vec<u8>, WubaijiIoError> {
    let ops = tree_delta_msgpack(previous_msgpack, current_msgpack)?;
    encode_journal_ops_msgpack(&ops)
}

/// Apply MessagePack-serialized [`JournalOp`] list to a raw MessagePack document.
pub fn apply_operations_msgpack_bytes(
    previous_msgpack: &[u8],
    operations_msgpack: &[u8],
) -> Result<Vec<u8>, WubaijiIoError> {
    let ops = decode_journal_ops_msgpack(operations_msgpack)?;
    apply_operations_msgpack(previous_msgpack, &ops)
}

/// Serialize a slice of [`JournalOp`] to MessagePack (`list[[path_keys, present, value_or_nil]]`).
pub fn encode_journal_ops_msgpack(ops: &[JournalOp]) -> Result<Vec<u8>, WubaijiIoError> {
    let mut items = Vec::with_capacity(ops.len());
    for op in ops {
        let path_val = Value::Array(op.path.iter().map(key_to_rmpv).collect());
        let val = op.value.as_ref().map_or(Value::Nil, JournalValue::to_rmpv);
        items.push(Value::Array(vec![
            path_val,
            Value::Boolean(op.present),
            val,
        ]));
    }
    let mut out = Vec::new();
    rmpv::encode::write_value(&mut out, &Value::Array(items))
        .map_err(|e| WubaijiIoError::Codec(format!("msgpack encode journal ops failed: {e}")))?;
    Ok(out)
}

/// Deserialize a MessagePack-encoded [`JournalOp`] list produced by [`encode_journal_ops_msgpack`].
pub fn decode_journal_ops_msgpack(bytes: &[u8]) -> Result<Vec<JournalOp>, WubaijiIoError> {
    let mut cursor = Cursor::new(bytes);
    let root = rmpv::decode::read_value(&mut cursor)
        .map_err(|e| WubaijiIoError::CorruptData(format!("invalid msgpack journal ops: {e}")))?;
    if cursor.position() as usize != bytes.len() {
        return Err(WubaijiIoError::CorruptData(
            "trailing bytes after msgpack journal ops".into(),
        ));
    }
    let Value::Array(rows) = root else {
        return Err(WubaijiIoError::InvalidInput(
            "journal operations msgpack must be an array".into(),
        ));
    };
    let mut ops = Vec::with_capacity(rows.len());
    for row in rows {
        let Value::Array(parts) = row else {
            return Err(WubaijiIoError::InvalidInput(
                "each journal operation must be a 3-element array [path, present, value]".into(),
            ));
        };
        if parts.len() != 3 {
            return Err(WubaijiIoError::InvalidInput(format!(
                "journal operation expected 3 elements, got {}",
                parts.len()
            )));
        }
        let Value::Array(raw_path) = &parts[0] else {
            return Err(WubaijiIoError::InvalidInput(
                "journal operation path must be an array".into(),
            ));
        };
        let mut path = Vec::with_capacity(raw_path.len());
        for seg in raw_path {
            path.push(rmpv_to_key(seg)?);
        }
        let Value::Boolean(present) = parts[1] else {
            return Err(WubaijiIoError::InvalidInput(
                "journal operation present flag must be a bool".into(),
            ));
        };
        let value = if present {
            Some(JournalValue::from_rmpv(&parts[2])?)
        } else {
            None
        };
        ops.push(JournalOp {
            path,
            present,
            value,
        });
    }
    Ok(ops)
}

/// Compute delta operations between two JSON strings.
pub fn tree_delta_json(
    previous_json: &str,
    current_json: &str,
) -> Result<Vec<JournalOp>, WubaijiIoError> {
    let prev: serde_json::Value = serde_json::from_str(previous_json)
        .map_err(|e| WubaijiIoError::CorruptData(format!("invalid previous json: {e}")))?;
    let cur: serde_json::Value = serde_json::from_str(current_json)
        .map_err(|e| WubaijiIoError::CorruptData(format!("invalid current json: {e}")))?;
    Ok(tree_delta(
        &JournalValue::from_json(&prev),
        &JournalValue::from_json(&cur),
    ))
}

/// Apply [`JournalOp`] slice to a JSON string and return serialized JSON.
pub fn apply_operations_json(
    previous_json: &str,
    operations: &[JournalOp],
) -> Result<String, WubaijiIoError> {
    let prev: serde_json::Value = serde_json::from_str(previous_json)
        .map_err(|e| WubaijiIoError::CorruptData(format!("invalid previous json: {e}")))?;
    let next = apply_operations(&JournalValue::from_json(&prev), operations)?;
    let json_val = next.to_json()?;
    serde_json::to_string(&json_val)
        .map_err(|e| WubaijiIoError::Codec(format!("json encode failed: {e}")))
}

fn decode_msgpack_value(bytes: &[u8]) -> Result<JournalValue, WubaijiIoError> {
    let mut cursor = Cursor::new(bytes);
    let val = rmpv::decode::read_value(&mut cursor)
        .map_err(|e| WubaijiIoError::CorruptData(format!("invalid msgpack value: {e}")))?;
    if cursor.position() as usize != bytes.len() {
        return Err(WubaijiIoError::CorruptData(
            "trailing bytes after msgpack value".into(),
        ));
    }
    JournalValue::from_rmpv(&val)
}
