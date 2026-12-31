//! Ports of the `Sq*` indicators from `sqx.mt5_indicators` (Python).
//!
//! The app generates on these ports, not on the classic TA set the rest of
//! `indicators.rs` implements, so this module is what makes a generated spec
//! evaluable by the Rust engine.  Each function mirrors the numba kernel in
//! `src/sqx/sq_kernels.py` (or the numpy body in `mt5_indicators.py`) line for
//! line: same warm-up NaNs, same guards, same order of operations where it
//! matters.  `bench/rust/indicator_parity.py` diffs every one of them against
//! Python on real bars.

use crate::indicators::{ewm_alpha_n, ewm_span, roll_max, roll_mean, roll_min, roll_std0,
                        roll_sum_exact, Series};

const F: f64 = f64::NAN;

// ------------------------------------------------------------------- helpers
/// ENUM_APPLIED_PRICE: 1 close, 2 open, 3 high, 4 low, 5 median, 6 typical,
/// 7 weighted -- anything else is the close.
fn price(s: &Series, mode: f64) -> Vec<f64> {
    let m = mode.round() as i64;
    let n = s.close.len();
    let mut out = vec![0.0; n];
    for i in 0..n {
        out[i] = match m {
            2 => s.open[i],
            3 => s.high[i],
            4 => s.low[i],
            5 => (s.high[i] + s.low[i]) / 2.0,
            6 => (s.high[i] + s.low[i] + s.close[i]) / 3.0,
            7 => (s.high[i] + s.low[i] + 2.0 * s.close[i]) / 4.0,
            _ => s.close[i],
        };
    }
    out
}

/// MQL5 ExponentialMA seeded with the first value (no warm-up window).
fn ema_seed(values: &[f64], period: usize) -> Vec<f64> {
    let n = values.len();
    let mut out = vec![F; n];
    if n == 0 {
        return out;
    }
    let alpha = 2.0 / (period as f64 + 1.0);
    out[0] = values[0];
    for i in 1..n {
        out[i] = out[i - 1] + alpha * (values[i] - out[i - 1]);
    }
    out
}

/// Simple MA over a full window; NaN until `period` values exist.
fn sma_full(values: &[f64], period: usize) -> Vec<f64> {
    let n = values.len();
    let mut out = vec![F; n];
    if period == 0 || n < period {
        return out;
    }
    let mut acc = 0.0;
    let mut bad = 0usize;
    for i in 0..n {
        let v = values[i];
        acc += v;
        if !v.is_finite() {
            bad += 1;
        }
        if i >= period {
            let old = values[i - period];
            acc -= old;
            if !old.is_finite() {
                bad -= 1;
            }
        }
        if i + 1 >= period && bad == 0 {
            out[i] = acc / period as f64;
        }
    }
    out
}

/// Moves values to later bars, NaN in the first `k` slots.
fn shift_causal(values: &[f64], k: usize) -> Vec<f64> {
    if k == 0 {
        return values.to_vec();
    }
    let n = values.len();
    let mut out = vec![F; n];
    if k < n {
        out[k..].copy_from_slice(&values[..n - k]);
    }
    out
}

/// MetaTrader's true range.
fn true_range(h: &[f64], l: &[f64], c: &[f64]) -> Vec<f64> {
    let n = c.len();
    let mut tr = vec![0.0; n];
    if n == 0 {
        return tr;
    }
    tr[0] = h[0] - l[0];
    for i in 1..n {
        let th = if c[i - 1] > h[i] { c[i - 1] } else { h[i] };
        let tl = if c[i - 1] < l[i] { c[i - 1] } else { l[i] };
        tr[i] = th - tl;
    }
    tr
}

/// SqATR: progressive mean while `i < period`, then Wilder smoothing.
fn atr_sqx(h: &[f64], l: &[f64], c: &[f64], period: usize) -> Vec<f64> {
    let n = c.len();
    let mut out = vec![F; n];
    if n == 0 {
        return out;
    }
    out[0] = h[0] - l[0];
    for i in 1..n {
        let d1 = (l[i] - c[i - 1]).abs();
        let d2 = h[i] - l[i];
        let d3 = (h[i] - c[i - 1]).abs();
        let mut tr = if d1 > d2 { d1 } else { d2 };
        if d3 > tr {
            tr = d3;
        }
        let prev = if out[i - 1].is_finite() { out[i - 1] } else { 0.0 };
        let denom = if i + 1 < period { i + 1 } else { period } as f64;
        out[i] = (((denom - 1.0) * prev) + tr) / denom;
    }
    out
}

/// `_extremum`: 0 before the window fills, then min/max of the window.
fn extremum(values: &[f64], period: usize, want_max: bool) -> Vec<f64> {
    let n = values.len();
    let mut out = vec![0.0; n];
    if period == 0 {
        return out;
    }
    for i in (period - 1)..n {
        let mut best = values[i];
        for a in (i - period + 1)..i {
            let v = values[a];
            if (want_max && v > best) || (!want_max && v < best) {
                best = v;
            }
        }
        out[i] = best;
    }
    out
}

/// `_extremum_index`: bars since the extreme, 1e-8 tolerance kept.
fn extremum_index(values: &[f64], period: usize, want_max: bool) -> Vec<f64> {
    let n = values.len();
    let mut out = vec![0.0; n];
    if period == 0 {
        return out;
    }
    for i in (period - 1)..n {
        let mut best_idx = 0usize;
        let mut best = if want_max { -1.0 } else { 1e7 };
        for a in (i - period + 1)..(i + 1) {
            let v = values[a];
            let better = if want_max { v - best > 1e-8 } else { best - v > 1e-8 };
            if better {
                best_idx = i - a;
                best = v;
            }
        }
        out[i] = best_idx as f64;
    }
    out
}

/// SqAroon: SQX counts back from the current bar with strict `>`.
fn aroon(h: &[f64], l: &[f64], period: usize) -> (Vec<f64>, Vec<f64>) {
    let n = h.len();
    let mut bulls = vec![F; n];
    let mut bears = vec![F; n];
    if period == 0 {
        return (bulls, bears);
    }
    for i in (period - 1)..n {
        let mut hi_idx = 0usize;
        let mut hi_val = -1.0f64;
        for a in (i - period + 1)..(i + 1) {
            if h[a] > hi_val {
                hi_idx = i - a;
                hi_val = h[a];
            }
        }
        let mut lo_idx = 0usize;
        let mut lo_val = 1e7f64;
        for a in (i - period + 1)..(i + 1) {
            if l[a] < lo_val {
                lo_idx = i - a;
                lo_val = l[a];
            }
        }
        bulls[i] = 100.0 - hi_idx as f64 * 100.0 / period as f64;
        bears[i] = 100.0 - lo_idx as f64 * 100.0 / period as f64;
    }
    (bulls, bears)
}

/// SqLinReg: least-squares value at the current bar (x = 0 newest).
fn linreg(value: &[f64], period: usize) -> Vec<f64> {
    let n = value.len();
    let mut out = vec![F; n];
    if period == 0 {
        return out;
    }
    let p = period as f64;
    let sum_bars = p * (p - 1.0) * 0.5;
    let sum_sqr = (p - 1.0) * p * (2.0 * p - 1.0) / 6.0;
    for i in (period - 1)..n {
        let mut ok = true;
        for a in (i - period + 1)..(i + 1) {
            if !value[a].is_finite() {
                ok = false;
                break;
            }
        }
        if !ok {
            continue;
        }
        let mut sum_y = 0.0;
        let mut sum_1 = 0.0;
        for k in 0..period {
            sum_y += value[i - period + 1 + k];
            sum_1 += k as f64 * value[i - k];
        }
        let num1 = p * sum_1 - sum_bars * sum_y;
        let num2 = sum_bars * sum_bars - p * sum_sqr;
        let slope = if num2 != 0.0 { num1 / num2 } else { 0.0 };
        let intercept = (sum_y - slope * sum_bars) / p;
        out[i] = intercept + slope * (p - 1.0);
    }
    out
}

fn cci(value: &[f64], period: usize) -> Vec<f64> {
    let n = value.len();
    let mut out = vec![F; n];
    if period == 0 {
        return out;
    }
    let mul = 0.015 / period as f64;
    for i in (period - 1)..n {
        let mut total = 0.0;
        for a in (i - period + 1)..(i + 1) {
            total += value[a];
        }
        let sma = total / period as f64;
        let mut dev = 0.0;
        for a in (i - period + 1)..(i + 1) {
            dev += (value[a] - sma).abs();
        }
        dev *= mul;
        out[i] = if dev < 1e-10 { 0.0 } else { (value[i] - sma) / dev };
    }
    out
}

fn bbwidth(value: &[f64], period: usize, deviations: f64) -> Vec<f64> {
    let n = value.len();
    let mut out = vec![F; n];
    if period == 0 {
        return out;
    }
    for i in (period - 1)..n {
        let mut ok = true;
        let mut total = 0.0;
        for a in (i - period + 1)..(i + 1) {
            let v = value[a];
            if !v.is_finite() {
                ok = false;
                break;
            }
            total += v;
        }
        if !ok {
            continue;
        }
        let mean = total / period as f64;
        let mut var = 0.0;
        for a in (i - period + 1)..(i + 1) {
            let d = value[a] - mean;
            var += d * d;
        }
        let std = (var / period as f64).sqrt();
        out[i] = if mean == 0.0 { 0.0 } else { 2.0 * deviations * std / mean };
    }
    out
}

fn roc(close: &[f64], period: usize) -> Vec<f64> {
    let n = close.len();
    let mut out = vec![0.0; n];
    if period == 0 {
        return out;
    }
    for i in 1..n {
        let prev = if i >= period { close[i - period] } else { 0.0 };
        out[i] = if prev == 0.0 { 0.0 } else { (close[i] - prev) / prev * 100.0 };
    }
    out
}

