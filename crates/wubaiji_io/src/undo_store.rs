//! Persistent structural-sharing undo store over MessagePack documents.
//!
//! Uses content-addressed `Arc<[u8]>` chunks + a 16-way persistent radix vector +
//! persistent map trees so unchanged fixtures, tracks, clips, and substores share
//! identical `Arc` pointers across snapshots. `diff_snapshots(a, b)` skips equal
//! subtrees in O(1) via `Arc::ptr_eq` / SHA-256 content hashes, achieving O(changed)
//! diffing without ever iterating unchanged entities.

use std::collections::{HashMap, VecDeque};
use std::io::Cursor;
use std::sync::{Arc, Weak};

use rmpv::Value;
use sha2::{Digest, Sha256};

use crate::error::WubaijiIoError;

/// Default maximum undo history depth.
pub const DEFAULT_UNDO_MAX_DEPTH: usize = 256;

/// Maximum recursive structural decomposition depth before storing a leaf blob.
const MAX_DECOMPOSE_DEPTH: usize = 5;

/// Branching factor for the persistent structural-sharing radix array.
const RADIX_BITS: usize = 4;
const RADIX_WIDTH: usize = 1 << RADIX_BITS; // 16

/// Diff summary returned by [`PersistentUndoStore::diff_snapshots`].
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct SnapshotDiff {
    /// Dot/bracket paths added in `to_id`.
    pub added: Vec<String>,
    /// Dot/bracket paths removed in `to_id`.
    pub removed: Vec<String>,
    /// Dot/bracket paths whose content changed between `from_id` and `to_id`.
    pub modified: Vec<String>,
    /// Number of unchanged leaf chunks skipped in O(1) via structural sharing.
    pub unchanged_leaves: usize,
    /// Changed entries `(path, Some(msgpack_bytes) | None if removed)` in deterministic order.
    pub changed_entries: Vec<(String, Option<Vec<u8>>)>,
}

/// Persistent structural-sharing 16-way radix vector.
#[derive(Debug, Clone)]
enum RadixNode {
    Branch {
        hash: [u8; 32],
        leaf_count: usize,
        children: [Option<Arc<RadixNode>>; RADIX_WIDTH],
    },
    Leaf(Arc<SnapshotNode>),
}

impl RadixNode {
    fn hash(&self) -> &[u8; 32] {
        match self {
            Self::Branch { hash, .. } => hash,
            Self::Leaf(node) => &node.hash,
        }
    }

    fn leaf_count(&self) -> usize {
        match self {
            Self::Branch { leaf_count, .. } => *leaf_count,
            Self::Leaf(node) => node.leaf_count,
        }
    }
}

#[derive(Debug, Clone)]
struct PersistentRadixVec {
    len: usize,
    shift: usize,
    root: Option<Arc<RadixNode>>,
    hash: [u8; 32],
    leaf_count: usize,
}

impl PersistentRadixVec {
    fn from_items(items: Vec<Arc<SnapshotNode>>) -> Self {
        let len = items.len();
        if len == 0 {
            let mut h = Sha256::new();
            h.update(b"arr:0");
            return Self {
                len: 0,
                shift: 0,
                root: None,
                hash: h.finalize().into(),
                leaf_count: 0,
            };
        }

        let mut shift = 0usize;
        let mut cap = RADIX_WIDTH;
        while cap < len {
            shift += RADIX_BITS;
            cap = cap.saturating_mul(RADIX_WIDTH);
        }

        let nodes: Vec<Arc<RadixNode>> = items
            .into_iter()
            .map(|n| Arc::new(RadixNode::Leaf(n)))
            .collect();
        let root = build_radix_level(nodes, shift);
        let leaf_count = root.leaf_count();
        let mut h = Sha256::new();
        h.update(b"arr:");
        h.update((len as u64).to_le_bytes());
        h.update(root.hash());

        Self {
            len,
            shift,
            root: Some(root),
            hash: h.finalize().into(),
            leaf_count,
        }
    }

    fn collect_nodes<'a>(&'a self, out: &mut Vec<&'a Arc<SnapshotNode>>) {
        if let Some(root) = &self.root {
            collect_radix_leaves(root, out);
        }
    }
}

