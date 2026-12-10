//! Strict recursive-descent math expression lexer, parser, and AST budget validator.
//!
//! Matches the frozen Python strict expression sandbox (`src/utils/safe_expression.py`):
//! - `STRICT_MAX_LEN = 4096`
//! - `STRICT_MAX_NODES = 256`
//! - `STRICT_MAX_DEPTH = 16`
//! - `STRICT_MAX_LITERALS = 32`
//! - `STRICT_MAX_LITERAL_ABS = 1e6`
//! - `STRICT_MAX_CALLS = 64`
//! - `STRICT_MAX_POW_EXP = 8` (integer constant exponent only)
//! - Exact 22-function allowlist: `sin`, `cos`, `tan`, `atan2`, `sqrt`, `exp`, `log`, `abs`,
//!   `floor`, `ceil`, `sign`, `where`, `minimum`, `maximum`, `clip`, `noise`, `roll`, `gather`,
//!   `vsum`, `vmean`, `vmin`, `vmax`.

use std::collections::{BTreeSet, HashSet};

use crate::error::ExprError;

/// Maximum UTF-8 byte length of a single strict expression.
pub const STRICT_MAX_LEN: usize = 4096;
/// Maximum total AST nodes in a single strict expression.
pub const STRICT_MAX_NODES: usize = 256;
/// Maximum AST and parenthesis nesting depth in a single strict expression.
pub const STRICT_MAX_DEPTH: usize = 16;
/// Maximum numeric literals allowed in a single strict expression.
pub const STRICT_MAX_LITERALS: usize = 32;
/// Maximum absolute magnitude of any numeric literal in a single strict expression.
pub const STRICT_MAX_LITERAL_ABS: f64 = 1.0e6;
/// Maximum function calls allowed in a single strict expression.
pub const STRICT_MAX_CALLS: usize = 64;
/// Maximum absolute integer exponent allowed for `**` in a single strict expression.
pub const STRICT_MAX_POW_EXP: i32 = 8;

/// Built-in mathematical constant identifiers exposed in strict mode.
pub const STRICT_CONSTANT_NAMES: &[&str] = &["pi", "tau", "e"];

/// Exact allowlisted pure vector math functions matching `safe_expression.py::_STRICT_FUNC_NAMES`.
pub const STRICT_FUNCTION_NAMES: &[&str] = &[
    "sin", "cos", "tan", "atan2", "sqrt", "exp", "log", "abs", "floor", "ceil", "sign", "where",
    "minimum", "maximum", "clip", "noise", "roll", "gather", "vsum", "vmean", "vmin", "vmax",
];

/// Python keywords explicitly rejected with clear sandbox errors.
const FORBIDDEN_KEYWORDS: &[&str] = &[
    "lambda", "import", "from", "for", "in", "is", "def", "class", "return", "yield", "await",
    "async", "with", "as", "try", "except", "finally", "raise", "assert", "del", "global",
    "nonlocal", "pass", "break", "continue", "while", "elif", "True", "False", "None",
];

/// Configurable AST compilation budgets.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ExprLimits {
    pub max_len: usize,
    pub max_nodes: usize,
    pub max_depth: usize,
    pub max_literals: usize,
    pub max_literal_abs: f64,
    pub max_calls: usize,
    pub max_pow_exp: i32,
}

impl ExprLimits {
    /// Frozen production strict sandbox limits matching `safe_expression.py`.
    #[must_use]
    pub const fn strict() -> Self {
        Self {
            max_len: STRICT_MAX_LEN,
            max_nodes: STRICT_MAX_NODES,
            max_depth: STRICT_MAX_DEPTH,
            max_literals: STRICT_MAX_LITERALS,
            max_literal_abs: STRICT_MAX_LITERAL_ABS,
            max_calls: STRICT_MAX_CALLS,
            max_pow_exp: STRICT_MAX_POW_EXP,
        }
    }
}

impl Default for ExprLimits {
    fn default() -> Self {
        Self::strict()
    }
}

/// Returns `true` if `name` is one of the allowlisted strict builtin functions.
#[must_use]
pub fn is_strict_function(name: &str) -> bool {
    STRICT_FUNCTION_NAMES.contains(&name)
}

/// Returns `true` if `name` is one of the strict mathematical constants (`pi`, `tau`, `e`).
#[must_use]
pub fn is_strict_constant(name: &str) -> bool {
    STRICT_CONSTANT_NAMES.contains(&name)
}

