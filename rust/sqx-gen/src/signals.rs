//! Port of signal building and `run_backtest` from `sqx.engine`.
//!
//! A `Cache` is per attempt, like `IndicatorCache()` in the Python runner, and
//! is keyed by (indicator, params, output) so only the output a rule actually
//! uses is computed.

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::Rc;
use std::time::Instant;

use serde_json::{json, Map, Value};

use crate::catalogue::Ind;
use crate::ctx::Ctx;
use crate::indicators::{args_from_params, compute_subset, Series};
use crate::kernel::{simulate, Dist, OrderDist, Sim, Trade};
use crate::metrics::segment_metrics;

/// Indicator arrays shared across attempts.  One serve process keeps a single
/// store, so a param set drawn again is free -- the Rust twin of the Python
/// indicator cache.
#[derive(Default)]
pub struct StoreInner {
    map: HashMap<(String, Vec<u64>, String), (Rc<Vec<f64>>, usize)>,
    /// Insertion order for oldest-first eviction (FIFO).
    order: std::collections::VecDeque<(String, Vec<u64>, String, usize)>,
    elems: usize,
}
/// Shared indicator arrays, bounded by elements rather than entries: an M1
/// array is tens of millions of f64s, so an entry cap of a few thousand would
/// still reach gigabytes.  Clearing on the budget keeps a serve process flat.
pub type Store = Rc<RefCell<StoreInner>>;
const STORE_MAX_ELEMS: usize = 24_000_000; // ~192 MB of f64 payload

pub struct Cache {
    store: Store,
    pub computes: usize,
}

impl Cache {
    pub fn new() -> Cache {
        Cache {
            store: Store::default(),
            computes: 0,
        }
    }

    /// A cache over an existing store: results outlive the attempt.
    pub fn shared(store: Store) -> Cache {
        Cache {
            store,
            computes: 0,
        }
    }

    fn get(&mut self, ind: &Ind, args: &[f64], key: &str, ctx: &Ctx) -> Rc<Vec<f64>> {
        let k = (
            ind.id.clone(),
            args.iter().map(|a| a.to_bits()).collect::<Vec<u64>>(),
            key.to_string(),
        );
        if let Some((v, _)) = self.store.borrow().map.get(&k) {
            return v.clone();
        }
        self.computes += 1;
        let s = Series {
            open: &ctx.tf_open,
            high: &ctx.tf_high,
            low: &ctx.tf_low,
            close: &ctx.tf_close,
            volume: &ctx.tf_volume,
        };
        let out = Rc::new(compute_subset(&ind.id, args, &s, &ctx.tf_ts, ind, key));
        let len = out.len();
        let mut store = self.store.borrow_mut();
        // Evict oldest entries until the new array fits.  Clearing the whole
        // store on the first miss past the budget threw away recent reuse and
        // made every attempt after the fill pay cold compute again.
        while store.elems + len > STORE_MAX_ELEMS {
            let Some((ok, oa, okey, oe)) = store.order.pop_front() else {
                break;
            };
            if store.map.remove(&(ok, oa, okey)).is_some() {
                store.elems = store.elems.saturating_sub(oe);
            }
        }
        if store.elems + len > STORE_MAX_ELEMS {
            store.map.clear();
            store.order.clear();
            store.elems = 0;
        }
        store.elems += len;
        store.order.push_back((k.0.clone(), k.1.clone(), k.2.clone(), len));
        store.map.insert(k, (out.clone(), len));
        out
    }
}

/// Split of one attempt, filled only when the caller asks for it.
#[derive(Default)]
pub struct Timings {
    pub signals_ns: u128,
    pub kernel_ns: u128,
    pub metrics_ns: u128,
}

pub struct BacktestResult {
    pub metrics_is: Map<String, Value>,
    pub metrics_oos: Map<String, Value>,
    pub metrics_all: Map<String, Value>,
    pub final_equity: f64,
    pub max_dd_m1: f64,
    pub split_day: i64,
    pub signal_counts: (usize, usize, usize, usize),
    pub trades: Vec<Trade>,
    pub daily_eq: Vec<f64>,
}