fn build_radix_level(mut nodes: Vec<Arc<RadixNode>>, level_shift: usize) -> Arc<RadixNode> {
    if nodes.len() <= RADIX_WIDTH {
        let mut children: [Option<Arc<RadixNode>>; RADIX_WIDTH] = std::array::from_fn(|_| None);
        let mut h = Sha256::new();
        h.update(b"rbranch:");
        let mut leaf_count = 0usize;
        for (i, child) in nodes.drain(..).enumerate() {
            h.update([i as u8]);
            h.update(child.hash());
            leaf_count += child.leaf_count();
            children[i] = Some(child);
        }
        return Arc::new(RadixNode::Branch {
            hash: h.finalize().into(),
            leaf_count,
            children,
        });
    }

    let mut parents = Vec::with_capacity(nodes.len().div_ceil(RADIX_WIDTH));
    for chunk in nodes.chunks(RADIX_WIDTH) {
        let mut children: [Option<Arc<RadixNode>>; RADIX_WIDTH] = std::array::from_fn(|_| None);
        let mut h = Sha256::new();
        h.update(b"rbranch:");
        let mut leaf_count = 0usize;
        for (i, child) in chunk.iter().enumerate() {
            h.update([i as u8]);
            h.update(child.hash());
            leaf_count += child.leaf_count();
            children[i] = Some(Arc::clone(child));
        }
        parents.push(Arc::new(RadixNode::Branch {
            hash: h.finalize().into(),
            leaf_count,
            children,
        }));
    }
    build_radix_level(parents, level_shift.saturating_add(RADIX_BITS))
}

fn collect_radix_leaves<'a>(node: &'a RadixNode, out: &mut Vec<&'a Arc<SnapshotNode>>) {
    match node {
        RadixNode::Leaf(leaf) => out.push(leaf),
        RadixNode::Branch { children, .. } => {
            for child in children.iter().flatten() {
                collect_radix_leaves(child, out);
            }
        }
    }
}

fn diff_radix_nodes(
    a: Option<&Arc<RadixNode>>,
    b: Option<&Arc<RadixNode>>,
    base_idx: usize,
    stride: usize,
    prefix: &str,
    diff: &mut SnapshotDiff,
) {
    if let (Some(na), Some(nb)) = (a, b)
        && (Arc::ptr_eq(na, nb) || na.hash() == nb.hash())
    {
        diff.unchanged_leaves += na.leaf_count();
        return;
    }
    match (a.map(Arc::as_ref), b.map(Arc::as_ref)) {
        (None, None) => {}
        (Some(RadixNode::Leaf(la)), Some(RadixNode::Leaf(lb))) => {
            let path = format!("{prefix}[{base_idx}]");
            diff_nodes(la, lb, &path, diff);
        }
        (None, Some(RadixNode::Leaf(lb))) => {
            let path = format!("{prefix}[{base_idx}]");
            emit_added(lb, &path, diff);
        }
        (Some(RadixNode::Leaf(la)), None) => {
            let path = format!("{prefix}[{base_idx}]");
            emit_removed(la, &path, diff);
        }
        (
            Some(RadixNode::Branch { children: ca, .. }),
            Some(RadixNode::Branch { children: cb, .. }),
        ) => {
            let child_stride = (stride / RADIX_WIDTH).max(1);
            for i in 0..RADIX_WIDTH {
                diff_radix_nodes(
                    ca[i].as_ref(),
                    cb[i].as_ref(),
                    base_idx + i * child_stride,
                    child_stride,
                    prefix,
                    diff,
                );
            }
        }
        (None, Some(RadixNode::Branch { children: cb, .. })) => {
            let child_stride = (stride / RADIX_WIDTH).max(1);
            for (i, c) in cb.iter().enumerate() {
                if c.is_some() {
                    diff_radix_nodes(
                        None,
                        c.as_ref(),
                        base_idx + i * child_stride,
                        child_stride,
                        prefix,
                        diff,
                    );
                }
            }
        }
        (Some(RadixNode::Branch { children: ca, .. }), None) => {
            let child_stride = (stride / RADIX_WIDTH).max(1);
            for (i, c) in ca.iter().enumerate() {
                if c.is_some() {
                    diff_radix_nodes(
                        c.as_ref(),
                        None,
                        base_idx + i * child_stride,
                        child_stride,
                        prefix,
                        diff,
                    );
                }
            }
        }
        (Some(na), Some(nb)) => {
            // Different heights (e.g. array grew from <=16 to >16 elements): flatten both safely.
            let mut a_leaves = Vec::new();
            let mut b_leaves = Vec::new();
            collect_radix_leaves(na, &mut a_leaves);
            collect_radix_leaves(nb, &mut b_leaves);
            let max_len = a_leaves.len().max(b_leaves.len());
            for i in 0..max_len {
                let path = format!("{prefix}[{}]", base_idx + i);
                match (a_leaves.get(i), b_leaves.get(i)) {
                    (Some(la), Some(lb)) => diff_nodes(la, lb, &path, diff),
                    (None, Some(lb)) => emit_added(lb, &path, diff),
                    (Some(la), None) => emit_removed(la, &path, diff),
                    (None, None) => {}
                }
            }
        }
    }
}