fn efficiency(close: &[f64], period: usize) -> Vec<f64> {
    let n = close.len();
    let mut out = vec![F; n];
    if period == 0 {
        return out;
    }
    for i in period..n {
        let direction = (close[i] - close[i - period]).abs();
        let mut noise = 0.0;
        for a in (i - period + 1)..(i + 1) {
            noise += (close[a] - close[a - 1]).abs();
        }
        out[i] = direction / if noise != 0.0 { noise } else { 1e-9 };
    }
    out
}

fn wpr(h: &[f64], l: &[f64], c: &[f64], period: usize) -> Vec<f64> {
    let n = c.len();
    let mut out = vec![0.0; n];
    if period == 0 {
        return out;
    }
    for i in 0..n {
        let mut hi = h[i];
        let mut lo = l[i];
        let mut a = i as i64 - 1;
        while a > i as i64 - period as i64 && a >= 0 {
            let ai = a as usize;
            if h[ai] > hi {
                hi = h[ai];
            }
            if l[ai] < lo {
                lo = l[ai];
            }
            a -= 1;
        }
        if hi != lo {
            out[i] = -(hi - c[i]) * 100.0 / (hi - lo);
        } else if i > 0 {
            out[i] = out[i - 1];
        }
    }
    out
}


/// numpy's `np.round(x, 8)`: ties go to even, like `format!("{:.8}")`'s bank
/// rounding.  `f64::round` would round ties away from zero and drift.
fn round8(x: f64) -> f64 {
    (x * 1e8).round_ties_even() / 1e8
}

/// `_ma_at` from SqStochastic: 0 EMA, 1 SMA, 2 SMMA, 3 LWMA.
fn ma_at(values: &[f64], i: usize, period: usize, method: i64, prev: f64) -> f64 {
    if method == 1 {
        return prev + 2.0 / (period as f64 + 1.0) * (values[i] - prev);
    }
    if method == 2 {
        return (prev * (period as f64 - 1.0) + values[i]) / period as f64;
    }
    if period == 0 || i + 1 < period {
        return 0.0;
    }
    if method == 3 {
        let mut total = 0.0;
        let mut wsum = 0.0;
        for k in 0..period {
            let w = k as f64 + 1.0;
            total += values[i - period + 1 + k] * w;
            wsum += w;
        }
        return total / wsum;
    }
    let mut total = 0.0;
    for k in 0..period {
        total += values[i - period + 1 + k];
    }
    total / period as f64
}

/// SqADX, including its `np.round(..., 8)` accumulators.
fn adx(h: &[f64], l: &[f64], c: &[f64], period: usize) -> (Vec<f64>, Vec<f64>, Vec<f64>) {
    let n = c.len();
    let mut adx_out = vec![0.0; n];
    let mut pdi = vec![0.0; n];
    let mut ndi = vec![0.0; n];
    let mut sum_tr = vec![0.0; n];
    let mut sum_p = vec![0.0; n];
    let mut sum_m = vec![0.0; n];
    if n == 0 {
        return (adx_out, pdi, ndi);
    }
    let period = period.max(1);
    let p = period as f64;
    sum_tr[0] = h[0] - l[0];
    for i in 1..n {
        let d_hh = round8(h[i] - h[i - 1]);
        let d_ll = round8(l[i - 1] - l[i]);
        let d_hc = round8(h[i] - c[i - 1]);
        let d_lc = round8(l[i] - c[i - 1]);
        let mut tr = d_lc.abs();
        let m = h[i] - l[i];
        if m > tr {
            tr = m;
        }
        if d_hc.abs() > tr {
            tr = d_hc.abs();
        }
        let dm_p = if d_hh > d_ll && d_hh > 0.0 { d_hh } else { 0.0 };
        let dm_m = if d_ll > d_hh && d_ll > 0.0 { d_ll } else { 0.0 };
        if i < period {
            sum_tr[i] = round8(sum_tr[i - 1] + tr);
            sum_p[i] = sum_p[i - 1] + dm_p;
            sum_m[i] = sum_m[i - 1] + dm_m;
        } else {
            sum_tr[i] = round8(sum_tr[i - 1] - sum_tr[i - 1] / p + tr);
            sum_p[i] = sum_p[i - 1] - sum_p[i - 1] / p + dm_p;
            sum_m[i] = sum_m[i - 1] - sum_m[i - 1] / p + dm_m;
        }
        pdi[i] = 100.0 * (if sum_tr[i] == 0.0 { 0.0 } else { sum_p[i] / sum_tr[i] });
        ndi[i] = 100.0 * (if sum_tr[i] == 0.0 { 0.0 } else { sum_m[i] / sum_tr[i] });
        let diff = (pdi[i] - ndi[i]).abs();
        let denom = round8(pdi[i] + ndi[i]);
        adx_out[i] = if denom == 0.0 {
            50.0
        } else {
            ((p - 1.0) * adx_out[i - 1] + 100.0 * diff / denom) / p
        };
    }
    (adx_out, pdi, ndi)
}

/// SqStochastic: %K from the raw loop, then the chosen MA method twice.
fn stochastic(
    h: &[f64],
    l: &[f64],
    c: &[f64],
    k: usize,
    d: usize,
    slowing: usize,
    ma_method: i64,
    use_close: bool,
) -> (Vec<f64>, Vec<f64>) {
    let n = c.len();
    let mut raw = vec![0.0; n];
    let high_src: &[f64] = if use_close { c } else { h };
    let low_src: &[f64] = if use_close { c } else { l };
    for i in 0..n {
        let (mut hi, mut lo) = (50.0, 50.0);
        if i >= k + 1 {
            hi = high_src[i - k + 1];
            lo = low_src[i - k + 1];
            for a in (i - k + 2)..(i + 1) {
                if high_src[a] > hi {
                    hi = high_src[a];
                }
                if low_src[a] < lo {
                    lo = low_src[a];
                }
            }
        }
        let nom = c[i] - lo;
        let den = hi - lo;
        if den.abs() < 1e-8 {
            raw[i] = if i == 0 { 50.0 } else { raw[i - 1] };
        } else {
            let val = 100.0 * nom / den;
            raw[i] = if val > 100.0 {
                100.0
            } else if val < 0.0 {
                0.0
            } else {
                val
            };
        }
    }
    let mut main = vec![0.0; n];
    let mut signal = vec![0.0; n];
    for i in 0..n {
        main[i] = ma_at(&raw, i, slowing, ma_method, if i == 0 { 50.0 } else { main[i - 1] });
        signal[i] = ma_at(&main, i, d, ma_method, if i == 0 { 50.0 } else { signal[i - 1] });
    }
    (main, signal)
}

/// SqVortex.
fn vortex(h: &[f64], l: &[f64], c: &[f64], period: usize) -> (Vec<f64>, Vec<f64>) {
    let n = c.len();
    let mut rng = vec![0.0; n];
    let mut vmp = vec![0.0; n];
    let mut vmm = vec![0.0; n];
    for i in 0..n {
        if i == 0 {
            rng[i] = h[i] - l[i];
            vmp[i] = (h[i] - l[i]).abs();
            vmm[i] = (l[i] - h[i]).abs();
        } else {
            let hi = if h[i] > c[i - 1] { h[i] } else { c[i - 1] };
            let lo = if l[i] < c[i - 1] { l[i] } else { c[i - 1] };
            rng[i] = hi - lo;
            vmp[i] = (h[i] - l[i - 1]).abs();
            vmm[i] = (l[i] - h[i - 1]).abs();
        }
    }
    let mut plus = vec![F; n];
    let mut minus = vec![F; n];
    if period == 0 {
        return (plus, minus);
    }
    for i in 0..n {
        let lo = if i + 1 > period { i + 1 - period } else { 0 };
        let mut r_sum = 0.0;
        let mut p_sum = 0.0;
        let mut m_sum = 0.0;
        for a in lo..(i + 1) {
            r_sum += rng[a];
            p_sum += vmp[a];
            m_sum += vmm[a];
        }
        if r_sum == 0.0 {
            continue;
        }
        plus[i] = p_sum / r_sum;
        minus[i] = m_sum / r_sum;
    }
    (plus, minus)
}

/// SqUlcerIndex: percent drawdown vs rolling max/min of close, RMS over window.
fn ulcer(close: &[f64], period: usize, ui_mode: i64) -> Vec<f64> {
    let n = close.len();
    let mut out = vec![F; n];
    if period == 0 || n == 0 {
        return out;
    }
    let tiny = f64::MIN_POSITIVE;
    let mut pct = vec![0.0; n];
    for i in period..n {
        let mut best_max = close[i - period + 1];
        let mut best_min = close[i - period + 1];
        for a in (i - period + 2)..(i + 1) {
            if close[a] > best_max {
                best_max = close[a];
            }
            if close[a] < best_min {
                best_min = close[a];
            }
        }
        let (mx, pr) = if ui_mode == 2 {
            let mut m = best_min;
            if m != 0.0 {
                m = 1.0 / m;
            }
            let mut p = close[i];
            if p != 0.0 {
                p = 1.0 / p;
            }
            (m, p)
        } else {
            (best_max, close[i])
        };
        let denom = if mx != 0.0 { mx } else { tiny };
        let diff = (pr - mx) / denom;
        pct[i] = diff * diff;
    }
    for i in period..n {
        let mut total = 0.0;
        for a in (i - period + 1)..(i + 1) {
            total += pct[a];
        }
        let val = (total / period as f64).sqrt() * 100.0;
        out[i] = (val * 10000.0).round_ties_even() / 10000.0;
    }
    out
}

/// SqVWAP over a rolling window of the typical price.
fn sq_vwap(typical: &[f64], vol: &[f64], period: usize) -> Vec<f64> {
    let n = typical.len();
    let mut out = vec![F; n];
    if period == 0 {
        return out;
    }
    for i in (period - 1)..n {
        let mut total = 0.0;
        let mut pv = 0.0;
        for a in (i - period + 1)..(i + 1) {
            total += vol[a];
            pv += typical[a] * vol[a];
        }
        out[i] = if total == 0.0 { 0.0 } else { pv / total };
    }
    out
}