/// Returns `true` if `name` is a valid public ASCII identifier (non-empty, not starting with `_`).
#[must_use]
pub fn is_valid_public_ident(name: &str) -> bool {
    let mut chars = name.chars();
    let Some(first) = chars.next() else {
        return false;
    };
    if first == '_' || !(first.is_ascii_alphabetic()) {
        return false;
    }
    chars.all(|c| c.is_ascii_alphanumeric() || c == '_') && !FORBIDDEN_KEYWORDS.contains(&name)
}

/// Unary operators permitted in strict AST mode.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UnaryOp {
    Pos,
    Neg,
    Not,
}

/// Binary arithmetic operators permitted in strict AST mode.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BinaryOp {
    Add,
    Sub,
    Mul,
    Div,
    FloorDiv,
    Mod,
}

/// Boolean short-circuit operators permitted in strict AST mode.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BoolOp {
    And,
    Or,
}

/// Comparison operators permitted in strict AST mode.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CompareOp {
    Eq,
    NotEq,
    Lt,
    LtE,
    Gt,
    GtE,
}

/// Enumerated allowlisted pure function identifiers (resolved once at compile time).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BuiltinFn {
    Sin,
    Cos,
    Tan,
    Atan2,
    Sqrt,
    Exp,
    Log,
    Abs,
    Floor,
    Ceil,
    Sign,
    Where,
    Minimum,
    Maximum,
    Clip,
    Noise,
    Roll,
    Gather,
    VSum,
    VMean,
    VMin,
    VMax,
}

impl BuiltinFn {
    /// Resolve function name against the frozen allowlist.
    #[must_use]
    pub fn parse(name: &str) -> Option<Self> {
        match name {
            "sin" => Some(Self::Sin),
            "cos" => Some(Self::Cos),
            "tan" => Some(Self::Tan),
            "atan2" => Some(Self::Atan2),
            "sqrt" => Some(Self::Sqrt),
            "exp" => Some(Self::Exp),
            "log" => Some(Self::Log),
            "abs" => Some(Self::Abs),
            "floor" => Some(Self::Floor),
            "ceil" => Some(Self::Ceil),
            "sign" => Some(Self::Sign),
            "where" => Some(Self::Where),
            "minimum" => Some(Self::Minimum),
            "maximum" => Some(Self::Maximum),
            "clip" => Some(Self::Clip),
            "noise" => Some(Self::Noise),
            "roll" => Some(Self::Roll),
            "gather" => Some(Self::Gather),
            "vsum" => Some(Self::VSum),
            "vmean" => Some(Self::VMean),
            "vmin" => Some(Self::VMin),
            "vmax" => Some(Self::VMax),
            _ => None,
        }
    }

    /// Expected exact positional argument count.
    #[must_use]
    pub const fn arity(self) -> usize {
        match self {
            Self::Sin
            | Self::Cos
            | Self::Tan
            | Self::Sqrt
            | Self::Exp
            | Self::Log
            | Self::Abs
            | Self::Floor
            | Self::Ceil
            | Self::Sign
            | Self::Noise
            | Self::VSum
            | Self::VMean
            | Self::VMin
            | Self::VMax => 1,
            Self::Atan2 | Self::Minimum | Self::Maximum | Self::Roll | Self::Gather => 2,
            Self::Where | Self::Clip => 3,
        }
    }
}

/// Validated strict expression AST node.
#[derive(Debug, Clone, PartialEq)]
pub enum Expr {
    /// Finite `f64` numeric literal bounded by `|v| <= max_literal_abs`.
    Number(f64),
    /// Built-in math constant (`pi`, `tau`, `e`).
    Const(f64),
    /// Public declared variable name.
    Ident(String),
    /// Unary operation (`+x`, `-x`, `not x`).
    Unary { op: UnaryOp, operand: Box<Expr> },
    /// Binary arithmetic operation (`+`, `-`, `*`, `/`, `//`, `%`).
    Binary {
        op: BinaryOp,
        left: Box<Expr>,
        right: Box<Expr>,
    },
    /// Bounded integer power `base ** exp` (`|exp| <= STRICT_MAX_POW_EXP`).
    Pow { base: Box<Expr>, exp: i32 },
    /// Boolean `and` / `or` expression.
    BoolOp { op: BoolOp, values: Vec<Expr> },
    /// Single or chained comparison `left op0 c0 op1 c1 ...`.
    Compare {
        left: Box<Expr>,
        ops: Vec<CompareOp>,
        comparators: Vec<Expr>,
    },
    /// Conditional expression `body if test else orelse`.
    IfExp {
        test: Box<Expr>,
        body: Box<Expr>,
        orelse: Box<Expr>,
    },
    /// Call to a strictly allowlisted pure math/vector builtin.
    Call { func: BuiltinFn, args: Vec<Expr> },
}