fn cat<'a>(catalogue: &'a [Ind], id: &str) -> &'a Ind {
    catalogue
        .iter()
        .find(|i| i.id == id)
        .unwrap_or_else(|| panic!("indicator {id} missing from catalogue"))
}

fn shift_array(raw: &[f64], shift: usize) -> Vec<f64> {
    if shift == 0 {
        return raw.to_vec();
    }
    let mut v = vec![f64::NAN; raw.len()];
    if shift < raw.len() {
        v[shift..].copy_from_slice(&raw[..raw.len() - shift]);
    }
    v
}

/// One block output read at `shift` bars back.
fn ref_values(
    block: &str,
    params: &Map<String, Value>,
    output: &str,
    shift: usize,
    catalogue: &[Ind],
    ctx: &Ctx,
    cache: &mut Cache,
) -> Vec<f64> {
    let ind = cat(catalogue, block);
    let args = args_from_params(ind, params);
    let raw = cache.get(ind, &args, output, ctx);
    shift_array(raw.as_slice(), shift)
}

fn bucket_values(name: &str, ctx: &Ctx) -> Vec<f64> {
    let n = ctx.tf_ts.len();
    if n == 0 {
        return Vec::new();
    }
    let weekly = name.starts_with("weekly");
    let span: i64 = if weekly { 7 * 86_400 } else { 86_400 };
    let off: i64 = if weekly { 3 * 86_400 } else { 0 };
    let high = name.ends_with("high");
    let values: &[f64] = if high { &ctx.tf_high } else { &ctx.tf_low };
    let mut buckets: std::collections::BTreeMap<i64, f64> = std::collections::BTreeMap::new();
    for i in 0..n {
        let key = (ctx.tf_ts[i] + off).div_euclid(span);
        let v = if values[i].is_nan() {
            if high {
                f64::NEG_INFINITY
            } else {
                f64::INFINITY
            }
        } else {
            values[i]
        };
        let e = buckets.entry(key).or_insert(if high {
            f64::NEG_INFINITY
        } else {
            f64::INFINITY
        });
        if high {
            if v > *e {
                *e = v;
            }
        } else if v < *e {
            *e = v;
        }
    }
    let mut keys: Vec<i64> = buckets.keys().copied().collect();
    keys.sort_unstable();
    let mut prior: std::collections::HashMap<i64, f64> =
        std::collections::HashMap::with_capacity(keys.len());
    let mut prev: Option<f64> = None;
    for k in keys {
        let agg = *buckets.get(&k).unwrap_or(&f64::NAN);
        let val = if let Some(p) = prev {
            if p.is_finite() { p } else { f64::NAN }
        } else {
            f64::NAN
        };
        prior.insert(k, val);
        prev = Some(agg);
    }
    (0..n)
        .map(|i| {
            let key = (ctx.tf_ts[i] + off).div_euclid(span);
            *prior.get(&key).unwrap_or(&f64::NAN)
        })
        .collect()
}

fn series_values(name: &str, ctx: &Ctx) -> Vec<f64> {
    match name {
        "daily_high" | "daily_low" | "weekly_high" | "weekly_low" => bucket_values(name, ctx),
        "open" => ctx.tf_open.clone(),
        "high" => ctx.tf_high.clone(),
        "low" => ctx.tf_low.clone(),
        "volume" => ctx.tf_volume.clone(),
        "hl2" => (0..ctx.tf_high.len())
            .map(|i| (ctx.tf_high[i] + ctx.tf_low[i]) / 2.0)
            .collect(),
        _ => ctx.tf_close.clone(),
    }
}