/// SqHeikenAshi.
fn heiken_ashi(o: &[f64], h: &[f64], l: &[f64], c: &[f64]) -> (Vec<f64>, Vec<f64>, Vec<f64>, Vec<f64>) {
    let n = c.len();
    let (mut ha_o, mut ha_h, mut ha_l, mut ha_c) =
        (vec![F; n], vec![F; n], vec![F; n], vec![F; n]);
    if n == 0 {
        return (ha_o, ha_h, ha_l, ha_c);
    }
    ha_o[0] = o[0];
    ha_h[0] = h[0];
    ha_l[0] = l[0];
    ha_c[0] = c[0];
    for i in 1..n {
        ha_o[i] = (ha_o[i - 1] + ha_c[i - 1]) / 2.0;
        ha_c[i] = (o[i] + h[i] + l[i] + c[i]) / 4.0;
        let top = if ha_o[i] > ha_c[i] { ha_o[i] } else { ha_c[i] };
        let bot = if ha_o[i] < ha_c[i] { ha_o[i] } else { ha_c[i] };
        ha_h[i] = if h[i] > top { h[i] } else { top };
        ha_l[i] = if l[i] < bot { l[i] } else { bot };
    }
    (ha_o, ha_h, ha_l, ha_c)
}

/// SqFractal.
fn fractal(h: &[f64], l: &[f64], bars: usize) -> (Vec<f64>, Vec<f64>) {
    let n = h.len();
    let mut up = vec![0.0; n];
    let mut down = vec![0.0; n];
    let used = bars.max(3);
    if used >= n {
        return (up, down);
    }
    let side = (used - 1) / 2;
    for i in used..n {
        let middle = i - side - 1;
        let cur_h = h[middle];
        let cur_l = l[middle];
        let (mut found_h, mut found_l) = (true, true);
        for a in (i - used)..i {
            if a == middle {
                continue;
            }
            if h[a] >= cur_h {
                found_h = false;
            }
            if l[a] <= cur_l {
                found_l = false;
            }
        }
        up[i] = if found_h { cur_h } else { 0.0 };
        down[i] = if found_l { cur_l } else { 0.0 };
    }
    (up, down)
}

/// Built-in iMA (SimpleMAOnBuffer): recursive rolling average, NaN before period.
fn sma_mt5(values: &[f64], period: usize) -> Vec<f64> {
    let n = values.len();
    let mut out = vec![F; n];
    if period == 0 || n < period {
        return out;
    }
    let mut s = 0.0;
    for i in 0..period {
        s += values[i];
    }
    out[period - 1] = s / period as f64;
    for i in period..n {
        out[i] = out[i - 1] + (values[i] - values[i - period]) / period as f64;
    }
    out
}

/// SqGannHiLo: trend flips on a close beyond the opposite shifted MA.
fn gann_hilo(h: &[f64], l: &[f64], c: &[f64], period: usize) -> Vec<f64> {
    let n = c.len();
    let mut line = vec![F; n];
    if period < 2 {
        return line;
    }
    let ma_high = sma_mt5(h, period);
    let ma_low = sma_mt5(l, period);
    let mut trend = vec![0.0; n];
    for i in period..n {
        trend[i] = trend[i - 1];
        if c[i] > ma_high[i - 1] {
            trend[i] = 1.0;
        }
        if c[i] < ma_low[i - 1] {
            trend[i] = -1.0;
        }
        if trend[i] > 0.0 {
            line[i] = ma_low[i];
        } else if trend[i] < 0.0 {
            line[i] = ma_high[i];
        }
    }
    line
}

/// SqKeltnerChannel (typical-price mid) / SqMTKeltnerChannel (close mid).
fn keltner(s: &Series, period: usize, mult: f64, typical_mid: bool) -> (Vec<f64>, Vec<f64>, Vec<f64>) {
    let n = s.close.len();
    let mut t = vec![0.0; n];
    let mut rng = vec![0.0; n];
    for i in 0..n {
        t[i] = (s.high[i] + s.low[i] + s.close[i]) / 3.0;
        rng[i] = s.high[i] - s.low[i];
    }
    let mid_src: &[f64] = if typical_mid { &t } else { s.close };
    let mid = sma_full(mid_src, period);
    let offset: Vec<f64> = sma_full(&rng, period).iter().map(|v| v * mult).collect();
    let upper: Vec<f64> = mid.iter().zip(&offset).map(|(m, o)| m + o).collect();
    let lower: Vec<f64> = mid.iter().zip(&offset).map(|(m, o)| m - o).collect();
    (upper, lower, mid)
}


/// numpy's `np.round(x, 6)`.
fn round6(x: f64) -> f64 {
    (x * 1e6).round_ties_even() / 1e6
}

/// MetaTrader's built-in ATR (iATR): simple moving average of the last
/// `period` true ranges. Bars before `period` are NaN.
fn atr_mt5(h: &[f64], l: &[f64], c: &[f64], period: usize) -> Vec<f64> {
    let n = c.len();
    let mut out = vec![F; n];
    if n == 0 {
        return out;
    }
    let p = period.max(1);
    let mut tr = vec![0.0; n];
    tr[0] = h[0] - l[0];
    for i in 1..n {
        let d1 = (l[i] - c[i - 1]).abs();
        let d2 = h[i] - l[i];
        let d3 = (h[i] - c[i - 1]).abs();
        let mut t = if d1 > d2 { d1 } else { d2 };
        if d3 > t {
            t = d3;
        }
        tr[i] = t;
    }
    for i in (p - 1)..n {
        let mut total = 0.0;
        for a in (i + 1 - p)..(i + 1) {
            total += tr[a];
        }
        out[i] = total / p as f64;
    }
    out
}

/// SqReflex (Ehlers).
fn reflex(close: &[f64], period: usize) -> Vec<f64> {
    let n = close.len();
    let mut out = vec![0.0; n];
    let period = period.max(2);
    let p = period as f64;
    let a1 = (-1.414 * std::f64::consts::PI / (p * 0.5)).exp();
    let b1 = 2.0 * a1 * (((1.414 * 180.0) / (p * 0.5)).cos() * std::f64::consts::PI / 180.0).cos();
    let c2 = b1;
    let c3 = -a1 * a1;
    let c1 = 1.0 - c2 - c3;
    let mut ssm = vec![0.0; n];
    let mut acc = vec![0.0; n];
    let mut ms = vec![0.0; n];
    for i in 0..n {
        if i > 1 {
            ssm[i] = c1 * (close[i] + close[i - 1]) / 2.0 + c2 * ssm[i - 1] + c3 * ssm[i - 2];
        } else {
            ssm[i] = close[i];
        }
        if i > period {
            acc[i] = acc[i - 1] + ssm[i] - ssm[i - period];
        } else {
            acc[i] = ssm[i];
            for k in 1..period {
                if i >= k {
                    acc[i] += ssm[i - k];
                }
            }
        }
        let slope = if i >= period { (ssm[i - period] - ssm[i]) / p } else { 0.0 };
        let mut total = 0.0;
        if i > period {
            for a in 1..(period + 1) {
                total += ssm[i] + a as f64 * slope - ssm[i - a];
            }
        }
        total /= p;
        ms[i] = if i > 0 { 0.04 * total * total + 0.96 * ms[i - 1] } else { 0.0 };
        out[i] = if ms[i] != 0.0 { total / ms[i].sqrt() } else { 0.0 };
    }
    out
}

/// SqSchaffTrendCycle: two rolling-normalisation stages over MACD.
fn stc(close: &[f64], schaff: usize, fast: usize, slow: usize) -> Vec<f64> {
    let n = close.len();
    let ema_fast = ema_seed(close, fast.max(1));
    let ema_slow = ema_seed(close, slow.max(1));
    let mut macd = vec![0.0; n];
    for i in 0..n {
        macd[i] = ema_fast[i] - ema_slow[i];
    }
    let mut k1 = vec![0.0; n];
    let mut d1 = vec![0.0; n];
    let mut k2 = vec![0.0; n];
    let mut val = vec![0.0; n];
    for i in 0..n {
        let start = if i + 1 > schaff { i + 1 - schaff } else { 0 };
        let mut lo = macd[start];
        let mut hi = macd[start];
        for a in (start + 1)..(i + 1) {
            if macd[a] < lo {
                lo = macd[a];
            }
            if macd[a] > hi {
                hi = macd[a];
            }
        }
        let span = hi - lo;
        k1[i] = if span > 0.0 {
            100.0 * ((macd[i] - lo) / span)
        } else if i > 0 {
            k1[i - 1]
        } else {
            0.0
        };
        d1[i] = if i > 0 { d1[i - 1] + 0.5 * (k1[i] - d1[i - 1]) } else { k1[i] };
        let mut lo2 = d1[start];
        let mut hi2 = d1[start];
        for a in (start + 1)..(i + 1) {
            if d1[a] < lo2 {
                lo2 = d1[a];
            }
            if d1[a] > hi2 {
                hi2 = d1[a];
            }
        }
        let span2 = hi2 - lo2;
        k2[i] = if span2 > 0.0 {
            100.0 * ((d1[i] - lo2) / span2)
        } else if i > 0 {
            k2[i - 1]
        } else {
            0.0
        };
        val[i] = if i > 0 { val[i - 1] + 0.5 * (k2[i] - val[i - 1]) } else { k2[i] };
    }
    val
}

/// SqLaguerreRSI.
fn laguerre(close: &[f64], gamma: f64) -> Vec<f64> {
    let n = close.len();
    let mut out = vec![0.0; n];
    if n == 0 {
        return out;
    }
    let (mut l0, mut l1, mut l2, mut l3) = (close[0], close[0], close[0], close[0]);
    for i in 0..n {
        let (l0a, l1a, l2a, l3a) = (l0, l1, l2, l3);
        l0 = (1.0 - gamma) * close[i] + gamma * l0a;
        l1 = -gamma * l0 + l0a + gamma * l1a;
        l2 = -gamma * l1 + l1a + gamma * l2a;
        l3 = -gamma * l2 + l2a + gamma * l3a;
        let cu = (l0 - l1).max(0.0) + (l1 - l2).max(0.0) + (l2 - l3).max(0.0);
        let cd = (l1 - l0).max(0.0) + (l2 - l1).max(0.0) + (l3 - l2).max(0.0);
        if cu + cd != 0.0 {
            out[i] = cu / (cu + cd);
        }
    }
    out
}