#[derive(Debug, Clone)]
enum SnapshotKind {
    Leaf(Arc<[u8]>),
    Map {
        keys: Vec<String>,
        entries: HashMap<String, Arc<SnapshotNode>>,
    },
    Array(PersistentRadixVec),
}

#[derive(Debug, Clone)]
struct SnapshotNode {
    hash: [u8; 32],
    leaf_count: usize,
    kind: SnapshotKind,
}

#[derive(Debug, Clone)]
struct SnapshotEntry {
    label: String,
    root: Arc<SnapshotNode>,
}

/// Persistent structural-sharing undo/redo store over MessagePack documents.
pub struct PersistentUndoStore {
    max_depth: usize,
    next_seq: u64,
    history: VecDeque<String>,
    cursor: Option<usize>,
    snapshots: HashMap<String, SnapshotEntry>,
    chunk_pool: HashMap<[u8; 32], Weak<[u8]>>,
}

impl Default for PersistentUndoStore {
    fn default() -> Self {
        Self::new(DEFAULT_UNDO_MAX_DEPTH)
    }
}

impl PersistentUndoStore {
    /// Create a new [`PersistentUndoStore`] retaining up to `max_depth` history entries.
    pub fn new(max_depth: usize) -> Self {
        Self {
            max_depth: max_depth.max(1),
            next_seq: 0,
            history: VecDeque::new(),
            cursor: None,
            snapshots: HashMap::new(),
            chunk_pool: HashMap::new(),
        }
    }

    /// Configured maximum undo stack depth.
    pub fn max_depth(&self) -> usize {
        self.max_depth
    }

    /// Number of retained snapshots in history.
    pub fn len(&self) -> usize {
        self.history.len()
    }

    /// Whether the undo store currently holds zero snapshots.
    pub fn is_empty(&self) -> bool {
        self.history.is_empty()
    }

    /// Whether an [`undo`](Self::undo) step is currently available.
    pub fn can_undo(&self) -> bool {
        matches!(self.cursor, Some(idx) if idx > 0)
    }

    /// Whether a [`redo`](Self::redo) step is currently available.
    pub fn can_redo(&self) -> bool {
        matches!(self.cursor, Some(idx) if idx + 1 < self.history.len())
    }

    /// Active snapshot ID at the current undo cursor, if any.
    pub fn current_snapshot_id(&self) -> Option<&str> {
        self.cursor
            .and_then(|idx| self.history.get(idx))
            .map(String::as_str)
    }

    /// Human-readable label recorded for `snapshot_id`.
    pub fn snapshot_label(&self, snapshot_id: &str) -> Option<&str> {
        self.snapshots.get(snapshot_id).map(|s| s.label.as_str())
    }

    /// Number of live deduplicated leaf chunks currently held in memory.
    pub fn live_chunk_count(&self) -> usize {
        self.chunk_pool
            .values()
            .filter(|w| w.strong_count() > 0)
            .count()
    }

    /// Capture a MessagePack document snapshot, truncating any forward redo branch.
    pub fn capture_msgpack(
        &mut self,
        document_msgpack: &[u8],
        label: &str,
    ) -> Result<String, WubaijiIoError> {
        let mut cursor = Cursor::new(document_msgpack);
        let value = rmpv::decode::read_value(&mut cursor)
            .map_err(|e| WubaijiIoError::CorruptData(format!("invalid msgpack document: {e}")))?;
        if cursor.position() as usize != document_msgpack.len() {
            return Err(WubaijiIoError::CorruptData(
                "trailing bytes after msgpack document".into(),
            ));
        }

        let prev_root = self
            .current_snapshot_id()
            .and_then(|id| self.snapshots.get(id))
            .map(|e| Arc::clone(&e.root));

        let root = self.build_node(&value, prev_root.as_deref(), 0)?;

        // Truncate redo branch if we are not at the tail.
        if let Some(cur_idx) = self.cursor {
            while self.history.len() > cur_idx + 1 {
                if let Some(dropped) = self.history.pop_back() {
                    self.snapshots.remove(&dropped);
                }
            }
        }

        self.next_seq += 1;
        let snapshot_id = format!("snap_{}", self.next_seq);
        self.snapshots.insert(
            snapshot_id.clone(),
            SnapshotEntry {
                label: label.to_owned(),
                root,
            },
        );
        self.history.push_back(snapshot_id.clone());

        while self.history.len() > self.max_depth {
            if let Some(evicted) = self.history.pop_front() {
                self.snapshots.remove(&evicted);
            }
        }
        self.cursor = Some(self.history.len().saturating_sub(1));

        // Periodically prune expired Weak refs so the pool map doesn't accumulate tombstones.
        if self.chunk_pool.len() > 4096 {
            self.chunk_pool.retain(|_, w| w.strong_count() > 0);
        }

        Ok(snapshot_id)
    }