fn compare_arrays(a: &[f64], b: &[f64], op: &str) -> Vec<bool> {
    let n = a.len().min(b.len());
    let mut sig = vec![false; n];
    match op {
        "gt" => {
            for i in 0..n {
                sig[i] = a[i] > b[i];
            }
        }
        "ge" | "gte" => {
            for i in 0..n {
                sig[i] = a[i] >= b[i];
            }
        }
        "lt" => {
            for i in 0..n {
                sig[i] = a[i] < b[i];
            }
        }
        "le" | "lte" => {
            for i in 0..n {
                sig[i] = a[i] <= b[i];
            }
        }
        "cross_above" => {
            for i in 1..n {
                sig[i] = a[i] > b[i] && a[i - 1] <= b[i - 1];
            }
        }
        "cross_below" => {
            for i in 1..n {
                sig[i] = a[i] < b[i] && a[i - 1] >= b[i - 1];
            }
        }
        _ => {}
    }
    for i in 0..n {
        if !a[i].is_finite() || !b[i].is_finite() {
            sig[i] = false;
        }
    }
    sig
}

fn time_mask(name: &str, value: i64, shift: usize, ctx: &Ctx) -> Vec<bool> {
    let n = ctx.tf_ts.len();
    let mut mask: Vec<bool> = (0..n)
        .map(|i| {
            let t = ctx.tf_ts[i];
            let v = match name {
                "BarHourIs" => (t.rem_euclid(86_400)) / 3600,
                "BarDayOfWeekIs" => (t.div_euclid(86_400) + 3).rem_euclid(7),
                "BarMonthIs" => {
                    // Days since epoch -> calendar month.
                    let mut z = t.div_euclid(86_400) + 719_468;
                    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
                    z -= era * 146_097;
                    let doe = z;
                    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146_096) / 365;
                    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
                    let mp = (5 * doy + 2) / 153;
                    if mp < 10 { mp + 3 } else { mp - 9 }
                }
                _ => -1,
            };
            v == value
        })
        .collect();
    if shift > 0 {
        let mut lagged = vec![false; n];
        if shift < n {
            lagged[shift..].copy_from_slice(&mask[..n - shift]);
        }
        mask = lagged;
    }
    mask
}

fn find_spec<'a>(c: &'a Value, key: &str) -> Option<&'a Value> {
    c.get(key).filter(|v| !v.is_null())
}

fn is_time_block(name: &str) -> bool {
    matches!(name, "BarHourIs" | "BarDayOfWeekIs" | "BarMonthIs")
}