/// Precompiled, validated strict expression ready for repeated zero-parse evaluation.
#[derive(Debug, Clone, PartialEq)]
pub struct StrictExpression {
    source: String,
    root: Expr,
    node_count: usize,
    referenced: Vec<String>,
}

impl StrictExpression {
    /// Original trimmed expression source string.
    #[must_use]
    pub fn source(&self) -> &str {
        &self.source
    }

    /// Validated AST root.
    #[must_use]
    pub fn root(&self) -> &Expr {
        &self.root
    }

    /// Total AST node count accounted against work budgets.
    #[must_use]
    pub const fn node_count(&self) -> usize {
        self.node_count
    }

    /// Sorted distinct non-constant identifiers referenced by this expression.
    #[must_use]
    pub fn referenced_names(&self) -> &[String] {
        &self.referenced
    }
}

#[derive(Debug, Clone, PartialEq)]
enum Token {
    Int(i64, f64),
    Float(f64),
    Ident(String),
    Plus,
    Minus,
    Star,
    StarStar,
    Slash,
    SlashSlash,
    Percent,
    LParen,
    RParen,
    Comma,
    EqEq,
    NotEq,
    Lt,
    LtE,
    Gt,
    GtE,
    KwIf,
    KwElse,
    KwAnd,
    KwOr,
    KwNot,
    Eof,
}