/// SqParabolicSAR, including the reversed-reversal bar clamp.
fn psar(h: &[f64], l: &[f64], step: f64, maximum: f64) -> Vec<f64> {
    let n = h.len();
    let mut sar = vec![F; n];
    if n < 3 {
        return sar;
    }
    let mut af = vec![0.0; n];
    let mut ep = vec![0.0; n];
    sar[0] = h[0];
    sar[1] = if h[0] > h[1] { h[0] } else { h[1] };
    af[0] = step;
    af[1] = step;
    ep[0] = l[1];
    ep[1] = l[1];
    let mut long_trend = false;
    let mut last_rev = 0usize;
    for i in 1..(n - 1) {
        if long_trend && sar[i] > l[i] {
            long_trend = false;
            let mut best = h[last_rev];
            for a in (last_rev + 1)..(i + 1) {
                if h[a] > best {
                    best = h[a];
                }
            }
            sar[i] = best;
            ep[i] = l[i];
            last_rev = i;
            af[i] = step;
        } else if (!long_trend) && sar[i] < h[i] {
            long_trend = true;
            let mut best = l[last_rev];
            for a in (last_rev + 1)..(i + 1) {
                if l[a] < best {
                    best = l[a];
                }
            }
            sar[i] = best;
            ep[i] = h[i];
            last_rev = i;
            af[i] = step;
        }
        if long_trend {
            if h[i] > ep[i - 1] && i != last_rev {
                ep[i] = h[i];
                af[i] = maximum.min(af[i - 1] + step);
            } else if i != last_rev {
                af[i] = af[i - 1];
                ep[i] = ep[i - 1];
            }
            sar[i + 1] = sar[i] + af[i] * (ep[i] - sar[i]);
            if sar[i + 1] > l[i] || sar[i + 1] > l[i - 1] {
                sar[i + 1] = l[i].min(l[i - 1]);
            }
        } else {
            if l[i] < ep[i - 1] && i != last_rev {
                ep[i] = l[i];
                af[i] = maximum.min(af[i - 1] + step);
            } else if i != last_rev {
                af[i] = af[i - 1];
                ep[i] = ep[i - 1];
            }
            sar[i + 1] = sar[i] + af[i] * (ep[i] - sar[i]);
            if sar[i + 1] < h[i] || sar[i + 1] < h[i - 1] {
                sar[i + 1] = h[i].max(h[i - 1]);
            }
        }
    }
    sar
}

/// SqSuperTrend (mode 1): the line chases the band, flipping on a close cross.
fn supertrend(h: &[f64], l: &[f64], c: &[f64], atr: &[f64], period: usize, mult: f64) -> Vec<f64> {
    let n = c.len();
    let mut raw = vec![0.0; n];
    let period = period.max(1);
    for i in period..n {
        let mid = (h[i] + l[i]) / 2.0;
        let upper = mid + mult * atr[i];
        let lower = mid - mult * atr[i];
        let prev = raw[i - 1];
        raw[i] = if c[i] > prev && c[i - 1] <= prev {
            lower
        } else if c[i] < prev && c[i - 1] >= prev {
            upper
        } else if prev < lower {
            lower
        } else if prev > upper {
            upper
        } else {
            prev
        };
    }
    for i in 0..period.min(n) {
        raw[i] = F;
    }
    raw
}

/// Wilder RSI (used by SqQQE).
fn rsi_wilder(close: &[f64], period: usize) -> Vec<f64> {
    let n = close.len();
    let mut out = vec![0.0; n];
    let period = period.max(1);
    if n <= period {
        return out;
    }
    let mut avg_gain = 0.0;
    let mut avg_loss = 0.0;
    for i in 1..(period + 1) {
        let delta = close[i] - close[i - 1];
        if delta > 0.0 {
            avg_gain += delta;
        } else {
            avg_loss += -delta;
        }
    }
    let p = period as f64;
    avg_gain /= p;
    avg_loss /= p;
    for i in period..n {
        if i > period {
            let delta = close[i] - close[i - 1];
            let gain = if delta > 0.0 { delta } else { 0.0 };
            let loss = if delta < 0.0 { -delta } else { 0.0 };
            avg_gain = (avg_gain * (p - 1.0) + gain) / p;
            avg_loss = (avg_loss * (p - 1.0) + loss) / p;
        }
        out[i] = if avg_loss == 0.0 {
            100.0
        } else {
            100.0 - 100.0 / (1.0 + avg_gain / avg_loss)
        };
    }
    out
}

/// SqQQE.
fn qqe(close: &[f64], rsi_period: usize, sf: usize, wf: f64) -> (Vec<f64>, Vec<f64>, Vec<f64>) {
    let n = close.len();
    let wilders = (rsi_period * 2).saturating_sub(1).max(1);
    let rsi = rsi_wilder(close, rsi_period);
    let rsi_ma = ema_seed(&rsi, sf.max(1));
    let mut atr_rsi = vec![0.0; n];
    if n > 0 {
        atr_rsi[0] = 0.0;
    }
    for i in 1..n {
        atr_rsi[i] = (rsi_ma[i] - rsi_ma[i - 1]).abs();
    }
    let ma_atr = ema_seed(&atr_rsi, wilders);
    let ma_atr_wp = ema_seed(&ma_atr, wilders);
    let mut tr = 0.0;
    let mut rsi_prev = if n > 0 { rsi_ma[0] } else { 0.0 };
    let mut level = vec![0.0; n];
    for i in 0..n {
        let dar = ma_atr_wp[i] * wf;
        let dv = tr;
        if rsi_ma[i] < tr {
            tr = rsi_ma[i] + dar;
            if rsi_prev < dv && tr > dv {
                tr = dv;
            }
        } else if rsi_ma[i] > tr {
            tr = rsi_ma[i] - dar;
            if rsi_prev > dv && tr < dv {
                tr = dv;
            }
        }
        level[i] = tr;
        rsi_prev = rsi_ma[i];
    }
    (rsi_ma, level, rsi)
}

/// SqWaveTrend.
fn wave_trend(h: &[f64], l: &[f64], c: &[f64], channel: usize, average: usize) -> (Vec<f64>, Vec<f64>) {
    let n = c.len();
    let mut wt1 = vec![0.0; n];
    let mut wt2 = vec![0.0; n];
    let mut esa = vec![0.0; n];
    let mut dev = vec![0.0; n];
    let mut ci = vec![0.0; n];
    if n == 0 {
        return (wt1, wt2);
    }
    let esa_m = 2.0 / (channel as f64 + 1.0);
    let d_m = esa_m;
    let tci_m = 2.0 / (average as f64 + 1.0);
    let wt2_m = 2.0 / 5.0;
    esa[0] = (h[0] + l[0] + c[0]) / 3.0;
    for i in 1..n {
        let ap = (h[i] + l[i] + c[i]) / 3.0;
        esa[i] = esa_m * ap + (1.0 - esa_m) * esa[i - 1];
        dev[i] = d_m * (ap - esa[i]).abs() + (1.0 - d_m) * dev[i - 1];
        if dev[i] != 0.0 {
            ci[i] = (ap - esa[i]) / (0.015 * dev[i]);
            wt1[i] = tci_m * ci[i] + (1.0 - tci_m) * wt1[i - 1];
            wt2[i] = wt2_m * wt1[i] + (1.0 - wt2_m) * wt2[i - 1];
        } else {
            ci[i] = 0.0;
            wt1[i] = wt1[i - 1];
            wt2[i] = wt2[i - 1];
        }
    }
    (wt1, wt2)
}

/// SqHullMovingAverage CHull, including its ring-buffer weighted sums.
fn hull(price: &[f64], full_period: usize, half: usize, sqrt_period: usize) -> Vec<f64> {
    let n = price.len();
    let mut out = vec![0.0; n];
    if n == 0 {
        return out;
    }
    let full = full_period.max(1);
    let half = half.max(1);
    let sqrtp = sqrt_period.max(1);
    let cap = full.max(sqrtp) + 2;
    let mut val = vec![0.0; cap];
    let mut val3 = vec![0.0; cap];
    let (mut ws1, mut ls1, mut ws2, mut ls2, mut ws3, mut ls3) =
        (0.0, 0.0, 0.0, 0.0, 0.0, 0.0);
    let (mut wt1, mut wt2, mut wt3) = (0.0, 0.0, 0.0);
    for i in 0..n {
        let v = price[i];
        val[i % cap] = v;
        if i > full {
            let old1 = ls1;
            ws1 = ws1 + v * half as f64 - old1;
            ls1 = old1 + v - val[(i - half) % cap];
            let old2 = ls2;
            ws2 = ws2 + v * full as f64 - old2;
            ls2 = old2 + v - val[(i - full) % cap];
        } else {
            ws1 = 0.0;
            ws2 = 0.0;
            ls1 = 0.0;
            ls2 = 0.0;
            wt1 = 0.0;
            wt2 = 0.0;
            let mut w1 = half as f64;
            let mut w2 = full as f64;
            let mut kk = 0usize;
            while w2 > 0.0 && i >= kk {
                let vv = val[(i - kk) % cap];
                if w1 > 0.0 {
                    ws1 += vv * w1;
                    ls1 += vv;
                    wt1 += w1;
                }
                ws2 += vv * w2;
                ls2 += vv;
                wt2 += w2;
                kk += 1;
                w1 -= 1.0;
                w2 -= 1.0;
            }
        }
        let v3 = if wt1 > 0.0 && wt2 > 0.0 {
            2.0 * ws1 / wt1 - ws2 / wt2
        } else {
            0.0
        };
        val3[i % cap] = v3;
        if i > sqrtp {
            let old3 = ls3;
            ws3 = ws3 + v3 * sqrtp as f64 - old3;
            ls3 = old3 + v3 - val3[(i - sqrtp) % cap];
        } else {
            ws3 = 0.0;
            ls3 = 0.0;
            wt3 = 0.0;
            let mut w3 = sqrtp as f64;
            let mut kk = 0usize;
            while w3 > 0.0 && i >= kk {
                let vv = val3[(i - kk) % cap];
                ws3 += vv * w3;
                ls3 += vv;
                wt3 += w3;
                kk += 1;
                w3 -= 1.0;
            }
        }
        out[i] = if wt3 != 0.0 { ws3 / wt3 } else { 0.0 };
    }
    out
}