fn eval_condition(c: &Value, catalogue: &[Ind], ctx: &Ctx, cache: &mut Cache) -> Vec<bool> {
    let n = ctx.tf_close.len();
    // Time blocks: a bare mask over bar hour / weekday / month.
    if let Some(lhs) = find_spec(c, "lhs") {
        let lb = lhs.get("block").and_then(|v| v.as_str()).unwrap_or("");
        if is_time_block(lb) {
            let value = lhs.get("value").and_then(|v| v.as_i64()).unwrap_or(0);
            let shift = c.get("shift").and_then(|s| s.as_u64()).unwrap_or(0) as usize;
            return time_mask(lb, value, shift, ctx);
        }
    }
    let tb = c.get("time_block").and_then(|v| v.as_str()).unwrap_or("");
    if is_time_block(tb) || c.get("kind").and_then(|v| v.as_str()) == Some("time") {
        let name = if is_time_block(tb) {
            tb
        } else {
            c.get("block").and_then(|v| v.as_str()).unwrap_or("")
        };
        let value = c.get("value").and_then(|v| v.as_i64()).unwrap_or(0);
        let shift = c.get("shift").and_then(|s| s.as_u64()).unwrap_or(0) as usize;
        return time_mask(name, value, shift, ctx);
    }

    // Lua-style refs: schema v2 keeps both sides in `lhs` / `op` / `rhs`, while
    // schema v1 puts the left block and `operand` at the top level.
    let v2 = find_spec(c, "lhs");
    let (lhs, op, rhs) = if let Some(lhs) = v2 {
        let op = c
            .get("op")
            .or_else(|| c.get("operator"))
            .and_then(|v| v.as_str())
            .unwrap_or("");
        let rhs = find_spec(c, "rhs").cloned().unwrap_or_else(|| json!({}));
        (lhs.clone(), op, rhs)
    } else {
        let op = c
            .get("operator")
            .or_else(|| c.get("op"))
            .and_then(|v| v.as_str())
            .unwrap_or("");
        let rhs = find_spec(c, "operand").cloned().unwrap_or_else(|| json!({"kind": "none"}));
        (c.clone(), op, rhs)
    };
    let block = lhs
        .get("block")
        .or_else(|| lhs.get("indicator"))
        .and_then(|v| v.as_str())
        .unwrap_or("");
    let output = lhs.get("output").and_then(|v| v.as_str()).unwrap_or("");
    let params = lhs
        .get("params")
        .and_then(|v| v.as_object())
        .cloned()
        .unwrap_or_default();
    let shift = lhs
        .get("shift")
        .and_then(|s| s.as_u64())
        .unwrap_or(0) as usize;
    let a = ref_values(block, &params, output, shift, catalogue, ctx, cache);
    let len = a.len().min(n);
    let a = &a[..len];

    if op == "is_true" {
        return (0..len).map(|i| !a[i].is_nan() && a[i] > 0.5).collect();
    }
    let kind = rhs.get("kind").and_then(|v| v.as_str()).unwrap_or("none");
    match kind {
        "level" => {
            let level = rhs.get("value").and_then(|v| v.as_f64()).unwrap_or(0.0);
            let b = vec![level; len];
            compare_arrays(a, &b, op)
        }
        "price" | "series" => {
            let name = rhs.get("series").and_then(|v| v.as_str()).unwrap_or("close");
            let b = series_values(name, ctx);
            compare_arrays(a, &b[..len.min(b.len())], op)
        }
        "ref" | "indicator" | "block" => {
            let rb = rhs
                .get("block")
                .or_else(|| rhs.get("indicator"))
                .and_then(|v| v.as_str())
                .unwrap_or("");
            let ro = rhs.get("output").and_then(|v| v.as_str()).unwrap_or("");
            let rp = rhs
                .get("params")
                .and_then(|v| v.as_object())
                .cloned()
                .unwrap_or_default();
            let rs = rhs.get("shift").and_then(|s| s.as_u64()).unwrap_or(0) as usize;
            let b = ref_values(rb, &rp, ro, rs, catalogue, ctx, cache);
            compare_arrays(a, &b[..len.min(b.len())], op)
        }
        _ => vec![false; len],
    }
}

pub fn build_tf_signal(
    conds: &[Value],
    catalogue: &[Ind],
    ctx: &Ctx,
    cache: &mut Cache,
) -> Vec<bool> {
    let n = ctx.tf_close.len();
    if conds.is_empty() {
        return vec![false; n];
    }
    let mut sig = vec![true; n];
    for c in conds {
        let s = eval_condition(c, catalogue, ctx, cache);
        for i in 0..n {
            sig[i] &= s[i];
        }
    }
    sig
}

fn to_m1(tf_sig: &[bool], ctx: &Ctx) -> Vec<u8> {
    let mut out = vec![0u8; ctx.m1_ts.len()];
    for i in 0..ctx.tf_to_m1.len() {
        let idx = ctx.tf_to_m1[i];
        if idx >= 0 && (idx as usize) < out.len() && tf_sig[i] {
            out[idx as usize] = 1;
        }
    }
    out
}

fn num(v: &Value, key: &str) -> f64 {
    v.get(key).and_then(|x| x.as_f64()).unwrap_or(0.0)
}

fn atr_period(p: &Value) -> Option<usize> {
    if p.get("mode").and_then(|m| m.as_str()) == Some("none") {
        return None;
    }
    if p.get("type").and_then(|t| t.as_str()) == Some("fixed") {
        return None;
    }
    Some(num(p, "atr_period") as usize)
}

/// ATR as % of close per timeframe bar, ready to be gathered through
/// `m1_prev_tf` inside the kernel.
fn atr_tf(period: usize, catalogue: &[Ind], ctx: &Ctx, cache: &mut Cache) -> Vec<f64> {
    // The catalogue carries the SQX ids (`SqATR`), and its ATR output is
    // already in price units, so no percent round trip is needed.
    if let Some(ind) = catalogue.iter().find(|i| i.id == "SqATR") {
        return cache.get(ind, &[period as f64], "atr", ctx).to_vec();
    }
    let ind = cat(catalogue, "atr");
    let pct = cache.get(ind, &[period as f64], "atr_pct", ctx);
    (0..ctx.tf_close.len())
        .map(|t| pct[t] / 100.0 * ctx.tf_close[t])
        .collect()
}