fn tokenize(src: &str, max_depth: usize, max_literal_abs: f64) -> Result<Vec<Token>, ExprError> {
    let bytes = src.as_bytes();
    let len = bytes.len();
    let mut i = 0usize;
    let mut paren_depth = 0usize;
    let mut tokens = Vec::with_capacity(len / 2 + 1);

    while i < len {
        let b = bytes[i];
        if b.is_ascii_whitespace() {
            i += 1;
            continue;
        }
        match b {
            b'(' => {
                paren_depth += 1;
                if paren_depth > max_depth {
                    return Err(ExprError::BudgetExceeded(format!(
                        "expression exceeds nesting depth {max_depth}"
                    )));
                }
                tokens.push(Token::LParen);
                i += 1;
            }
            b')' => {
                paren_depth = paren_depth.saturating_sub(1);
                tokens.push(Token::RParen);
                i += 1;
            }
            b'[' | b']' => {
                return Err(ExprError::Forbidden(
                    "subscripts and list literals are forbidden in strict mode".to_owned(),
                ));
            }
            b'{' | b'}' => {
                return Err(ExprError::Forbidden(
                    "dict and set literals are forbidden in strict mode".to_owned(),
                ));
            }
            b'\'' | b'"' => {
                return Err(ExprError::Forbidden(
                    "string literals are forbidden in strict mode".to_owned(),
                ));
            }
            b':' => {
                if i + 1 < len && bytes[i + 1] == b'=' {
                    return Err(ExprError::Forbidden(
                        "named expression (:=) is forbidden in strict mode".to_owned(),
                    ));
                }
                return Err(ExprError::Forbidden(
                    "colons/lambdas/slices are forbidden in strict mode".to_owned(),
                ));
            }
            b';' | b'\\' | b'@' | b'$' | b'?' | b'~' | b'&' | b'|' | b'^' | b'#' => {
                return Err(ExprError::Forbidden(format!(
                    "operator or syntax '{}' is forbidden in strict mode",
                    b as char
                )));
            }
            b',' => {
                tokens.push(Token::Comma);
                i += 1;
            }
            b'+' => {
                tokens.push(Token::Plus);
                i += 1;
            }
            b'-' => {
                tokens.push(Token::Minus);
                i += 1;
            }
            b'%' => {
                tokens.push(Token::Percent);
                i += 1;
            }
            b'*' => {
                if i + 1 < len && bytes[i + 1] == b'*' {
                    tokens.push(Token::StarStar);
                    i += 2;
                } else {
                    tokens.push(Token::Star);
                    i += 1;
                }
            }
            b'/' => {
                if i + 1 < len && bytes[i + 1] == b'/' {
                    tokens.push(Token::SlashSlash);
                    i += 2;
                } else {
                    tokens.push(Token::Slash);
                    i += 1;
                }
            }
            b'=' => {
                if i + 1 < len && bytes[i + 1] == b'=' {
                    tokens.push(Token::EqEq);
                    i += 2;
                } else {
                    return Err(ExprError::Forbidden(
                        "assignment and keyword arguments are forbidden in strict mode".to_owned(),
                    ));
                }
            }
            b'!' => {
                if i + 1 < len && bytes[i + 1] == b'=' {
                    tokens.push(Token::NotEq);
                    i += 2;
                } else {
                    return Err(ExprError::Syntax("unexpected '!'".to_owned()));
                }
            }
            b'<' => {
                if i + 1 < len && bytes[i + 1] == b'=' {
                    tokens.push(Token::LtE);
                    i += 2;
                } else if i + 1 < len && bytes[i + 1] == b'<' {
                    return Err(ExprError::Forbidden(
                        "bitshift operators are forbidden in strict mode".to_owned(),
                    ));
                } else {
                    tokens.push(Token::Lt);
                    i += 1;
                }
            }
            b'>' => {
                if i + 1 < len && bytes[i + 1] == b'=' {
                    tokens.push(Token::GtE);
                    i += 2;
                } else if i + 1 < len && bytes[i + 1] == b'>' {
                    return Err(ExprError::Forbidden(
                        "bitshift operators are forbidden in strict mode".to_owned(),
                    ));
                } else {
                    tokens.push(Token::Gt);
                    i += 1;
                }
            }
            b'.' => {
                if i + 1 < len && bytes[i + 1].is_ascii_digit() {
                    let (tok, next_i) = scan_number(src, i, max_literal_abs)?;
                    tokens.push(tok);
                    i = next_i;
                } else {
                    return Err(ExprError::Forbidden(
                        "attribute access (.) is forbidden in strict mode".to_owned(),
                    ));
                }
            }
            b'0'..=b'9' => {
                let (tok, next_i) = scan_number(src, i, max_literal_abs)?;
                tokens.push(tok);
                i = next_i;
            }
            b'a'..=b'z' | b'A'..=b'Z' | b'_' => {
                let start = i;
                i += 1;
                while i < len && (bytes[i].is_ascii_alphanumeric() || bytes[i] == b'_') {
                    i += 1;
                }
                let word = &src[start..i];
                if word == "if" {
                    tokens.push(Token::KwIf);
                } else if word == "else" {
                    tokens.push(Token::KwElse);
                } else if word == "and" {
                    tokens.push(Token::KwAnd);
                } else if word == "or" {
                    tokens.push(Token::KwOr);
                } else if word == "not" {
                    tokens.push(Token::KwNot);
                } else if FORBIDDEN_KEYWORDS.contains(&word) {
                    return Err(ExprError::Forbidden(format!(
                        "strict mode forbids keyword: {word}"
                    )));
                } else {
                    tokens.push(Token::Ident(word.to_owned()));
                }
            }
            _ => {
                return Err(ExprError::Syntax(format!(
                    "unexpected byte 0x{b:02x} at offset {i}"
                )));
            }
        }
    }

    tokens.push(Token::Eof);
    Ok(tokens)
}