    /// Materialize the full MessagePack document bytes for `snapshot_id`.
    pub fn restore_msgpack(&self, snapshot_id: &str) -> Result<Vec<u8>, WubaijiIoError> {
        let entry = self.snapshots.get(snapshot_id).ok_or_else(|| {
            WubaijiIoError::NotFound(format!("unknown snapshot_id: {snapshot_id}"))
        })?;
        let val = reconstruct_value(&entry.root)?;
        let mut out = Vec::new();
        rmpv::encode::write_value(&mut out, &val).map_err(|e| {
            WubaijiIoError::Codec(format!("msgpack encode failed during restore: {e}"))
        })?;
        Ok(out)
    }

    /// Step backward in undo history, returning `Some((snapshot_id, doc_msgpack))`.
    pub fn undo(&mut self) -> Result<Option<(String, Vec<u8>)>, WubaijiIoError> {
        let Some(cur) = self.cursor else {
            return Ok(None);
        };
        if cur == 0 {
            return Ok(None);
        }
        let target = cur - 1;
        let Some(id) = self.history.get(target).cloned() else {
            return Ok(None);
        };
        let bytes = self.restore_msgpack(&id)?;
        self.cursor = Some(target);
        Ok(Some((id, bytes)))
    }

    /// Step forward in redo history, returning `Some((snapshot_id, doc_msgpack))`.
    pub fn redo(&mut self) -> Result<Option<(String, Vec<u8>)>, WubaijiIoError> {
        let Some(cur) = self.cursor else {
            return Ok(None);
        };
        if cur + 1 >= self.history.len() {
            return Ok(None);
        }
        let target = cur + 1;
        let Some(id) = self.history.get(target).cloned() else {
            return Ok(None);
        };
        let bytes = self.restore_msgpack(&id)?;
        self.cursor = Some(target);
        Ok(Some((id, bytes)))
    }

    /// Clear all stored snapshots and reset undo/redo cursors.
    pub fn clear(&mut self) {
        self.history.clear();
        self.snapshots.clear();
        self.chunk_pool.clear();
        self.cursor = None;
    }

    /// Compute O(changed) structural diff between two retained snapshots.
    pub fn diff_snapshots(
        &self,
        from_id: &str,
        to_id: &str,
    ) -> Result<SnapshotDiff, WubaijiIoError> {
        let a = self
            .snapshots
            .get(from_id)
            .ok_or_else(|| WubaijiIoError::NotFound(format!("unknown snapshot_id: {from_id}")))?;
        let b = self
            .snapshots
            .get(to_id)
            .ok_or_else(|| WubaijiIoError::NotFound(format!("unknown snapshot_id: {to_id}")))?;
        let mut diff = SnapshotDiff::default();
        diff_nodes(&a.root, &b.root, "", &mut diff);
        Ok(diff)
    }

    fn intern_chunk(&mut self, bytes: Vec<u8>) -> ([u8; 32], Arc<[u8]>) {
        let mut hasher = Sha256::new();
        hasher.update(b"leaf:");
        hasher.update(&bytes);
        let hash: [u8; 32] = hasher.finalize().into();

        if let Some(existing) = self.chunk_pool.get(&hash).and_then(Weak::upgrade)
            && existing.as_ref() == bytes.as_slice()
        {
            return (hash, existing);
        }

        let arc: Arc<[u8]> = Arc::from(bytes);
        self.chunk_pool.insert(hash, Arc::downgrade(&arc));
        (hash, arc)
    }