fn make_dist<'a>(p: &Value, atr: &'a HashMap<usize, Vec<f64>>, ctx: &'a Ctx) -> Dist<'a> {
    if p.get("mode").and_then(|m| m.as_str()) == Some("none") {
        return Dist::Zero;
    }
    if p.get("type").and_then(|t| t.as_str()) == Some("fixed") {
        return Dist::Fixed(num(p, "pips") * ctx.pip);
    }
    let period = num(p, "atr_period") as usize;
    let mult = num(p, "atr_mult");
    match atr.get(&period) {
        Some(v) => Dist::Mapped {
            tf: v.as_slice(),
            prev: &ctx.m1_prev_tf,
            mult,
        },
        None => Dist::Zero,
    }
}

fn make_order_dist<'a>(
    order: &Value,
    atr: &'a HashMap<usize, Vec<f64>>,
    ctx: &'a Ctx,
) -> OrderDist<'a> {
    let typ = order.get("type").and_then(|t| t.as_str()).unwrap_or("market");
    if typ == "market" {
        return OrderDist::Const(0.0);
    }
    let dist_type = order
        .get("distance_type")
        .and_then(|t| t.as_str())
        .unwrap_or("fixed");
    if dist_type == "fixed" {
        return OrderDist::Const(num(order, "pips") * ctx.pip);
    }
    let period = num(order, "atr_period") as usize;
    let mult = num(order, "atr_mult");
    match atr.get(&period) {
        Some(v) => OrderDist::Mapped {
            tf: v.as_slice(),
            prev: &ctx.m1_prev_tf,
            mult,
        },
        None => OrderDist::Const(0.0),
    }
}