fn scan_number(src: &str, start: usize, max_literal_abs: f64) -> Result<(Token, usize), ExprError> {
    let bytes = src.as_bytes();
    let len = bytes.len();
    let mut i = start;
    let mut is_float = false;

    if bytes[i] == b'0' && i + 1 < len {
        let next = bytes[i + 1];
        if matches!(next, b'x' | b'X' | b'b' | b'B' | b'o' | b'O') {
            return Err(ExprError::Forbidden(
                "non-decimal integer literals are forbidden in strict mode".to_owned(),
            ));
        }
    }

    while i < len && bytes[i].is_ascii_digit() {
        i += 1;
    }
    if i < len && bytes[i] == b'.' {
        if i + 1 < len && (bytes[i + 1].is_ascii_alphabetic() || bytes[i + 1] == b'_') {
            return Err(ExprError::Forbidden(
                "attribute access (.) is forbidden in strict mode".to_owned(),
            ));
        }
        is_float = true;
        i += 1;
        while i < len && bytes[i].is_ascii_digit() {
            i += 1;
        }
    }
    if i < len && matches!(bytes[i], b'e' | b'E') {
        is_float = true;
        i += 1;
        if i < len && matches!(bytes[i], b'+' | b'-') {
            i += 1;
        }
        let exp_start = i;
        while i < len && bytes[i].is_ascii_digit() {
            i += 1;
        }
        if i == exp_start {
            return Err(ExprError::Syntax(
                "invalid scientific notation exponent".to_owned(),
            ));
        }
    }
    if i < len && (bytes[i].is_ascii_alphabetic() || bytes[i] == b'_') {
        return Err(ExprError::Syntax(
            "unexpected trailing identifier after numeric literal".to_owned(),
        ));
    }

    let raw = &src[start..i];
    if raw.len() > 64 {
        return Err(ExprError::BudgetExceeded(
            "numeric literal exceeds maximum digit length".to_owned(),
        ));
    }
    let val: f64 = raw
        .parse()
        .map_err(|_| ExprError::Syntax(format!("invalid numeric literal: {raw}")))?;
    if !val.is_finite() || val.abs() > max_literal_abs {
        return Err(ExprError::BudgetExceeded(format!(
            "numeric literal out of range: {raw}"
        )));
    }
    if !is_float {
        let int_val: i64 = raw.parse().map_err(|_| {
            ExprError::BudgetExceeded(format!("numeric literal out of range: {raw}"))
        })?;
        Ok((Token::Int(int_val, val), i))
    } else {
        Ok((Token::Float(val), i))
    }
}

struct Parser<'a> {
    tokens: Vec<Token>,
    pos: usize,
    allowed_names: &'a HashSet<String>,
    limits: ExprLimits,
    nodes: usize,
    literals: usize,
    calls: usize,
    depth: usize,
    referenced: BTreeSet<String>,
}

impl<'a> Parser<'a> {
    fn new(tokens: Vec<Token>, allowed_names: &'a HashSet<String>, limits: ExprLimits) -> Self {
        Self {
            tokens,
            pos: 0,
            allowed_names,
            limits,
            nodes: 0,
            literals: 0,
            calls: 0,
            depth: 0,
            referenced: BTreeSet::new(),
        }
    }

    fn peek(&self) -> &Token {
        self.tokens.get(self.pos).unwrap_or(&Token::Eof)
    }

    fn advance(&mut self) -> Token {
        let tok = self.peek().clone();
        if self.pos < self.tokens.len() {
            self.pos += 1;
        }
        tok
    }

    fn count_node(&mut self) -> Result<(), ExprError> {
        self.nodes += 1;
        if self.nodes > self.limits.max_nodes {
            return Err(ExprError::BudgetExceeded(format!(
                "expression exceeds {} nodes",
                self.limits.max_nodes
            )));
        }
        Ok(())
    }

    fn enter_depth(&mut self) -> Result<(), ExprError> {
        self.depth += 1;
        if self.depth > self.limits.max_depth {
            return Err(ExprError::BudgetExceeded(format!(
                "expression exceeds depth {}",
                self.limits.max_depth
            )));
        }
        Ok(())
    }

    fn leave_depth(&mut self) {
        self.depth = self.depth.saturating_sub(1);
    }

    fn parse_expr(&mut self) -> Result<Expr, ExprError> {
        self.parse_if_exp()
    }

    fn parse_if_exp(&mut self) -> Result<Expr, ExprError> {
        let body = self.parse_or()?;
        if *self.peek() == Token::KwIf {
            self.advance();
            self.enter_depth()?;
            self.count_node()?;
            let test = self.parse_or()?;
            if *self.peek() != Token::KwElse {
                self.leave_depth();
                return Err(ExprError::Syntax(
                    "expected 'else' in conditional expression".to_owned(),
                ));
            }
            self.advance();
            let orelse = self.parse_if_exp()?;
            self.leave_depth();
            Ok(Expr::IfExp {
                test: Box::new(test),
                body: Box::new(body),
                orelse: Box::new(orelse),
            })
        } else {
            Ok(body)
        }
    }