/// SqHullMovingAverage's trend buffer: 1 up, 2 down, carried forward.
fn hull_trend(value: &[f64]) -> Vec<f64> {
    let n = value.len();
    let mut trend = vec![0.0; n];
    if n < 2 {
        return trend;
    }
    for i in 1..n {
        let d = value[i] - value[i - 1];
        trend[i] = if d.is_finite() {
            if d > 0.0 {
                1.0
            } else if d < 0.0 {
                2.0
            } else {
                0.0
            }
        } else {
            0.0
        };
    }
    let src = trend.clone();
    let mut seen = vec![0usize; n];
    let mut mx = 0usize;
    for i in 0..n {
        if trend[i] != 0.0 {
            mx = i;
        }
        seen[i] = mx;
    }
    for i in 0..n {
        if trend[i] == 0.0 {
            trend[i] = src[seen[i]];
        }
    }
    trend[0] = 0.0;
    trend
}

/// SqKAMA: ER over `period`, then the AMA recursion.
fn kama(close: &[f64], period: usize, fast: usize, slow: usize) -> Vec<f64> {
    let n = close.len();
    let mut out = vec![F; n];
    let period = period.max(1);
    if n <= period {
        return out;
    }
    let fast_sc = 2.0 / (fast as f64 + 1.0);
    let slow_sc = 2.0 / (slow as f64 + 1.0);
    out[period - 1] = close[period - 1];
    for i in period..n {
        let signal = (close[i] - close[i - period]).abs();
        let mut noise = 0.0;
        for d in 0..period {
            noise += (close[i - d] - close[i - d - 1]).abs();
        }
        let er = if noise != 0.0 { signal / noise } else { 0.0 };
        let ssc = er * (fast_sc - slow_sc) + slow_sc;
        let prev = out[i - 1];
        out[i] = ssc * ssc * (close[i] - prev) + prev;
    }
    out
}

/// SqSRPercentRank: share of the last `length` bars whose range holds the close.
fn sr_percent_rank(h: &[f64], l: &[f64], c: &[f64], atr: &[f64], length: usize, mode: i64) -> Vec<f64> {
    let n = c.len();
    let mut out = vec![0.0; n];
    let ln = length.max(1) as f64;
    for i in 0..n {
        let cn = c[i];
        let mut hits = 0usize;
        // Python's window is [i - length, i): `length` bars, ending before i.
        let start = if i >= length.max(1) { i - length.max(1) } else { 0 };
        if mode == 1 {
            for j in start..i {
                if cn > l[j] && cn < h[j] {
                    hits += 1;
                }
            }
        } else {
            let av = round6(atr[i]);
            for j in start..i {
                if cn > l[j] - av && cn < h[j] + av {
                    hits += 1;
                }
            }
        }
        out[i] = hits as f64 / ln * 100.0;
    }
    out
}


// ------------------------------------------------- session / calendar ports
const SECS_DAY: i64 = 86_400;

/// Contiguous runs of equal keys as `[(start, end), ...]`.
fn key_runs(keys: &[i64]) -> Vec<(usize, usize)> {
    let mut out = Vec::new();
    if keys.is_empty() {
        return out;
    }
    let mut start = 0usize;
    for i in 1..keys.len() {
        if keys[i] != keys[i - 1] {
            out.push((start, i));
            start = i;
        }
    }
    out.push((start, keys.len()));
    out
}

/// (year, month) of a day number since the epoch.
fn civil_month(day: i64) -> (i64, i64) {
    let z = day + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (if m <= 2 { y + 1 } else { y }, m)
}

/// Session keys: 1 daily, 2 weekly (Monday), 3 monthly, 4 yearly.
fn period_keys(t: &[i64], kind: i64) -> Vec<i64> {
    match kind {
        2 => t
            .iter()
            .map(|&x| {
                let day = x.div_euclid(SECS_DAY);
                day - (day + 3).rem_euclid(7)
            })
            .collect(),
        3 | 4 => t
            .iter()
            .map(|&x| {
                let (y, m) = civil_month(x.div_euclid(SECS_DAY));
                if kind == 3 {
                    y * 12 + m
                } else {
                    y
                }
            })
            .collect(),
        _ => t.iter().map(|&x| x.div_euclid(SECS_DAY)).collect(),
    }
}

fn lower_bound(a: &[i64], x: i64) -> usize {
    a.partition_point(|&v| v < x)
}

fn upper_bound(a: &[i64], x: i64) -> usize {
    a.partition_point(|&v| v <= x)
}

/// SqIchimoku, causal: Senkou values are not shifted forward.
fn ichimoku(h: &[f64], l: &[f64], c: &[f64], tenkan: usize, kijun: usize, senkou: usize) -> Vec<Vec<f64>> {
    let n = c.len();
    let ln = tenkan.max(1);
    let kn = kijun.max(1);
    let sn = senkou.max(1);
    let mut tk = vec![F; n];
    let mut kj = vec![F; n];
    let mut span_a = vec![F; n];
    let mut span_b = vec![F; n];
    let mut tick = vec![F; n];
    for i in 0..n {
        let mid = |w: usize| {
            let mut hi = h[i];
            let mut lo = l[i];
            let mut a = i as i64 - 1;
            while a > i as i64 - w as i64 && a >= 0 {
                let j = a as usize;
                if h[j] > hi {
                    hi = h[j];
                }
                if l[j] < lo {
                    lo = l[j];
                }
                a -= 1;
            }
            (hi + lo) / 2.0
        };
        tk[i] = mid(ln);
        kj[i] = mid(kn);
        span_b[i] = mid(sn);
        span_a[i] = (tk[i] + kj[i]) / 2.0;
        // Chikou: MQL5 look-ahead by kijun, padded with the last close.
        tick[i] = if i + kn < n { c[i + kn] } else { c[n - 1] };
    }
    for i in 0..n.min(ln - 1) {
        tk[i] = F;
    }
    for i in 0..n.min(kn - 1) {
        kj[i] = F;
        span_a[i] = F;
    }
    for i in 0..n.min(sn - 1) {
        span_b[i] = F;
    }
    vec![tk, kj, span_a, span_b, tick]
}

/// SqPivots: floor pivots of the previous session that starts at HH:MM.
fn pivots(h: &[f64], l: &[f64], c: &[f64], ts: &[i64], hour: usize, minute: usize) -> Vec<Vec<f64>> {
    let n = c.len();
    let offset = ((hour * 60 + minute) * 60) as i64;
    let keys: Vec<i64> = ts.iter().map(|&t| (t - offset).div_euclid(SECS_DAY)).collect();
    let runs = key_runs(&keys);
    let mut out = vec![vec![0.0; n]; 7];
    for r in 1..runs.len() {
        let (s0, e0) = runs[r];
        let (ps, pe) = runs[r - 1];
        let mut ph = f64::NEG_INFINITY;
        let mut pl = f64::INFINITY;
        for i in ps..pe {
            if h[i] > ph {
                ph = h[i];
            }
            if l[i] < pl {
                pl = l[i];
            }
        }
        let pc = c[pe - 1];
        let p = (ph + pl + pc) / 3.0;
        for i in s0..e0 {
            out[0][i] = p;
            out[1][i] = 2.0 * p - pl;
            out[2][i] = p + (ph - pl);
            out[3][i] = p + 2.0 * (ph - pl);
            out[4][i] = 2.0 * p - ph;
            out[5][i] = p - (ph - pl);
            out[6][i] = p - 2.0 * (ph - pl);
        }
    }
    out
}

/// SqFibo: retracement of the previous period's range (or body for 5-10).
fn fibo(
    o: &[f64],
    h: &[f64],
    l: &[f64],
    c: &[f64],
    ts: &[i64],
    mode: i64,
    x: usize,
    level: f64,
    custom: f64,
    start_date: i64,
) -> Vec<f64> {
    let n = c.len();
    let span = x.max(1);
    let keys: Vec<i64> = match mode {
        1 | 5 => period_keys(ts, 1),
        2 | 6 => period_keys(ts, 2),
        3 | 7 => period_keys(ts, 3),
        4 | 8 => ts.iter().map(|&t| t.div_euclid(SECS_DAY) / span as i64).collect(),
        9 | 10 => (0..n as i64).map(|i| i / span as i64).collect(),
        _ => period_keys(ts, 1),
    };
    let pct = if level != -9_999_999.0 { level } else { custom };
    let use_body = matches!(mode, 5 | 6 | 7 | 8 | 10);
    let runs = key_runs(&keys);
    let mut anchor = 1usize;
    if start_date > 0 {
        anchor = 0;
        for (r, &(s0, _)) in runs.iter().enumerate() {
            if ts[s0] >= start_date {
                anchor = r + 1;
                break;
            }
        }
    }
    let mut out = vec![0.0; n];
    for r in anchor..runs.len() {
        let (s0, e0) = runs[r];
        // Python indexes `runs[r - 1]`, which wraps to the last run at r == 0
        // (reachable when `start_date` selects no run at all).
        let prev = if r == 0 { runs.len() - 1 } else { r - 1 };
        let (ps, pe) = runs[prev];
        let (upper, lower) = if use_body {
            (o[ps].max(c[pe - 1]), o[ps].min(c[pe - 1]))
        } else {
            let mut hi = f64::NEG_INFINITY;
            let mut lo = f64::INFINITY;
            for i in ps..pe {
                if h[i] > hi {
                    hi = h[i];
                }
                if l[i] < lo {
                    lo = l[i];
                }
            }
            (hi, lo)
        };
        let delta = pct * (upper - lower) / 100.0;
        let bullish = c[pe - 1] > o[ps];
        let v = if bullish { upper - delta } else { lower + delta };
        for i in s0..e0 {
            out[i] = v;
        }
    }
    out
}