pub fn run_backtest(
    spec: &Value,
    ctx: &Ctx,
    catalogue: &[Ind],
    cache: &mut Cache,
    mut timings: Option<&mut Timings>,
    fast: bool,
    is_only: bool,
) -> BacktestResult {
    let ex = &spec["exit"];
    let risk = &spec["risk"];
    let t0 = Instant::now();
    let empty: Vec<Value> = Vec::new();
    let long_sig = to_m1(
        &build_tf_signal(
            spec["entry"]["long"].as_array().unwrap_or(&empty),
            catalogue,
            ctx,
            cache,
        ),
        ctx,
    );
    let short_sig = to_m1(
        &build_tf_signal(
            spec["entry"]["short"].as_array().unwrap_or(&empty),
            catalogue,
            ctx,
            cache,
        ),
        ctx,
    );
    // Per-side exits, with ``conditions`` as the shared fallback: the key being
    // present (even when empty) is what makes a side use its own list.
    let shared_exits: &Vec<Value> = ex
        .get("conditions")
        .and_then(|c| c.as_array())
        .unwrap_or(&empty);
    let long_exits = ex
        .get("conditions_long")
        .and_then(|c| c.as_array())
        .unwrap_or(shared_exits);
    let short_exits = ex
        .get("conditions_short")
        .and_then(|c| c.as_array())
        .unwrap_or(shared_exits);
    let exit_long = to_m1(&build_tf_signal(long_exits, catalogue, ctx, cache), ctx);
    let exit_short = to_m1(&build_tf_signal(short_exits, catalogue, ctx, cache), ctx);

    let mut raw_orders = spec
        .get("execution")
        .and_then(|e| e.get("orders"))
        .and_then(|o| o.as_array())
        .cloned()
        .unwrap_or_default();
    if raw_orders.is_empty() {
        raw_orders = vec![json!({"type": "market"})];
    }

    // Every distinct ATR period the spec needs, computed once.
    let mut periods: Vec<usize> = Vec::new();
    for key in ["stop_loss", "take_profit", "trailing"] {
        if let Some(p) = atr_period(&ex[key]) {
            if !periods.contains(&p) {
                periods.push(p);
            }
        }
    }
    for order in &raw_orders {
        let typ = order.get("type").and_then(|t| t.as_str()).unwrap_or("market");
        if typ != "market"
            && order.get("distance_type").and_then(|t| t.as_str()) == Some("atr")
        {
            let p = num(order, "atr_period") as usize;
            if !periods.contains(&p) {
                periods.push(p);
            }
        }
    }
    let mut atr_map: HashMap<usize, Vec<f64>> = HashMap::with_capacity(periods.len());
    for p in periods {
        let series = atr_tf(p, catalogue, ctx, cache);
        atr_map.insert(p, series);
    }

    let sl = make_dist(&ex["stop_loss"], &atr_map, ctx);
    let tp = make_dist(&ex["take_profit"], &atr_map, ctx);
    let tr = &ex["trailing"];
    let trail = if tr.get("mode").and_then(|m| m.as_str()) == Some("none") {
        Dist::Zero
    } else {
        make_dist(tr, &atr_map, ctx)
    };

    let mut order_types: Vec<i64> = Vec::with_capacity(raw_orders.len());
    let mut order_dists: Vec<OrderDist> = Vec::with_capacity(raw_orders.len());
    for order in &raw_orders {
        let typ = order.get("type").and_then(|t| t.as_str()).unwrap_or("market");
        order_types.push(if typ == "market" {
            0
        } else if typ == "limit" {
            1
        } else {
            2
        });
        order_dists.push(make_order_dist(order, &atr_map, ctx));
    }
    let order_expiry = spec
        .get("execution")
        .and_then(|e| e.get("expiry_bars"))
        .and_then(|v| v.as_i64())
        .unwrap_or(0);

    let t1 = Instant::now();
    let n_m1 = ctx.m1_ts.len();
    // Bars on which an entry can fire: a signal that the session mask allows.
    // Everything else is unreachable while the strategy is flat and no pending
    // order is live, so the kernel jumps over those stretches.
    let events: Vec<u32> = if fast {
        (0..n_m1)
            .filter(|&i| (long_sig[i] != 0 || short_sig[i] != 0) && ctx.entry_ok[i] != 0)
            .map(|i| i as u32)
            .collect()
    } else {
        Vec::new()
    };
    let no_mask: Vec<u8> = Vec::new();
    let sizing = risk
        .get("sizing")
        .and_then(|s| s.as_str())
        .unwrap_or("fixed_lot");
    let opposite = ex
        .get("opposite_signal")
        .and_then(|s| s.as_str())
        .unwrap_or("ignore");

    // The in-sample pre-gate only needs the IS segment: stopping the forward
    // pass at the split saves the whole OOS half of a rejected candidate.
    let stop_at = if is_only { ctx.split_idx as usize } else { 0 };
    let n_days = if is_only {
        (ctx.split_day as usize).min(ctx.day_ts.len())
    } else {
        ctx.day_ts.len()
    };

    let sizing_mode = match sizing {
        "risk_percent" => 1,
        "lot_per_10k" => 2,
        "fixed_risk" => 3,
        _ => 0,
    };
    let sizing_value = match sizing_mode {
        1 => num(risk, "risk_percent"),
        2 => num(risk, "lot_per_10k"),
        3 => num(risk, "fixed_risk_money"),
        _ => 0.0,
    };
    let spread_vec: Vec<f64> = if ctx.m1_spread.len() == n_m1 {
        ctx.m1_spread.clone()
    } else {
        vec![num(risk, "spread_pips") * ctx.pip; n_m1]
    };
    let trade_ok_ones: Vec<u8>;
    let trade_ok: &[u8] = if ctx.trade_ok.len() == n_m1 {
        &ctx.trade_ok
    } else {
        trade_ok_ones = vec![1u8; n_m1];
        &trade_ok_ones
    };
    let swap_factor_zeros: Vec<u8>;
    let swap_factor: &[u8] = if ctx.swap_factor.len() == n_m1 {
        &ctx.swap_factor
    } else {
        swap_factor_zeros = vec![0u8; n_m1];
        &swap_factor_zeros
    };

    let sim = Sim {
        op: &ctx.m1_open,
        hi: &ctx.m1_high,
        lo: &ctx.m1_low,
        cl: &ctx.m1_close,
        day_id: &ctx.m1_day_id,
        n_days,
        entry_long: &long_sig,
        entry_short: &short_sig,
        exit_long: &exit_long,
        exit_short: &exit_short,
        entry_ok: &ctx.entry_ok,
        trade_ok,
        force_close: &ctx.force_close,
        split_idx: ctx.split_idx as usize,
        sl,
        tp,
        trail,
        lots: num(risk, "fixed_lot"),
        sizing_mode,
        sizing_value,
        leverage: num(risk, "leverage"),
        contract: ctx.contract,
        pip: ctx.pip,
        spread: &spread_vec,
        slippage: num(risk, "slippage_pips") * ctx.pip / 2.0,
        commission: num(risk, "commission_per_lot"),
        swap_long: 0.0,
        swap_short: 0.0,
        swap_factor,
        opposite_reverse: if opposite == "reverse" { 1 } else { 0 },
        max_bars: num(ex, "max_bars_in_trade") as i64,
        cooldown_bars: num(ex, "cooldown_bars") as i64,
        balance: num(risk, "balance"),
        skip_entry: &no_mask,
        skip_exit: &no_mask,
        random_close: &no_mask,
        order_types: &order_types,
        order_dists: &order_dists,
        order_expiry,
        inverse: ctx.inverse,
        stop_at,
        events: &events,
    };
    let _ = n_m1;
    let out = simulate(&sim);
    let t2 = Instant::now();

    let base = num(risk, "balance");
    let split_day = (ctx.split_day as usize).min(ctx.day_ts.len());
    let day_ts = &ctx.day_ts;

    let mut is_pnls: Vec<f64> = Vec::new();
    let mut oos_pnls: Vec<f64> = Vec::new();
    let mut all_pnls: Vec<f64> = Vec::with_capacity(out.trades.len());
    for t in &out.trades {
        let day = ctx.m1_day_id[t.entry_i as usize];
        all_pnls.push(t.pnl);
        if day < ctx.split_day {
            is_pnls.push(t.pnl);
        } else {
            oos_pnls.push(t.pnl);
        }
    }

    let is_metrics = segment_metrics(
        &out.daily_eq[..split_day.min(out.daily_eq.len())],
        base,
        &day_ts[..split_day],
        &is_pnls,
        is_pnls.len(),
    );
    let oos_base = if split_day > 0 {
        out.daily_eq[split_day - 1]
    } else {
        base
    };
    let oos_metrics = if is_only {
        Map::new()
    } else {
        segment_metrics(
            &out.daily_eq[split_day..],
            oos_base,
            &day_ts[split_day..],
            &oos_pnls,
            oos_pnls.len(),
        )
    };
    let all_metrics = if is_only {
        Map::new()
    } else {
        segment_metrics(&out.daily_eq, base, day_ts, &all_pnls, out.trades.len())
    };

    let t3 = Instant::now();
    if let Some(tm) = timings.as_mut() {
        tm.signals_ns += (t1 - t0).as_nanos();
        tm.kernel_ns += (t2 - t1).as_nanos();
        tm.metrics_ns += (t3 - t2).as_nanos();
    }

    BacktestResult {
        metrics_is: is_metrics,
        metrics_oos: oos_metrics,
        metrics_all: all_metrics,
        final_equity: out.final_eq,
        max_dd_m1: out.maxdd * 100.0,
        split_day: ctx.split_day,
        signal_counts: (
            long_sig.iter().filter(|v| **v != 0).count(),
            short_sig.iter().filter(|v| **v != 0).count(),
            exit_long.iter().filter(|v| **v != 0).count(),
            exit_short.iter().filter(|v| **v != 0).count(),
        ),
        trades: out.trades,
        daily_eq: out.daily_eq,
    }
}