    fn parse_or(&mut self) -> Result<Expr, ExprError> {
        let first = self.parse_and()?;
        if *self.peek() != Token::KwOr {
            return Ok(first);
        }
        self.enter_depth()?;
        self.count_node()?;
        let mut values = vec![first];
        while *self.peek() == Token::KwOr {
            self.advance();
            values.push(self.parse_and()?);
        }
        self.leave_depth();
        Ok(Expr::BoolOp {
            op: BoolOp::Or,
            values,
        })
    }

    fn parse_and(&mut self) -> Result<Expr, ExprError> {
        let first = self.parse_not()?;
        if *self.peek() != Token::KwAnd {
            return Ok(first);
        }
        self.enter_depth()?;
        self.count_node()?;
        let mut values = vec![first];
        while *self.peek() == Token::KwAnd {
            self.advance();
            values.push(self.parse_not()?);
        }
        self.leave_depth();
        Ok(Expr::BoolOp {
            op: BoolOp::And,
            values,
        })
    }

    fn parse_not(&mut self) -> Result<Expr, ExprError> {
        if *self.peek() == Token::KwNot {
            self.advance();
            self.enter_depth()?;
            self.count_node()?;
            let operand = self.parse_not()?;
            self.leave_depth();
            Ok(Expr::Unary {
                op: UnaryOp::Not,
                operand: Box::new(operand),
            })
        } else {
            self.parse_compare()
        }
    }

    fn parse_compare(&mut self) -> Result<Expr, ExprError> {
        let left = self.parse_additive()?;
        let Some(first_op) = peek_compare_op(self.peek()) else {
            return Ok(left);
        };
        self.enter_depth()?;
        self.count_node()?;
        let mut ops = vec![first_op];
        self.advance();
        let mut comparators = vec![self.parse_additive()?];
        while let Some(op) = peek_compare_op(self.peek()) {
            self.count_node()?;
            self.advance();
            ops.push(op);
            comparators.push(self.parse_additive()?);
        }
        self.leave_depth();
        Ok(Expr::Compare {
            left: Box::new(left),
            ops,
            comparators,
        })
    }

    fn parse_additive(&mut self) -> Result<Expr, ExprError> {
        let mut left = self.parse_multiplicative()?;
        let mut chain_depth = 0usize;
        while matches!(self.peek(), Token::Plus | Token::Minus) {
            let op = match self.advance() {
                Token::Plus => BinaryOp::Add,
                _ => BinaryOp::Sub,
            };
            chain_depth += 1;
            self.enter_depth()?;
            self.count_node()?;
            let right = self.parse_multiplicative()?;
            left = Expr::Binary {
                op,
                left: Box::new(left),
                right: Box::new(right),
            };
        }
        for _ in 0..chain_depth {
            self.leave_depth();
        }
        Ok(left)
    }

    fn parse_multiplicative(&mut self) -> Result<Expr, ExprError> {
        let mut left = self.parse_unary()?;
        let mut chain_depth = 0usize;
        while matches!(
            self.peek(),
            Token::Star | Token::Slash | Token::SlashSlash | Token::Percent
        ) {
            let op = match self.advance() {
                Token::Star => BinaryOp::Mul,
                Token::Slash => BinaryOp::Div,
                Token::SlashSlash => BinaryOp::FloorDiv,
                _ => BinaryOp::Mod,
            };
            chain_depth += 1;
            self.enter_depth()?;
            self.count_node()?;
            let right = self.parse_unary()?;
            left = Expr::Binary {
                op,
                left: Box::new(left),
                right: Box::new(right),
            };
        }
        for _ in 0..chain_depth {
            self.leave_depth();
        }
        Ok(left)
    }

    fn parse_unary(&mut self) -> Result<Expr, ExprError> {
        match self.peek() {
            Token::Plus => {
                self.advance();
                self.enter_depth()?;
                self.count_node()?;
                let operand = self.parse_unary()?;
                self.leave_depth();
                Ok(Expr::Unary {
                    op: UnaryOp::Pos,
                    operand: Box::new(operand),
                })
            }
            Token::Minus => {
                self.advance();
                self.enter_depth()?;
                self.count_node()?;
                let operand = self.parse_unary()?;
                self.leave_depth();
                Ok(Expr::Unary {
                    op: UnaryOp::Neg,
                    operand: Box::new(operand),
                })
            }
            _ => self.parse_power(),
        }
    }