/// OHLC of the session `days_ago` sessions back (0 = the live session).
fn session_ohlc_kernel(o: &[f64], h: &[f64], l: &[f64], c: &[f64], sid: &[i64],
                       days_ago: i64, price_type: i64) -> Vec<f64> {
    let n = c.len();
    let mut out = vec![F; n];
    let mut hs_o = Vec::with_capacity(n);
    let mut hs_h = Vec::with_capacity(n);
    let mut hs_l = Vec::with_capacity(n);
    let mut hs_c = Vec::with_capacity(n);
    let mut count = 0usize;
    let mut cur_id = -2i64;
    let (mut cur_o, mut cur_h, mut cur_l, mut cur_c) = (0.0, 0.0, 0.0, 0.0);
    let back = days_ago;
    let mut last = F;
    for i in 0..n {
        let s = sid[i];
        if s < 0 {
            // MQL5 writes the last session value on every bar, including
            // bars outside the session window.
            out[i] = last;
            continue;
        }
        if cur_id == -2 || s != cur_id {
            if cur_id != -2 {
                hs_o.push(cur_o);
                hs_h.push(cur_h);
                hs_l.push(cur_l);
                hs_c.push(cur_c);
                count += 1;
            }
            cur_o = o[i];
            cur_h = h[i];
            cur_l = l[i];
            cur_c = c[i];
            cur_id = s;
        } else {
            if h[i] > cur_h {
                cur_h = h[i];
            }
            if l[i] < cur_l {
                cur_l = l[i];
            }
            cur_c = c[i];
        }
        let (ro, rh, rl, rc) = if back == 0 {
            (cur_o, cur_h, cur_l, cur_c)
        } else if (back - 1) < count as i64 {
            let j = count - back as usize;
            (hs_o[j], hs_h[j], hs_l[j], hs_c[j])
        } else {
            continue;
        };
        out[i] = match price_type {
            2 => rh,
            3 => rl,
            4 => rc,
            _ => ro,
        };
        last = out[i];
    }
    out
}

/// Session ids for daily [start, end) windows given in minutes of the day.
fn session_ids(ts: &[i64], start_min: i64, end_min: i64) -> Vec<i64> {
    let n = ts.len();
    let mut sid = vec![-1i64; n];
    if n == 0 {
        return sid;
    }
    let first = ts[0].div_euclid(SECS_DAY) - 2;
    let last = ts[n - 1].div_euclid(SECS_DAY) + 2;
    let days = last - first + 1;
    let s0 = first * SECS_DAY + start_min * 60;
    let mut ends: Vec<i64> = (0..days).map(|k| (first + k) * SECS_DAY + end_min * 60).collect();
    if end_min <= start_min {
        for e in ends.iter_mut() {
            *e += SECS_DAY;
        }
    }
    for i in 0..n {
        let k = (ts[i] - s0).div_euclid(SECS_DAY);
        if k < 0 || k >= days {
            continue;
        }
        if ts[i] < ends[k as usize] {
            sid[i] = k;
        }
    }
    sid
}

/// Session-anchored VWAP with volume-weighted standard-deviation bands.
fn anchored_vwap(h: &[f64], l: &[f64], c: &[f64], v: &[f64], ts: &[i64],
                 session_type: i64, mult: f64) -> Vec<Vec<f64>> {
    let n = c.len();
    let mut vwap = vec![F; n];
    let mut upper = vec![F; n];
    let mut lower = vec![F; n];
    let runs = key_runs(&period_keys(ts, session_type));
    for &(s0, e0) in &runs {
        let (mut cum_pv, mut cum_v, mut cum_pv2) = (0.0, 0.0, 0.0);
        for i in s0..e0 {
            let tp = (h[i] + l[i] + c[i]) / 3.0;
            let vol = if v[i] > 0.0 { v[i] } else { 1.0 };
            cum_pv += tp * vol;
            cum_v += vol;
            cum_pv2 += tp * tp * vol;
            let vw = cum_pv / cum_v;
            let mut variance = cum_pv2 / cum_v - vw * vw;
            if variance < 0.0 {
                variance = 0.0;
            }
            let sd = variance.sqrt();
            vwap[i] = vw;
            upper[i] = vw + mult * sd;
            lower[i] = vw - mult * sd;
        }
    }
    vec![vwap, upper, lower]
}

/// Literal SqHighestInRange / SqLowestInRange state machine.
fn in_range(ts: &[i64], vals: &[f64], from_min: i64, to_min: i64, use_max: bool) -> Vec<f64> {
    let n = ts.len();
    let mut out = vec![0.0; n];
    if n == 0 {
        return out;
    }
    let inf = 1879048191.0f64;
    let day0 = ts[0].div_euclid(SECS_DAY) * SECS_DAY;
    let mut ns = day0 + from_min * 60;
    let mut ne = day0 + to_min * 60;
    if ne < ns {
        ne += SECS_DAY;
    }
    let mut last_val = 0.0f64;
    let mut last_usable = 0.0f64;
    let mut cur_val = if use_max { 0.0 } else { inf };
    for i in 1..n {
        let ti = ts[i];
        if ti >= ne {
            let d = ti.div_euclid(SECS_DAY) * SECS_DAY;
            ns = d + from_min * 60;
            ne = d + to_min * 60;
            last_val = cur_val;
            cur_val = if use_max { 0.0 } else { inf };
            if ne <= ti {
                if ne < ns {
                    ne += SECS_DAY;
                } else {
                    ns += SECS_DAY;
                    ne += SECS_DAY;
                }
            }
            if ns <= ti {
                cur_val = vals[i];
            }
        } else if ti >= ns {
            if use_max {
                if vals[i] > cur_val {
                    cur_val = vals[i];
                }
            } else if vals[i] < cur_val {
                cur_val = vals[i];
            }
        } else {
            cur_val = if use_max { 0.0 } else { inf };
        }
        if use_max {
            if last_val > 0.0 {
                last_usable = last_val;
                out[i] = last_val;
            } else {
                out[i] = last_usable;
            }
        } else if last_val < inf {
            last_usable = last_val;
            out[i] = last_val;
        } else {
            out[i] = last_usable;
        }
    }
    out
}

// --------------------------------------------------------------- dispatch
/// True when `id` is one of the ports below.
pub fn supports(id: &str) -> bool {
    matches!(
        id,
        "SqTrueRange"
            | "SqATR"
            | "SqROC"
            | "SqWPR"
            | "SqHighest"
            | "SqLowest"
            | "SqHighestIndex"
            | "SqLowestIndex"
            | "SqLinReg"
            | "SqEfficiencyRatio"
            | "SqAvgVolume"
            | "SqBullsPower"
            | "SqBearsPower"
            | "SqBBWidthRatio"
            | "SqCCI"
            | "SqAroon"
            | "SqADX"
            | "SqStochastic"
            | "SqVortex"
            | "SqUlcerIndex"
            | "SqVWAP"
            | "SqKeltnerChannel"
            | "SqMTKeltnerChannel"
            | "SqHeikenAshi"
            | "SqFractal"
            | "SqGannHiLo"
            | "SqReflex"
            | "SqSchaffTrendCycle"
            | "SqLaguerreRSI"
            | "SqParabolicSAR"
            | "SqSuperTrend"
            | "SqQQE"
            | "SqWaveTrend"
            | "SqHullMovingAverage"
            | "SqKAMA"
            | "SqSRPercentRank"
            | "SqIchimoku"
            | "SqPivots"
            | "SqFibo"
            | "SqSessionOHLC"
            | "SqAnchoredVWAP"
            | "SqHighestInRange"
            | "SqLowestInRange"
            | "SqVolumeProfile"
            | "SqVolumeProfileCustomHours"
            | "SqVolumeProfileMultiSession"
            | "SqTPOProfile"
            | "MT5MACD"
            | "MT5RSI"
            | "MT5BB"
            | "MT5MFI"
            | "MT5OBV"
            | "MT5AO"
            | "MT5Ultimate"
            | "MT5DeMarker"
            | "MT5TRIX"
            | "MT5Alligator"
            | "MT5Donchian"
    )
}

/// Every `Sq*` id this module implements (reported by `--supported`).
pub fn supported_ids() -> Vec<&'static str> {
    vec![
        "SqTrueRange",
        "SqATR",
        "SqROC",
        "SqWPR",
        "SqHighest",
        "SqLowest",
        "SqHighestIndex",
        "SqLowestIndex",
        "SqLinReg",
        "SqEfficiencyRatio",
        "SqAvgVolume",
        "SqBullsPower",
        "SqBearsPower",
        "SqBBWidthRatio",
        "SqCCI",
        "SqAroon",
        "SqADX",
        "SqStochastic",
        "SqVortex",
        "SqUlcerIndex",
        "SqVWAP",
        "SqKeltnerChannel",
        "SqMTKeltnerChannel",
        "SqHeikenAshi",
        "SqFractal",
        "SqGannHiLo",
        "SqReflex",
        "SqSchaffTrendCycle",
        "SqLaguerreRSI",
        "SqParabolicSAR",
        "SqSuperTrend",
        "SqQQE",
        "SqWaveTrend",
        "SqHullMovingAverage",
        "SqKAMA",
        "SqSRPercentRank",
        "SqIchimoku",
        "SqPivots",
        "SqFibo",
        "SqSessionOHLC",
        "SqAnchoredVWAP",
        "SqHighestInRange",
        "SqLowestInRange",
        "SqVolumeProfile",
        "SqVolumeProfileCustomHours",
        "SqVolumeProfileMultiSession",
        "SqTPOProfile",
        "MT5MACD",
        "MT5RSI",
        "MT5BB",
        "MT5MFI",
        "MT5OBV",
        "MT5AO",
        "MT5Ultimate",
        "MT5DeMarker",
        "MT5TRIX",
        "MT5Alligator",
        "MT5Donchian",
    ]
}