    fn build_node(
        &mut self,
        value: &Value,
        prev_hint: Option<&SnapshotNode>,
        depth: usize,
    ) -> Result<Arc<SnapshotNode>, WubaijiIoError> {
        if depth < MAX_DECOMPOSE_DEPTH {
            match value {
                Value::Map(pairs) if pairs.iter().all(|(k, _)| k.is_str()) => {
                    let prev_entries = match prev_hint {
                        Some(SnapshotNode {
                            kind: SnapshotKind::Map { entries, .. },
                            ..
                        }) => Some(entries),
                        _ => None,
                    };

                    let mut keys = Vec::with_capacity(pairs.len());
                    let mut entries = HashMap::with_capacity(pairs.len());
                    let mut hasher = Sha256::new();
                    hasher.update(b"map:");
                    hasher.update((pairs.len() as u64).to_le_bytes());
                    let mut leaf_count = 0usize;

                    for (k_val, v_val) in pairs {
                        let key = k_val.as_str().unwrap_or_default().to_owned();
                        let child_hint = prev_entries.and_then(|m| m.get(&key)).map(Arc::as_ref);
                        let child = self.build_node(v_val, child_hint, depth + 1)?;
                        hasher.update((key.len() as u64).to_le_bytes());
                        hasher.update(key.as_bytes());
                        hasher.update(&child.hash);
                        leaf_count += child.leaf_count;
                        keys.push(key.clone());
                        entries.insert(key, child);
                    }

                    let hash: [u8; 32] = hasher.finalize().into();
                    if let Some(prev) = prev_hint
                        && prev.hash == hash
                    {
                        // Content-identical subtree: share the exact prior Arc!
                        return Ok(Arc::new(prev.clone()));
                    }
                    return Ok(Arc::new(SnapshotNode {
                        hash,
                        leaf_count,
                        kind: SnapshotKind::Map { keys, entries },
                    }));
                }
                Value::Array(items) if !items.is_empty() => {
                    let mut prev_items = Vec::new();
                    if let Some(SnapshotNode {
                        kind: SnapshotKind::Array(vec_node),
                        ..
                    }) = prev_hint
                    {
                        vec_node.collect_nodes(&mut prev_items);
                    }

                    let mut built = Vec::with_capacity(items.len());
                    for (idx, item) in items.iter().enumerate() {
                        let hint = prev_items.get(idx).map(|a| a.as_ref());
                        built.push(self.build_node(item, hint, depth + 1)?);
                    }
                    let radix = PersistentRadixVec::from_items(built);
                    let hash = radix.hash;
                    let leaf_count = radix.leaf_count;
                    if let Some(prev) = prev_hint
                        && prev.hash == hash
                    {
                        return Ok(Arc::new(prev.clone()));
                    }
                    return Ok(Arc::new(SnapshotNode {
                        hash,
                        leaf_count,
                        kind: SnapshotKind::Array(radix),
                    }));
                }
                _ => {}
            }
        }

        let mut raw = Vec::new();
        rmpv::encode::write_value(&mut raw, value)
            .map_err(|e| WubaijiIoError::Codec(format!("msgpack encode failed for chunk: {e}")))?;
        let (hash, arc) = self.intern_chunk(raw);
        Ok(Arc::new(SnapshotNode {
            hash,
            leaf_count: 1,
            kind: SnapshotKind::Leaf(arc),
        }))
    }
}

fn reconstruct_value(node: &SnapshotNode) -> Result<Value, WubaijiIoError> {
    match &node.kind {
        SnapshotKind::Leaf(bytes) => {
            let mut cursor = Cursor::new(bytes.as_ref());
            rmpv::decode::read_value(&mut cursor).map_err(|e| {
                WubaijiIoError::CorruptData(format!("corrupt cached chunk msgpack: {e}"))
            })
        }
        SnapshotKind::Map { keys, entries } => {
            let mut pairs = Vec::with_capacity(keys.len());
            for k in keys {
                if let Some(child) = entries.get(k) {
                    pairs.push((Value::String(k.as_str().into()), reconstruct_value(child)?));
                }
            }
            Ok(Value::Map(pairs))
        }
        SnapshotKind::Array(radix) => {
            let mut leaves = Vec::with_capacity(radix.len);
            radix.collect_nodes(&mut leaves);
            let mut items = Vec::with_capacity(leaves.len());
            for leaf in leaves {
                items.push(reconstruct_value(leaf)?);
            }
            Ok(Value::Array(items))
        }
    }
}