    fn parse_power(&mut self) -> Result<Expr, ExprError> {
        let base = self.parse_primary()?;
        if *self.peek() == Token::StarStar {
            self.advance();
            self.enter_depth()?;
            self.count_node()?;
            let exp = match self.advance() {
                Token::Int(raw, _) => {
                    self.count_node()?;
                    self.count_literal()?;
                    if raw.abs() > i64::from(self.limits.max_pow_exp) {
                        self.leave_depth();
                        return Err(ExprError::BudgetExceeded(format!(
                            "power exponent must be an integer constant with |e| <= {}",
                            self.limits.max_pow_exp
                        )));
                    }
                    raw as i32
                }
                _ => {
                    self.leave_depth();
                    return Err(ExprError::Forbidden(format!(
                        "power exponent must be an integer constant with |e| <= {}",
                        self.limits.max_pow_exp
                    )));
                }
            };
            if *self.peek() == Token::StarStar {
                self.leave_depth();
                return Err(ExprError::Forbidden(
                    "chained power exponents are forbidden in strict mode".to_owned(),
                ));
            }
            self.leave_depth();
            Ok(Expr::Pow {
                base: Box::new(base),
                exp,
            })
        } else {
            Ok(base)
        }
    }

    fn count_literal(&mut self) -> Result<(), ExprError> {
        self.literals += 1;
        if self.literals > self.limits.max_literals {
            return Err(ExprError::BudgetExceeded(format!(
                "expression exceeds {} numeric literals",
                self.limits.max_literals
            )));
        }
        Ok(())
    }

    fn parse_primary(&mut self) -> Result<Expr, ExprError> {
        match self.advance() {
            Token::Int(_, val) | Token::Float(val) => {
                self.enter_depth()?;
                self.count_node()?;
                self.count_literal()?;
                self.leave_depth();
                Ok(Expr::Number(val))
            }
            Token::Ident(name) => {
                if *self.peek() == Token::LParen {
                    self.parse_call(&name)
                } else {
                    self.parse_ident(name)
                }
            }
            Token::LParen => {
                if *self.peek() == Token::RParen {
                    return Err(ExprError::Forbidden(
                        "tuple literals are forbidden in strict mode".to_owned(),
                    ));
                }
                let inner = self.parse_expr()?;
                if *self.peek() == Token::Comma {
                    return Err(ExprError::Forbidden(
                        "tuple literals are forbidden in strict mode".to_owned(),
                    ));
                }
                if *self.peek() != Token::RParen {
                    return Err(ExprError::Syntax("expected closing ')'".to_owned()));
                }
                self.advance();
                if *self.peek() == Token::LParen {
                    return Err(ExprError::Forbidden(
                        "only whitelisted vector functions are callable".to_owned(),
                    ));
                }
                Ok(inner)
            }
            Token::Eof => Err(ExprError::Syntax("unexpected end of expression".to_owned())),
            other => Err(ExprError::Syntax(format!("unexpected token: {other:?}"))),
        }
    }

    fn parse_ident(&mut self, name: String) -> Result<Expr, ExprError> {
        self.enter_depth()?;
        self.count_node()?;
        self.leave_depth();
        if name.starts_with('_') {
            return Err(ExprError::InvalidName(format!(
                "name is not allowed: {name}"
            )));
        }
        match name.as_str() {
            "pi" => Ok(Expr::Const(std::f64::consts::PI)),
            "tau" => Ok(Expr::Const(std::f64::consts::TAU)),
            "e" => Ok(Expr::Const(std::f64::consts::E)),
            _ => {
                if is_strict_function(&name) {
                    return Err(ExprError::Forbidden(format!(
                        "function '{name}' must be called directly"
                    )));
                }
                if !self.allowed_names.contains(&name) {
                    return Err(ExprError::InvalidName(format!(
                        "name is not allowed: {name}"
                    )));
                }
                self.referenced.insert(name.clone());
                Ok(Expr::Ident(name))
            }
        }
    }