fn map2v(a: &[f64], b: &[f64], f: impl Fn(f64, f64) -> f64) -> Vec<f64> {
    a.iter().zip(b.iter()).map(|(&x, &y)| f(x, y)).collect()
}

fn rsi_value(up: f64, down: f64) -> f64 {
    if down != 0.0 {
        100.0 - 100.0 / (1.0 + up / down)
    } else if up != 0.0 {
        100.0
    } else {
        50.0
    }
}

fn mt5_rsi(price: &[f64], period: usize) -> Vec<f64> {
    let n = price.len();
    let mut out = vec![F; n];
    let p = period.max(1);
    if n <= p {
        return out;
    }
    let mut up = vec![0.0; n];
    let mut dn = vec![0.0; n];
    let mut sum_up = 0.0;
    let mut sum_dn = 0.0;
    for i in 1..=p {
        let d = price[i] - price[i - 1];
        if d > 0.0 {
            sum_up += d;
            up[i] = d;
        } else if d < 0.0 {
            sum_dn -= d;
            dn[i] = -d;
        }
    }
    let mut avg_up = sum_up / p as f64;
    let mut avg_dn = sum_dn / p as f64;
    out[p] = rsi_value(avg_up, avg_dn);
    for i in (p + 1)..n {
        let d = price[i] - price[i - 1];
        let (pu, pd) = if d > 0.0 {
            (d, 0.0)
        } else if d < 0.0 {
            (0.0, -d)
        } else {
            (0.0, 0.0)
        };
        avg_up = (avg_up * (p as f64 - 1.0) + pu) / p as f64;
        avg_dn = (avg_dn * (p as f64 - 1.0) + pd) / p as f64;
        out[i] = rsi_value(avg_up, avg_dn);
    }
    out
}

fn mt5_bb(price: &[f64], period: usize, dev: f64) -> Vec<Vec<f64>> {
    let n = price.len();
    let p = period.max(2);
    let mid = roll_mean(price, p, p);
    let sd = roll_std0(price, p, p);
    let up: Vec<f64> = mid.iter().zip(sd.iter()).map(|(&m, &s)| m + dev * s).collect();
    let lo: Vec<f64> = mid.iter().zip(sd.iter()).map(|(&m, &s)| m - dev * s).collect();
    let span: Vec<f64> = up.iter().zip(lo.iter()).map(|(&u, &l)| u - l).collect();
    let pctb: Vec<f64> = (0..n)
        .map(|i| {
            if span[i].is_finite() && span[i] != 0.0 && price[i].is_finite() && lo[i].is_finite() {
                (price[i] - lo[i]) / span[i]
            } else {
                F
            }
        })
        .collect();
    let width: Vec<f64> = (0..n)
        .map(|i| {
            if mid[i].is_finite() && mid[i] != 0.0 && span[i].is_finite() {
                span[i] / mid[i]
            } else {
                F
            }
        })
        .collect();
    vec![mid, up, lo, pctb, width]
}

fn mt5_mfi(h: &[f64], l: &[f64], c: &[f64], v: &[f64], period: usize) -> Vec<f64> {
    let n = c.len();
    let p = period.max(1);
    let tp: Vec<f64> = (0..n).map(|i| (h[i] + l[i] + c[i]) / 3.0).collect();
    let mut pos = vec![F; n];
    let mut neg = vec![F; n];
    for i in 1..n {
        if tp[i] > tp[i - 1] {
            pos[i] = tp[i] * v[i];
            neg[i] = 0.0;
        } else if tp[i] < tp[i - 1] {
            pos[i] = 0.0;
            neg[i] = tp[i] * v[i];
        } else {
            pos[i] = 0.0;
            neg[i] = 0.0;
        }
    }
    let sp = roll_sum_exact(&pos, p, p);
    let sn = roll_sum_exact(&neg, p, p);
    (0..n)
        .map(|i| {
            if sp[i].is_finite() && sn[i].is_finite() {
                if sn[i] > 0.0 {
                    100.0 - 100.0 / (1.0 + sp[i] / sn[i])
                } else {
                    100.0
                }
            } else {
                F
            }
        })
        .collect()
}

fn mt5_obv(c: &[f64], v: &[f64], period: usize) -> Vec<Vec<f64>> {
    let n = c.len();
    let p = period.max(1);
    let mut obv = vec![0.0; n];
    if n > 0 {
        obv[0] = v[0];
        for i in 1..n {
            obv[i] = if c[i] > c[i - 1] {
                obv[i - 1] + v[i]
            } else if c[i] < c[i - 1] {
                obv[i - 1] - v[i]
            } else {
                obv[i - 1]
            };
        }
    }
    let mut prefix = vec![0.0; n + 1];
    for i in 0..n {
        prefix[i + 1] = prefix[i] + v[i];
    }
    let mut slope = vec![F; n];
    for i in p..n {
        let denom = prefix[i + 1] - prefix[i - p + 1];
        if denom != 0.0 {
            slope[i] = (obv[i] - obv[i - p]) / denom;
        }
    }
    vec![obv, slope]
}

fn mt5_ultimate(h: &[f64], l: &[f64], c: &[f64], p1: usize, p2: usize, p3: usize)
    -> Vec<f64> {
    let n = c.len();
    let mut bp = vec![F; n];
    let mut tr = vec![F; n];
    for i in 1..n {
        let low_min = if l[i] < c[i - 1] { l[i] } else { c[i - 1] };
        let high_max = if h[i] > c[i - 1] { h[i] } else { c[i - 1] };
        bp[i] = c[i] - low_min;
        tr[i] = high_max - low_min;
    }
    let avg = |period: usize| -> Vec<f64> {
        let p = period.max(1);
        let sb = roll_sum_exact(&bp, p, p);
        let st = roll_sum_exact(&tr, p, p);
        (0..n)
            .map(|i| {
                if sb[i].is_finite() && st[i].is_finite() && st[i] != 0.0 {
                    sb[i] / st[i]
                } else {
                    F
                }
            })
            .collect()
    };
    let a1 = avg(p1);
    let a2 = avg(p2);
    let a3 = avg(p3);
    (0..n)
        .map(|i| {
            let v = 4.0 * a1[i] + 2.0 * a2[i] + a3[i];
            if v.is_finite() {
                100.0 * v / 7.0
            } else {
                F
            }
        })
        .collect()
}

fn mt5_demarker(h: &[f64], l: &[f64], period: usize) -> Vec<f64> {
    let n = h.len();
    let p = period.max(1);
    let mut dmax = vec![0.0; n];
    let mut dmin = vec![0.0; n];
    for i in 1..n {
        dmax[i] = (h[i] - h[i - 1]).max(0.0);
        dmin[i] = (l[i - 1] - l[i]).max(0.0);
    }
    let up = roll_mean(&dmax, p, p);
    let dn = roll_mean(&dmin, p, p);
    (0..n)
        .map(|i| {
            if up[i].is_finite() && dn[i].is_finite() {
                let den = up[i] + dn[i];
                if den != 0.0 { up[i] / den } else { 0.0 }
            } else {
                F
            }
        })
        .collect()
}

fn mt5_trix(price: &[f64], period: usize, signal: usize) -> Vec<Vec<f64>> {
    let n = price.len();
    let p = period.max(1);
    let s_n = signal.max(1);
    let e1 = ewm_span(price, p);
    let e2 = ewm_span(&e1, p);
    let e3 = ewm_span(&e2, p);
    let mut trix = vec![F; n];
    for i in 1..n {
        let prev = e3[i - 1];
        if e3[i].is_finite() && prev.is_finite() && prev != 0.0 {
            trix[i] = 100.0 * (e3[i] - prev) / prev;
        }
    }
    let sig = roll_mean(&trix, s_n, s_n);
    vec![trix, sig]
}

fn arg(args: &[f64], i: usize, dflt: f64) -> f64 {
    args.get(i).copied().unwrap_or(dflt)
}

fn ip(args: &[f64], i: usize, dflt: usize) -> usize {
    let v = arg(args, i, dflt as f64).round();
    if v.is_finite() && v >= 0.0 {
        v as usize
    } else {
        dflt
    }
}