fn encode_node_msgpack(node: &SnapshotNode) -> Vec<u8> {
    match &node.kind {
        SnapshotKind::Leaf(bytes) => bytes.to_vec(),
        _ => {
            let Ok(val) = reconstruct_value(node) else {
                return Vec::new();
            };
            let mut out = Vec::new();
            let _ = rmpv::encode::write_value(&mut out, &val);
            out
        }
    }
}

fn join_path(prefix: &str, key: &str) -> String {
    if prefix.is_empty() {
        key.to_owned()
    } else {
        format!("{prefix}.{key}")
    }
}

fn emit_added(node: &SnapshotNode, path: &str, diff: &mut SnapshotDiff) {
    match &node.kind {
        SnapshotKind::Map { keys, entries } => {
            for k in keys {
                if let Some(child) = entries.get(k) {
                    emit_added(child, &join_path(path, k), diff);
                }
            }
        }
        SnapshotKind::Array(radix) => {
            let mut leaves = Vec::with_capacity(radix.len);
            radix.collect_nodes(&mut leaves);
            for (idx, child) in leaves.into_iter().enumerate() {
                emit_added(child, &format!("{path}[{idx}]"), diff);
            }
        }
        SnapshotKind::Leaf(bytes) => {
            let p = path.to_owned();
            diff.added.push(p.clone());
            diff.changed_entries.push((p, Some(bytes.to_vec())));
        }
    }
}

fn emit_removed(node: &SnapshotNode, path: &str, diff: &mut SnapshotDiff) {
    match &node.kind {
        SnapshotKind::Map { keys, entries } => {
            for k in keys {
                if let Some(child) = entries.get(k) {
                    emit_removed(child, &join_path(path, k), diff);
                }
            }
        }
        SnapshotKind::Array(radix) => {
            let mut leaves = Vec::with_capacity(radix.len);
            radix.collect_nodes(&mut leaves);
            for (idx, child) in leaves.into_iter().enumerate() {
                emit_removed(child, &format!("{path}[{idx}]"), diff);
            }
        }
        SnapshotKind::Leaf(_) => {
            let p = path.to_owned();
            diff.removed.push(p.clone());
            diff.changed_entries.push((p, None));
        }
    }
}

fn diff_nodes(a: &Arc<SnapshotNode>, b: &Arc<SnapshotNode>, path: &str, diff: &mut SnapshotDiff) {
    if Arc::ptr_eq(a, b) || a.hash == b.hash {
        diff.unchanged_leaves += a.leaf_count;
        return;
    }

    match (&a.kind, &b.kind) {
        (
            SnapshotKind::Map {
                keys: keys_a,
                entries: map_a,
            },
            SnapshotKind::Map {
                keys: keys_b,
                entries: map_b,
            },
        ) => {
            for k in keys_a {
                if !map_b.contains_key(k)
                    && let Some(child_a) = map_a.get(k)
                {
                    emit_removed(child_a, &join_path(path, k), diff);
                }
            }
            for k in keys_b {
                let child_path = join_path(path, k);
                match (map_a.get(k), map_b.get(k)) {
                    (Some(ca), Some(cb)) => diff_nodes(ca, cb, &child_path, diff),
                    (None, Some(cb)) => emit_added(cb, &child_path, diff),
                    _ => {}
                }
            }
        }
        (SnapshotKind::Array(ra), SnapshotKind::Array(rb)) => {
            if ra.root.is_some() && rb.root.is_some() && ra.shift == rb.shift {
                let stride = RADIX_WIDTH.pow((ra.shift / RADIX_BITS) as u32 + 1);
                diff_radix_nodes(ra.root.as_ref(), rb.root.as_ref(), 0, stride, path, diff);
            } else {
                let mut a_leaves = Vec::new();
                let mut b_leaves = Vec::new();
                ra.collect_nodes(&mut a_leaves);
                rb.collect_nodes(&mut b_leaves);
                let max_len = a_leaves.len().max(b_leaves.len());
                for i in 0..max_len {
                    let child_path = format!("{path}[{i}]");
                    match (a_leaves.get(i), b_leaves.get(i)) {
                        (Some(la), Some(lb)) => diff_nodes(la, lb, &child_path, diff),
                        (None, Some(lb)) => emit_added(lb, &child_path, diff),
                        (Some(la), None) => emit_removed(la, &child_path, diff),
                        (None, None) => {}
                    }
                }
            }
        }
        _ => {
            let p = path.to_owned();
            diff.modified.push(p.clone());
            diff.changed_entries.push((p, Some(encode_node_msgpack(b))));
        }
    }
}