    fn parse_call(&mut self, name: &str) -> Result<Expr, ExprError> {
        self.calls += 1;
        if self.calls > self.limits.max_calls {
            return Err(ExprError::BudgetExceeded(format!(
                "expression exceeds {} function calls",
                self.limits.max_calls
            )));
        }
        let Some(func) = BuiltinFn::parse(name) else {
            return Err(ExprError::Forbidden(
                "only whitelisted vector functions are callable".to_owned(),
            ));
        };
        // Consume '('
        self.advance();
        self.enter_depth()?;
        self.count_node()?;
        let mut args = Vec::new();
        if *self.peek() != Token::RParen {
            loop {
                args.push(self.parse_expr()?);
                if *self.peek() == Token::Comma {
                    self.advance();
                    if *self.peek() == Token::RParen {
                        break;
                    }
                } else {
                    break;
                }
            }
        }
        if *self.peek() != Token::RParen {
            self.leave_depth();
            return Err(ExprError::Syntax(format!(
                "expected ')' after arguments to {name}"
            )));
        }
        self.advance();
        self.leave_depth();
        if *self.peek() == Token::LParen {
            return Err(ExprError::Forbidden(
                "only whitelisted vector functions are callable".to_owned(),
            ));
        }
        let expected = func.arity();
        if args.len() != expected {
            return Err(ExprError::Syntax(format!(
                "function '{name}' expects {expected} argument(s), got {}",
                args.len()
            )));
        }
        Ok(Expr::Call { func, args })
    }
}

const fn peek_compare_op(tok: &Token) -> Option<CompareOp> {
    match tok {
        Token::EqEq => Some(CompareOp::Eq),
        Token::NotEq => Some(CompareOp::NotEq),
        Token::Lt => Some(CompareOp::Lt),
        Token::LtE => Some(CompareOp::LtE),
        Token::Gt => Some(CompareOp::Gt),
        Token::GtE => Some(CompareOp::GtE),
        _ => None,
    }
}

fn measure_tree_depth(expr: &Expr) -> usize {
    match expr {
        Expr::Number(_) | Expr::Const(_) | Expr::Ident(_) => 1,
        Expr::Unary { operand, .. } | Expr::Pow { base: operand, .. } => {
            1 + measure_tree_depth(operand)
        }
        Expr::Binary { left, right, .. } => {
            1 + measure_tree_depth(left).max(measure_tree_depth(right))
        }
        Expr::BoolOp { values, .. } => 1 + values.iter().map(measure_tree_depth).max().unwrap_or(0),
        Expr::Compare {
            left, comparators, ..
        } => {
            let rhs = comparators
                .iter()
                .map(measure_tree_depth)
                .max()
                .unwrap_or(0);
            1 + measure_tree_depth(left).max(rhs)
        }
        Expr::IfExp { test, body, orelse } => {
            1 + measure_tree_depth(test)
                .max(measure_tree_depth(body))
                .max(measure_tree_depth(orelse))
        }
        Expr::Call { args, .. } => 1 + args.iter().map(measure_tree_depth).max().unwrap_or(0),
    }
}

/// Compile an untrusted math expression using the frozen strict sandbox budgets.
pub fn compile_strict_expression(
    expr: &str,
    allowed_names: &HashSet<String>,
) -> Result<StrictExpression, ExprError> {
    compile_strict_expression_with_limits(expr, allowed_names, ExprLimits::strict())
}

/// Compile an untrusted math expression using explicit [`ExprLimits`].
pub fn compile_strict_expression_with_limits(
    expr: &str,
    allowed_names: &HashSet<String>,
    limits: ExprLimits,
) -> Result<StrictExpression, ExprError> {
    let trimmed = expr.trim();
    if trimmed.is_empty() {
        return Err(ExprError::Syntax("expression is empty".to_owned()));
    }
    if trimmed.len() > limits.max_len {
        return Err(ExprError::BudgetExceeded(
            "expression source too long".to_owned(),
        ));
    }
    let tokens = tokenize(trimmed, limits.max_depth, limits.max_literal_abs)?;
    let mut parser = Parser::new(tokens, allowed_names, limits);
    let root = parser.parse_expr()?;
    if *parser.peek() != Token::Eof {
        return Err(ExprError::Syntax(format!(
            "unexpected trailing token: {:?}",
            parser.peek()
        )));
    }
    if measure_tree_depth(&root) > limits.max_depth {
        return Err(ExprError::BudgetExceeded(format!(
            "expression exceeds depth {}",
            limits.max_depth
        )));
    }
    Ok(StrictExpression {
        source: trimmed.to_owned(),
        root,
        node_count: parser.nodes,
        referenced: parser.referenced.into_iter().collect(),
    })
}