/// Compute one ported `Sq*` indicator, or `None` when it is not covered.
pub fn compute(id: &str, args: &[f64], s: &Series, ts: &[i64]) -> Option<Vec<Vec<f64>>> {
    if let Some(v) = crate::profiles::compute(id, args, s, ts) {
        return Some(v);
    }
    let h = s.high;
    let l = s.low;
    let c = s.close;
    let n = c.len();
    Some(match id {
        "SqTrueRange" => vec![true_range(h, l, c)],
        "SqATR" => vec![atr_sqx(h, l, c, ip(args, 0, 14).max(1))],
        "SqROC" => vec![roc(c, ip(args, 0, 5))],
        "SqWPR" => vec![wpr(h, l, c, ip(args, 0, 14))],
        "SqHighest" => vec![extremum(&price(s, arg(args, 1, 2.0)), ip(args, 0, 14).max(1), true)],
        "SqLowest" => vec![extremum(&price(s, arg(args, 1, 2.0)), ip(args, 0, 14).max(1), false)],
        "SqHighestIndex" => vec![extremum_index(
            &price(s, arg(args, 1, 2.0)),
            ip(args, 0, 14).max(1),
            true,
        )],
        "SqLowestIndex" => vec![extremum_index(
            &price(s, arg(args, 1, 2.0)),
            ip(args, 0, 14).max(1),
            false,
        )],
        "SqLinReg" => vec![linreg(&price(s, arg(args, 1, 1.0)), ip(args, 0, 14))],
        "SqEfficiencyRatio" => vec![efficiency(c, ip(args, 0, 10))],
        "SqAvgVolume" => vec![
            sma_full(s.volume, ip(args, 0, 14).max(1)),
            s.volume.to_vec(),
        ],
        "SqBullsPower" | "SqBearsPower" => {
            let period = ip(args, 0, 13).max(1);
            let ema = ema_seed(&price(s, arg(args, 1, 1.0)), period);
            let mut out = vec![F; n];
            let field = if id == "SqBullsPower" { h } else { l };
            for i in period..n {
                out[i] = field[i] - ema[i];
            }
            vec![out]
        }
        "SqBBWidthRatio" => vec![bbwidth(
            &price(s, arg(args, 2, 1.0)),
            ip(args, 0, 20),
            arg(args, 1, 2.0),
        )],
        "SqCCI" => vec![cci(&price(s, arg(args, 1, 6.0)), ip(args, 0, 14))],
        "SqADX" => {
            let (a, p, m) = adx(h, l, c, ip(args, 0, 14));
            vec![a, p, m]
        }
        "SqStochastic" => {
            let (k, d) = stochastic(
                h,
                l,
                c,
                ip(args, 0, 5),
                ip(args, 1, 3),
                ip(args, 2, 3),
                arg(args, 3, 0.0).round() as i64,
                arg(args, 4, 0.0).round() as i64 == 1,
            );
            vec![k, d]
        }
        "SqVortex" => {
            let (plus, minus) = vortex(h, l, c, ip(args, 0, 32));
            vec![plus, minus]
        }
        "SqUlcerIndex" => vec![ulcer(c, ip(args, 1, 24), arg(args, 0, 1.0).round() as i64)],
        "SqVWAP" => {
            let n = c.len();
            let mut typical = vec![0.0; n];
            for i in 0..n {
                typical[i] = (s.open[i] + s.high[i] + s.low[i] + s.close[i]) / 4.0;
            }
            vec![sq_vwap(&typical, s.volume, ip(args, 0, 10))]
        }
        "SqKeltnerChannel" => {
            let (u, lo, m) = keltner(s, ip(args, 0, 20).max(2), arg(args, 1, 1.5), true);
            vec![u, lo, m]
        }
        "SqMTKeltnerChannel" => {
            let (u, lo, m) = keltner(s, ip(args, 0, 20).max(2), arg(args, 1, 1.5), false);
            vec![u, lo, m]
        }
        "SqHeikenAshi" => {
            let (o, hh, ll, cc) = heiken_ashi(s.open, h, l, c);
            vec![o, hh, ll, cc]
        }
        "SqFractal" => {
            let (u, d) = fractal(h, l, ip(args, 0, 3));
            vec![u, d]
        }
        "SqGannHiLo" => vec![gann_hilo(h, l, c, ip(args, 0, 10).max(2))],
        "SqIchimoku" => {
            let mut r = ichimoku(h, l, c, ip(args, 0, 9), ip(args, 1, 26), ip(args, 2, 52));
            r.truncate(5);
            r
        }
        "SqPivots" => pivots(h, l, c, ts, ip(args, 0, 8), ip(args, 1, 20)),
        "SqFibo" => vec![fibo(
            s.open,
            h,
            l,
            c,
            ts,
            arg(args, 0, 1.0).round() as i64,
            ip(args, 1, 1),
            arg(args, 2, 61.8),
            arg(args, 3, 0.0),
            arg(args, 4, 0.0).round() as i64,
        )],
        "SqSessionOHLC" => {
            let start_min = ip(args, 1, 0) as i64 * 60 + ip(args, 2, 0) as i64;
            let end_min = ip(args, 3, 0) as i64 * 60 + ip(args, 4, 0) as i64;
            let sid = session_ids(ts, start_min, end_min);
            vec![session_ohlc_kernel(
                s.open,
                h,
                l,
                c,
                &sid,
                ip(args, 5, 0) as i64,
                arg(args, 0, 1.0).round() as i64,
            )]
        }
        "SqAnchoredVWAP" => anchored_vwap(
            h,
            l,
            c,
            s.volume,
            ts,
            arg(args, 0, 1.0).round() as i64,
            arg(args, 1, 1.0),
        ),
        "SqHighestInRange" => vec![in_range(ts, h, arg(args, 0, 0.0) as i64, arg(args, 1, 0.0) as i64, true)],
        "SqLowestInRange" => vec![in_range(ts, l, arg(args, 0, 0.0) as i64, arg(args, 1, 0.0) as i64, false)],
        "SqReflex" => vec![reflex(c, ip(args, 0, 24))],
        "SqSchaffTrendCycle" => vec![stc(c, ip(args, 0, 10).max(1), ip(args, 1, 20), ip(args, 2, 50))],
        "SqLaguerreRSI" => vec![laguerre(c, arg(args, 0, 0.7))],
        "SqParabolicSAR" => vec![psar(h, l, arg(args, 0, 0.02), arg(args, 1, 0.2))],
        "SqSuperTrend" => {
            if n == 0 || arg(args, 0, 1.0).round() as i64 != 1 {
                vec![vec![F; n]]
            } else {
                let period = ip(args, 1, 24).max(2);
                // Python reads ATR through getIndicatorValue(): NormalizeDouble(., 6).
                let atr: Vec<f64> = atr_mt5(h, l, c, period)
                    .iter()
                    .map(|&v| if v.is_finite() { round6(v) } else { F })
                    .collect();
                vec![supertrend(h, l, c, &atr, ip(args, 1, 24).max(1), arg(args, 2, 3.0))]
            }
        }
        "SqQQE" => {
            let (fast, slow, rsi) = qqe(
                c,
                ip(args, 0, 14),
                ip(args, 1, 5).max(1),
                arg(args, 2, 4.236),
            );
            vec![fast, slow, rsi]
        }
        "SqWaveTrend" => {
            let (w1, w2) = wave_trend(h, l, c, ip(args, 0, 10), ip(args, 1, 21));
            vec![w1, w2]
        }
        "SqHullMovingAverage" => {
            let full = ip(args, 0, 20).max(2);
            let div = { let d = arg(args, 1, 2.0); if d > 1.0 { d } else { 1.0 } };
            let half = ((full as f64 / div) as usize).max(1);
            let sqrt_period = ((full as f64).sqrt() as usize).max(1);
            let value = hull(&price(s, arg(args, 2, 1.0)), full, half, sqrt_period);
            let trend = hull_trend(&value);
            vec![value, trend]
        }
        "SqKAMA" => vec![kama(
            &price(s, arg(args, 3, 2.0)),
            ip(args, 0, 10),
            ip(args, 1, 2),
            ip(args, 2, 30),
        )],
        "SqSRPercentRank" => {
            let mode = arg(args, 0, 2.0).round() as i64;
            let atr = if mode == 2 {
                atr_mt5(h, l, c, ip(args, 2, 12).max(1))
            } else {
                vec![0.0; n]
            };
            vec![sr_percent_rank(h, l, c, &atr, ip(args, 1, 120), mode)]
        }
        "SqAroon" => {
            let (bulls, bears) = aroon(h, l, ip(args, 0, 9));
            let k = ip(args, 1, 0);
            vec![shift_causal(&bulls, k), shift_causal(&bears, k)]
        }
        "MT5MACD" => {
            let fast = ip(args, 0, 12).max(1);
            let slow = ip(args, 1, 26).max(1);
            let sig_n = ip(args, 2, 9).max(1);
            let p = price(s, arg(args, 3, 1.0));
            let line = map2v(&ewm_span(&p, fast), &ewm_span(&p, slow), |a, b| a - b);
            let sig = roll_mean(&line, sig_n, sig_n);
            let hist = map2v(&line, &sig, |a, b| a - b);
            vec![line, sig, hist]
        }
        "MT5RSI" => vec![mt5_rsi(&price(s, arg(args, 1, 1.0)), ip(args, 0, 14))],
        "MT5BB" => mt5_bb(
            &price(s, arg(args, 2, 1.0)),
            ip(args, 0, 20),
            arg(args, 1, 2.0),
        ),
        "MT5MFI" => vec![mt5_mfi(h, l, c, s.volume, ip(args, 0, 14))],
        "MT5OBV" => mt5_obv(c, s.volume, ip(args, 0, 20)),
        "MT5AO" => {
            let hl2: Vec<f64> = h.iter().zip(l).map(|(a, b)| (a + b) / 2.0).collect();
            let f = ip(args, 0, 5).max(1);
            let sl = ip(args, 1, 34).max(1);
            vec![map2v(&roll_mean(&hl2, f, f), &roll_mean(&hl2, sl, sl), |a, b| a - b)]
        }
        "MT5Ultimate" => vec![mt5_ultimate(
            h,
            l,
            c,
            ip(args, 0, 7),
            ip(args, 1, 14),
            ip(args, 2, 28),
        )],
        "MT5DeMarker" => vec![mt5_demarker(h, l, ip(args, 0, 14))],
        "MT5TRIX" => mt5_trix(
            &price(s, arg(args, 2, 1.0)),
            ip(args, 0, 14),
            ip(args, 1, 9),
        ),
        "MT5Alligator" => {
            let p = price(s, arg(args, 3, 5.0));
            vec![
                ewm_alpha_n(&p, ip(args, 0, 13).max(1)),
                ewm_alpha_n(&p, ip(args, 1, 8).max(1)),
                ewm_alpha_n(&p, ip(args, 2, 5).max(1)),
            ]
        }
        "MT5Donchian" => {
            let p_n = ip(args, 0, 20).max(1);
            let up = shift_causal(&roll_max(h, p_n), 1);
            let lo = shift_causal(&roll_min(l, p_n), 1);
            let mid = map2v(&up, &lo, |a, b| (a + b) / 2.0);
            vec![up, mid, lo]
        }
        _ => return None,
    })
}
