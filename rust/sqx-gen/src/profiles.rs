//! Ports of the four session profile indicators:
//! `SqVolumeProfile`, `SqVolumeProfileCustomHours`, `SqVolumeProfileMultiSession`
//! and `SqTPOProfile`.
//!
//! Each function mirrors `sqx.mt5_indicators` and the numba kernels in
//! `sqx.sq_kernels` line for line.  Parameter order is the Python spec order.

use crate::indicators::Series;

const DAY: i64 = 86_400;
const PROFILE_KEYS: usize = 29;
const TPO_KEYS: usize = 15;

fn argf(args: &[f64], i: usize, d: f64) -> f64 {
    args.get(i).copied().unwrap_or(d)
}

fn argi(args: &[f64], i: usize, d: i64) -> i64 {
    let v = argf(args, i, d as f64);
    if v.is_finite() {
        v.round() as i64
    } else {
        d
    }
}

fn lower_bound(ts: &[i64], target: i64) -> usize {
    let mut lo = 0usize;
    let mut hi = ts.len();
    while lo < hi {
        let mid = lo + (hi - lo) / 2;
        if ts[mid] < target {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    lo
}

fn days_to_ymd(z: i64) -> (i64, i64, i64) {
    let z = z + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (if m <= 2 { y + 1 } else { y }, m, d)
}

/// Minimum positive gap between sorted unique closes, or 1e-5.
fn tick_size(s: &Series, over: f64) -> f64 {
    if over > 0.0 {
        return over;
    }
    let mut xs: Vec<f64> = s.close.iter().copied().filter(|v| v.is_finite()).collect();
    xs.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let mut best = f64::INFINITY;
    let mut prev: Option<f64> = None;
    for v in xs {
        if let Some(p) = prev {
            if v > p {
                let d = v - p;
                if d < best {
                    best = d;
                }
            }
        }
        prev = Some(v);
    }
    if best.is_finite() {
        best
    } else {
        1e-5
    }
}

/// Session keys: 1 daily, 2 weekly (Monday), 3 monthly, 4 yearly.
fn period_keys(ts: &[i64], kind: i64) -> Vec<i64> {
    match kind {
        2 => ts
            .iter()
            .map(|&t| {
                let day = t.div_euclid(DAY);
                day - (day + 3).rem_euclid(7)
            })
            .collect(),
        3 => ts
            .iter()
            .map(|&t| {
                let (y, m, _) = days_to_ymd(t.div_euclid(DAY));
                y * 12 + (m - 1)
            })
            .collect(),
        4 => ts
            .iter()
            .map(|&t| days_to_ymd(t.div_euclid(DAY)).0)
            .collect(),
        _ => ts.iter().map(|&t| t.div_euclid(DAY)).collect(),
    }
}

fn runs(keys: &[i64]) -> Vec<(usize, usize)> {
    let n = keys.len();
    if n == 0 {
        return Vec::new();
    }
    let mut out = Vec::new();
    let mut start = 0usize;
    for i in 1..n {
        if keys[i] != keys[i - 1] {
            out.push((start, i));
            start = i;
        }
    }
    out.push((start, n));
    out
}

fn period_groups(ts: &[i64], kind: i64) -> Vec<(usize, usize)> {
    runs(&period_keys(ts, kind))
}

fn hour_groups(ts: &[i64], start_min: i64, end_min: i64) -> Vec<(usize, usize)> {
    if ts.is_empty() {
        return Vec::new();
    }
    let min_t = *ts.iter().min().unwrap_or(&0);
    let max_t = *ts.iter().max().unwrap_or(&0);
    let first = min_t.div_euclid(DAY) - 2;
    let last = max_t.div_euclid(DAY) + 2;
    let mut out = Vec::new();
    for day in first..=last {
        let start = day * DAY + start_min * 60;
        let mut end = day * DAY + end_min * 60;
        if end_min <= start_min {
            end += DAY;
        }
        let lo = lower_bound(ts, start);
        let hi = lower_bound(ts, end);
        if hi > lo {
            out.push((lo, hi));
        }
    }
    out
}

// ------------------------------------------------------------- profile block
fn profile_block(
    h: &[f64], l: &[f64], o: &[f64], c: &[f64], vol: &[f64], clock: &[i64],
    start: usize, end: usize,
    rows: i64, bin_mode: i64, ticks_per_bin: i64, tick: f64,
    va_pct: f64, hvn_count: i64, hvn_thr: f64, lvn_thr: f64, enable_lvn: bool,
    start_time: f64, end_time: f64, ib_seconds: i64,
) -> [f64; 32] {
    let _ = end_time;
    let mut out = [0.0f64; 32];
    let nb = end - start;
    if nb == 0 {
        return out;
    }
    let mut hi = f64::NEG_INFINITY;
    let mut lo = f64::INFINITY;
    for i in start..end {
        if h[i] > hi {
            hi = h[i];
        }
        if l[i] < lo {
            lo = l[i];
        }
    }
    out[29] = hi;
    out[30] = lo;
    if !hi.is_finite() || !lo.is_finite() || hi <= lo {
        return out;
    }
    let span = hi - lo;
    let (num_bins, bin_size): (usize, f64);
    if bin_mode == 2 {
        let bs = ticks_per_bin.max(1) as f64 * tick;
        let nbins = (span / bs).ceil() as i64;
        num_bins = nbins.clamp(1, 1000) as usize;
        bin_size = bs;
    } else {
        num_bins = rows.clamp(10, 500) as usize;
        bin_size = span / num_bins as f64;
    }

    let mut vol_bins = vec![0.0f64; num_bins];
    let mut bull_bins = vec![0.0f64; num_bins];
    let mut bear_bins = vec![0.0f64; num_bins];
    let mut total = 0.0f64;
    let mut bull_total = 0.0f64;
    let mut bear_total = 0.0f64;

    for i in start..end {
        let mut bar_vol = vol[i];
        if bar_vol <= 0.0 {
            bar_vol = 0.0;
        }
        let mut hi_bin = ((h[i] - lo) / bin_size) as i64;
        let mut lo_bin = ((l[i] - lo) / bin_size) as i64;
        hi_bin = hi_bin.clamp(0, num_bins as i64 - 1);
        lo_bin = lo_bin.clamp(0, num_bins as i64 - 1);
        let per_bin = bar_vol / (hi_bin - lo_bin + 1) as f64;
        let is_bull = c[i] >= o[i];
        for j in lo_bin..=hi_bin {
            let j = j as usize;
            vol_bins[j] += per_bin;
            if is_bull {
                bull_bins[j] += per_bin;
            } else {
                bear_bins[j] += per_bin;
            }
        }
        total += bar_vol;
        if is_bull {
            bull_total += bar_vol;
        } else {
            bear_total += bar_vol;
        }
    }
    if total <= 0.0 {
        return out;
    }

    let mut poc_idx = 0usize;
    for j in 1..num_bins {
        if vol_bins[j] > vol_bins[poc_idx] {
            poc_idx = j;
        }
    }
    let poc = lo + (poc_idx as f64 + 0.5) * bin_size;

    let target = total * va_pct / 100.0;
    let mut acc = vol_bins[poc_idx];
    let mut upper = poc_idx;
    let mut lower = poc_idx;
    while acc < target {
        let can_up = upper + 1 < num_bins;
        let can_down = lower > 0;
        if !can_up && !can_down {
            break;
        }
        let above = if can_up { vol_bins[upper + 1] } else { -1.0 };
        let below = if can_down { vol_bins[lower - 1] } else { -1.0 };
        if above >= below {
            upper += 1;
            acc += vol_bins[upper];
        } else {
            lower -= 1;
            acc += vol_bins[lower];
        }
    }
    let vah = lo + (upper + 1) as f64 * bin_size;
    let val = lo + lower as f64 * bin_size;

    let mut hvn = [0.0f64; 5];
    let mut lvn = [0.0f64; 5];
    let mut max_vol = 0.0f64;
    for j in 0..num_bins {
        if vol_bins[j] > max_vol {
            max_vol = vol_bins[j];
        }
    }
    if max_vol > 0.0 {
        let threshold = max_vol * hvn_thr / 100.0;
        let max_nodes = hvn_count.min(5).max(0) as usize;
        let mut cv: Vec<f64> = Vec::new();
        let mut ci: Vec<usize> = Vec::new();
        for j in 0..num_bins {
            if j == poc_idx || vol_bins[j] < threshold {
                continue;
            }
            let left = if j > 0 { vol_bins[j - 1] } else { -1.0 };
            let right = if j < num_bins - 1 { vol_bins[j + 1] } else { -1.0 };
            if vol_bins[j] > left && vol_bins[j] > right {
                cv.push(vol_bins[j]);
                ci.push(j);
            }
        }
        for a in 1..cv.len() {
            let v = cv[a];
            let ix = ci[a];
            let mut b = a as i64 - 1;
            while b >= 0 {
                let bi = b as usize;
                if cv[bi] < v || (cv[bi] == v && ci[bi] < ix) {
                    cv[bi + 1] = cv[bi];
                    ci[bi + 1] = ci[bi];
                    b -= 1;
                } else {
                    break;
                }
            }
            let at = (b + 1) as usize;
            cv[at] = v;
            ci[at] = ix;
        }
        let mut accepted: Vec<usize> = Vec::new();
        for k in 0..cv.len() {
            if accepted.len() >= max_nodes {
                break;
            }
            let idx = ci[k];
            let mut ok = true;
            for &prev_idx in &accepted {
                let r0 = idx.min(prev_idx) + 1;
                let r1 = idx.max(prev_idx);
                let between = if r1 > r0 {
                    let mut b = vol_bins[r0];
                    for j in (r0 + 1)..r1 {
                        if vol_bins[j] < b {
                            b = vol_bins[j];
                        }
                    }
                    b
                } else {
                    f64::INFINITY
                };
                let smaller = cv[k].min(vol_bins[prev_idx]);
                if between >= smaller * 0.5 {
                    ok = false;
                    break;
                }
            }
            if ok {
                accepted.push(idx);
            }
        }
        for (k, &idx) in accepted.iter().enumerate() {
            hvn[k] = lo + (idx as f64 + 0.5) * bin_size;
        }

        if enable_lvn {
            let lthreshold = max_vol * lvn_thr / 100.0;
            let mut cv: Vec<f64> = Vec::new();
            let mut ci: Vec<usize> = Vec::new();
            for j in 1..num_bins.saturating_sub(1) {
                if vol_bins[j] > lthreshold {
                    continue;
                }
                if vol_bins[j] < vol_bins[j - 1] && vol_bins[j] < vol_bins[j + 1] {
                    cv.push(vol_bins[j]);
                    ci.push(j);
                }
            }
            for a in 1..cv.len() {
                let v = cv[a];
                let ix = ci[a];
                let mut b = a as i64 - 1;
                while b >= 0 {
                    let bi = b as usize;
                    if cv[bi] > v || (cv[bi] == v && ci[bi] > ix) {
                        cv[bi + 1] = cv[bi];
                        ci[bi + 1] = ci[bi];
                        b -= 1;
                    } else {
                        break;
                    }
                }
                let at = (b + 1) as usize;
                cv[at] = v;
                ci[at] = ix;
            }
            for k in 0..cv.len().min(max_nodes) {
                lvn[k] = lo + (ci[k] as f64 + 0.5) * bin_size;
            }
        }
    }

    let mut bull_idx = 0usize;
    for j in 1..num_bins {
        if bull_bins[j] > bull_bins[bull_idx] {
            bull_idx = j;
        }
    }
    let mut bear_idx = 0usize;
    for j in 1..num_bins {
        if bear_bins[j] > bear_bins[bear_idx] {
            bear_idx = j;
        }
    }
    let bull_poc = if bull_bins[bull_idx] > 0.0 {
        lo + (bull_idx as f64 + 0.5) * bin_size
    } else {
        0.0
    };
    let bear_poc = if bear_bins[bear_idx] > 0.0 {
        lo + (bear_idx as f64 + 0.5) * bin_size
    } else {
        0.0
    };

    let mut ib_hi = 0.0f64;
    let mut ib_lo = 0.0f64;
    let mut ib_any = false;
    let ib_end = start_time + ib_seconds as f64;
    for i in start..end {
        let clk = clock[i] as f64;
        if start_time <= clk && clk < ib_end {
            if !ib_any || h[i] > ib_hi {
                ib_hi = h[i];
            }
            if !ib_any || l[i] < ib_lo {
                ib_lo = l[i];
            }
            ib_any = true;
        }
    }

    out[0] = poc;
    out[1] = vah;
    out[2] = val;
    out[3] = if ib_hi > ib_lo { ib_hi } else { 0.0 };
    out[4] = if ib_hi > ib_lo { ib_lo } else { 0.0 };
    out[5] = hvn[0];
    out[6] = hvn[1];
    out[7] = hvn[2];
    out[8] = hvn[3];
    out[9] = hvn[4];
    out[10] = lvn[0];
    out[11] = lvn[1];
    out[12] = lvn[2];
    out[13] = lvn[3];
    out[14] = lvn[4];
    out[15] = poc;
    out[16] = vah;
    out[17] = val;
    out[18] = bull_poc;
    out[19] = bear_poc;
    out[20] = total;
    out[21] = bull_total;
    out[22] = bear_total;
    out[23] = bull_total - bear_total;
    out[26] = span;
    out[27] = if span > 0.0 { (hi - poc) / span * 100.0 } else { 0.0 };
    out[28] = if span > 0.0 { (poc - lo) / span * 100.0 } else { 0.0 };
    out[31] = 1.0;
    out
}

#[allow(clippy::too_many_arguments)]
fn fill_profile(
    ts: &[i64], s: &Series, groups: &[(usize, usize)],
    rows: i64, bin_mode: i64, ticks_per_bin: i64, tick: f64,
    va_pct: f64, hvn_count: i64, hvn_thr: f64, lvn_thr: f64, enable_lvn: bool,
    ib_default: i64, ib_minutes: i64,
) -> Vec<Vec<f64>> {
    let n = ts.len();
    let mut out = vec![vec![0.0f64; n]; PROFILE_KEYS];
    let ib_seconds = if ib_minutes > 0 { ib_minutes * 60 } else { ib_default };
    let mut prev_poc = 0.0f64;
    let mut prev_mid = 0.0f64;
    let mut blocks: Vec<Option<[f64; 32]>> = Vec::with_capacity(groups.len());
    for &(a, b) in groups {
        let start_time = ts[a] as f64;
        let end_time = ts[b - 1] as f64 + 1.0;
        let mut block = profile_block(
            s.high, s.low, s.open, s.close, s.volume, ts, a, b,
            rows, bin_mode, ticks_per_bin, tick, va_pct, hvn_count,
            hvn_thr, lvn_thr, enable_lvn, start_time, end_time, ib_seconds,
        );
        let valid = block[31] >= 0.5;
        if valid {
            let poc = block[0];
            let mid = (block[1] + block[2]) / 2.0;
            block[24] = if prev_poc != 0.0 { poc - prev_poc } else { 0.0 };
            block[25] = if prev_mid != 0.0 { mid - prev_mid } else { 0.0 };
            prev_poc = poc;
            prev_mid = mid;
        }
        blocks.push(if valid { Some(block) } else { None });
    }
    for g in 1..groups.len() {
        let Some(block) = blocks[g - 1] else { continue };
        let start = groups[g].0;
        let stop = if g + 1 < groups.len() { groups[g + 1].0 } else { n };
        for key in 0..PROFILE_KEYS {
            let v = block[key];
            for slot in out[key][start..stop].iter_mut() {
                *slot = v;
            }
        }
    }
    out
}

// ----------------------------------------------------------------- TPO block
fn tpo_shape(counts: &[i64], low_bin: i64, high_bin: i64, poc_idx: i64) -> i64 {
    if low_bin < 0 || high_bin <= low_bin {
        return 5;
    }
    let active = high_bin - low_bin + 1;
    if active < 3 {
        return 5;
    }
    let rel = (poc_idx - low_bin) as f64 / (active - 1) as f64;
    let third_low = low_bin + active / 4;
    let third_high = high_bin - active / 4;

    let valley_folds = |v_start: i64, v_end: i64| -> bool {
        let mut below = 0i64;
        for j in low_bin..v_start {
            below += counts[j as usize];
        }
        let mut above = 0i64;
        for j in (v_end + 1)..=high_bin {
            above += counts[j as usize];
        }
        below >= 3 && above >= 3
    };

    let mut in_valley = false;
    let mut v_start = -1i64;
    let mut v_end = -1i64;
    let mut b = third_low;
    while b <= third_high {
        if counts[b as usize] <= 1 {
            if !in_valley {
                v_start = b;
                in_valley = true;
            }
            v_end = b;
        } else {
            if in_valley && v_end - v_start + 1 >= 2 && valley_folds(v_start, v_end) {
                return 4;
            }
            in_valley = false;
        }
        b += 1;
    }
    if in_valley && v_end - v_start + 1 >= 2 && valley_folds(v_start, v_end) {
        return 4;
    }

    let third = active / 3;
    if rel > 0.66 && third > 0 {
        let mut bottom = 0i64;
        for j in low_bin..(low_bin + third) {
            bottom += counts[j as usize];
        }
        let mut top = 0i64;
        for j in (high_bin - third + 1)..=high_bin {
            top += counts[j as usize];
        }
        let bf = bottom as f64 / third as f64;
        let tf = top as f64 / third as f64;
        if tf > bf * 1.5 {
            return 1;
        }
    }
    if rel < 0.33 && third > 0 {
        let mut bottom = 0i64;
        for j in low_bin..(low_bin + third) {
            bottom += counts[j as usize];
        }
        let mut top = 0i64;
        for j in (high_bin - third + 1)..=high_bin {
            top += counts[j as usize];
        }
        let bf = bottom as f64 / third as f64;
        let tf = top as f64 / third as f64;
        if bf > tf * 1.5 {
            return 2;
        }
    }
    if (0.33..=0.66).contains(&rel) {
        let mid = low_bin + active / 2;
        let mut bottom = 0i64;
        for j in low_bin..mid {
            bottom += counts[j as usize];
        }
        let mut top = 0i64;
        for j in mid..=high_bin {
            top += counts[j as usize];
        }
        let hi = bottom.max(top).max(1) as f64;
        let ratio = bottom.min(top) as f64 / hi;
        if ratio > 0.6 {
            return 3;
        }
    }
    5
}

#[allow(clippy::too_many_arguments)]
fn tpo_block(
    h: &[f64], l: &[f64], clock: &[i64], start: usize, end: usize,
    rows: i64, bin_mode: i64, ticks_per_bin: i64, tick: f64,
    va_pct: f64, bracket_secs: i64, start_time: f64, end_time: f64,
    ib_seconds: i64,
) -> [f64; 16] {
    let mut out = [0.0f64; 16];
    let nb = end - start;
    if nb < 2 {
        return out;
    }
    let mut hi = f64::NEG_INFINITY;
    let mut lo = f64::INFINITY;
    for i in start..end {
        if h[i] > hi {
            hi = h[i];
        }
        if l[i] < lo {
            lo = l[i];
        }
    }
    if !(hi > lo) {
        return out;
    }
    let span = hi - lo;
    let (num_bins, bin_size): (usize, f64);
    if bin_mode == 2 {
        let bs = ticks_per_bin.max(1) as f64 * tick;
        let nbins = (span / bs).ceil() as i64;
        num_bins = nbins.clamp(1, 1000) as usize;
        bin_size = bs;
    } else {
        num_bins = rows.clamp(10, 500) as usize;
        bin_size = span / num_bins as f64;
    }

    let step = bracket_secs.max(1);
    let mut masks = vec![0u64; num_bins];
    for k in 0..nb {
        let i = start + k;
        let bar_time = clock[i];
        let bar_end_raw = if k + 1 < nb {
            clock[start + k + 1]
        } else {
            end_time as i64
        };
        let bar_end = (bar_end_raw as f64).min(end_time);
        let bar_time_f = bar_time as f64;
        let first = (((bar_time_f - start_time) / step as f64).floor() as i64).clamp(0, 61);
        let last_src = if bar_end - 1.0 > bar_time_f { bar_end - 1.0 } else { bar_time_f };
        let last = (((last_src - start_time) / step as f64).floor() as i64).clamp(0, 61);
        let mut bits = 0u64;
        for bk in first..=last {
            bits |= 1u64 << (bk as u32);
        }
        let mut lo_bin = (((l[i] - lo) / bin_size) as i64).clamp(0, num_bins as i64 - 1) as usize;
        let mut hi_bin = (((h[i] - lo) / bin_size) as i64).clamp(0, num_bins as i64 - 1) as usize;
        if hi_bin < lo_bin {
            std::mem::swap(&mut lo_bin, &mut hi_bin);
        }
        for b in lo_bin..=hi_bin {
            masks[b] |= bits;
        }
    }

    let mut counts = vec![0i64; num_bins];
    let mut total = 0i64;
    for j in 0..num_bins {
        let cnt = masks[j].count_ones() as i64;
        counts[j] = cnt;
        total += cnt;
    }
    let mut low_bin = -1i64;
    let mut high_bin = -1i64;
    for j in 0..num_bins {
        if counts[j] > 0 {
            if low_bin < 0 {
                low_bin = j as i64;
            }
            high_bin = j as i64;
        }
    }
    if total <= 0 || low_bin < 0 {
        return out;
    }
    let mut single = 0i64;
    for j in low_bin..=high_bin {
        if counts[j as usize] == 1 {
            single += 1;
        }
    }
    let mut poc_idx = 0usize;
    for j in 1..num_bins {
        if counts[j] > counts[poc_idx] {
            poc_idx = j;
        }
    }
    let poc = lo + (poc_idx as f64 + 0.5) * bin_size;

    let target = total as f64 * va_pct / 100.0;
    let mut acc = counts[poc_idx] as f64;
    let mut upper = poc_idx;
    let mut lower = poc_idx;
    while acc < target {
        let can_up = upper + 1 < num_bins;
        let can_down = lower > 0;
        if !can_up && !can_down {
            break;
        }
        let above = if can_up { counts[upper + 1] } else { -1 };
        let below = if can_down { counts[lower - 1] } else { -1 };
        if above >= below {
            upper += 1;
            acc += counts[upper] as f64;
        } else {
            lower -= 1;
            acc += counts[lower] as f64;
        }
    }

    let shape = tpo_shape(&counts, low_bin, high_bin, poc_idx as i64);
    let mut ledge_up = 0.0f64;
    let mut ledge_down = 0.0f64;
    if high_bin > low_bin {
        let active_bins = high_bin - low_bin + 1;
        let mid_bin = low_bin + active_bins / 2;
        let mut up_len = 0i64;
        let mut down_len = 0i64;
        let mut up_bin = -1i64;
        let mut down_bin = -1i64;
        let mut run_start = low_bin;
        for j in (low_bin + 1)..=high_bin {
            let cj = counts[j as usize];
            let cs = counts[run_start as usize];
            if cj == cs && cj > 0 {
                let run_len = j - run_start + 1;
                if j >= mid_bin && run_len > up_len && run_len >= 3 {
                    up_len = run_len;
                    up_bin = j;
                }
                if run_start <= mid_bin && run_len > down_len && run_len >= 3 {
                    down_len = run_len;
                    down_bin = run_start;
                }
            } else {
                run_start = j;
            }
        }
        if up_bin >= 0 {
            ledge_up = lo + (up_bin as f64 + 0.5) * bin_size;
        }
        if down_bin >= 0 {
            ledge_down = lo + (down_bin as f64 + 0.5) * bin_size;
        }
    }

    let mut buy = 0i64;
    for j in low_bin..=high_bin {
        if counts[j as usize] == 1 {
            buy += 1;
        } else {
            break;
        }
    }
    let mut sell = 0i64;
    let mut j = high_bin;
    while j >= low_bin {
        if counts[j as usize] == 1 {
            sell += 1;
        } else {
            break;
        }
        j -= 1;
    }

    let mut ibh = 0.0f64;
    let mut ibl = 0.0f64;
    let mut ib_hi = 0.0f64;
    let mut ib_lo = 0.0f64;
    let mut ib_count = 0i64;
    let ib_end = start_time + ib_seconds as f64;
    for i in start..end {
        let clk = clock[i] as f64;
        if start_time <= clk && clk < ib_end {
            if ib_count == 0 || h[i] > ib_hi {
                ib_hi = h[i];
            }
            if ib_count == 0 || l[i] < ib_lo {
                ib_lo = l[i];
            }
            ib_count += 1;
        }
    }
    if ib_count > 1 && ib_hi > ib_lo {
        ibh = ib_hi;
        ibl = ib_lo;
    }

    out[0] = poc;
    out[1] = lo + (upper + 1) as f64 * bin_size;
    out[2] = lo + lower as f64 * bin_size;
    out[3] = if counts[high_bin as usize] >= 2 { 1.0 } else { 0.0 };
    out[4] = if counts[low_bin as usize] >= 2 { 1.0 } else { 0.0 };
    out[5] = if counts[high_bin as usize] == 1 { 1.0 } else { 0.0 };
    out[6] = if counts[low_bin as usize] == 1 { 1.0 } else { 0.0 };
    out[7] = single as f64;
    out[8] = buy as f64;
    out[9] = sell as f64;
    out[10] = shape as f64;
    out[11] = ledge_up;
    out[12] = ledge_down;
    out[13] = ibh;
    out[14] = ibl;
    out[15] = 1.0;
    out
}

// -------------------------------------------------------------- public ports
pub fn compute(id: &str, args: &[f64], s: &Series, ts: &[i64]) -> Option<Vec<Vec<f64>>> {
    match id {
        "SqVolumeProfile" => Some(volume_profile(args, s, ts)),
        "SqVolumeProfileCustomHours" => Some(volume_profile_custom_hours(args, s, ts)),
        "SqVolumeProfileMultiSession" => Some(volume_profile_multi_session(args, s, ts)),
        "SqTPOProfile" => Some(tpo_profile(args, s, ts)),
        _ => None,
    }
}

fn volume_profile(args: &[f64], s: &Series, ts: &[i64]) -> Vec<Vec<f64>> {
    let session_type = argi(args, 0, 1);
    let rows = argi(args, 1, 150);
    let bin_mode = argi(args, 2, 2);
    let ticks = argi(args, 3, 3);
    let va_pct = argf(args, 4, 70.0);
    let hvn_count = argi(args, 5, 5);
    let hvn_thr = argf(args, 6, 20.0);
    let lvn_thr = argf(args, 7, 40.0);
    let enable_lvn = argi(args, 8, 0) != 0;
    let ib_minutes = argi(args, 17, 0);
    let tick = tick_size(s, argf(args, 18, 0.0));
    let kind = match session_type {
        2 => 2,
        3 => 3,
        4 => 4,
        _ => 1,
    };
    let groups = period_groups(ts, kind);
    let ib_default = match kind {
        1 => 3600,
        2 => 43200,
        3 => 86400,
        4 => 6 * 86400,
        _ => 3600,
    };
    fill_profile(
        ts, s, &groups, rows, bin_mode, ticks, tick, va_pct, hvn_count,
        hvn_thr, lvn_thr, enable_lvn, ib_default, ib_minutes,
    )
}

fn volume_profile_custom_hours(args: &[f64], s: &Series, ts: &[i64]) -> Vec<Vec<f64>> {
    let start_min = argi(args, 0, 8) * 60 + argi(args, 1, 0);
    let end_min = argi(args, 2, 16) * 60 + argi(args, 3, 0);
    let groups = hour_groups(ts, start_min, end_min);
    let rows = argi(args, 5, 150);
    let bin_mode = argi(args, 6, 2);
    let ticks = argi(args, 7, 3);
    let va_pct = argf(args, 8, 70.0);
    let hvn_count = argi(args, 9, 5);
    let hvn_thr = argf(args, 10, 20.0);
    let lvn_thr = argf(args, 11, 40.0);
    let enable_lvn = argi(args, 12, 0) != 0;
    let ib_minutes = argi(args, 16, 0);
    let tick = tick_size(s, argf(args, 17, 0.0));
    fill_profile(
        ts, s, &groups, rows, bin_mode, ticks, tick, va_pct, hvn_count,
        hvn_thr, lvn_thr, enable_lvn, 3600, ib_minutes,
    )
}

fn volume_profile_multi_session(args: &[f64], s: &Series, ts: &[i64]) -> Vec<Vec<f64>> {
    let n = ts.len();
    let rows = argi(args, 21, 150);
    let bin_mode = argi(args, 22, 2);
    let ticks = argi(args, 23, 3);
    let va_pct = argf(args, 24, 70.0);
    let hvn_count = argi(args, 25, 5);
    let hvn_thr = argf(args, 26, 20.0);
    let lvn_thr = argf(args, 27, 40.0);
    let enable_lvn = argi(args, 28, 0) != 0;
    let ib_minutes = argi(args, 32, 0);
    let tick = tick_size(s, argf(args, 33, 0.0));

    let day_groups = period_groups(ts, 1);
    let mut out = fill_profile(
        ts, s, &day_groups, rows, bin_mode, ticks, tick, va_pct, hvn_count,
        hvn_thr, lvn_thr, enable_lvn, 3600, ib_minutes,
    );
    out.resize(PROFILE_KEYS + 12, vec![0.0; n]);

    let mut days: Vec<i64> = Vec::new();
    let mut day_bars: std::collections::HashMap<i64, (usize, usize)> =
        std::collections::HashMap::new();
    for (i, &t) in ts.iter().enumerate() {
        let d = t.div_euclid(DAY);
        if days.last().copied() != Some(d) {
            days.push(d);
        }
        let e = day_bars.entry(d).or_insert((i, i));
        e.1 = i;
    }

    let specs: [(i64, i64, i64, i64); 4] = [
        (argi(args, 0, 1), argi(args, 1, 7) * 60 + argi(args, 2, 0),
         argi(args, 3, 16) * 60 + argi(args, 4, 0), 0),
        (argi(args, 5, 1), argi(args, 6, 13) * 60 + argi(args, 7, 0),
         argi(args, 8, 22) * 60 + argi(args, 9, 0), 1),
        (argi(args, 10, 0), argi(args, 11, 21) * 60 + argi(args, 12, 0),
         argi(args, 13, 6) * 60 + argi(args, 14, 0), 2),
        (argi(args, 15, 1), argi(args, 16, 0) * 60 + argi(args, 17, 0),
         argi(args, 18, 9) * 60 + argi(args, 19, 0), 3),
    ];
    for (enabled, smin, emin, slot) in specs {
        if enabled == 0 {
            continue;
        }
        for &day in &days {
            let start = day * DAY + smin * 60;
            let mut end = day * DAY + emin * 60;
            if emin <= smin {
                end += DAY;
            }
            let lo = lower_bound(ts, start);
            let hi = lower_bound(ts, end);
            if hi <= lo {
                continue;
            }
            let block = profile_block(
                s.high, s.low, s.open, s.close, s.volume, ts, lo, hi,
                rows, bin_mode, ticks, tick, va_pct, hvn_count,
                hvn_thr, lvn_thr, enable_lvn, start as f64, end as f64, 3600,
            );
            if block[31] < 0.5 {
                continue;
            }
            let Some(&(nf, nl)) = day_bars.get(&(day + 1)) else {
                continue;
            };
            let base = PROFILE_KEYS + slot as usize * 3;
            for (k, &v) in block[..3].iter().enumerate() {
                for i in nf..=nl {
                    out[base + k][i] = v;
                }
            }
        }
    }
    out
}

fn tpo_profile(args: &[f64], s: &Series, ts: &[i64]) -> Vec<Vec<f64>> {
    let n = ts.len();
    let kind = argi(args, 0, 2);
    let rows = argi(args, 1, 50);
    let bin_mode = argi(args, 2, 1);
    let ticks = argi(args, 3, 1);
    let va_pct = argf(args, 4, 70.0);
    let use_custom = argi(args, 5, 0) != 0;
    let tick = tick_size(s, argf(args, 18, 0.0));

    let groups;
    let bracket_secs;
    let ib_default;
    if use_custom {
        let start_min = argi(args, 6, 0) * 60 + argi(args, 7, 0);
        let end_min = argi(args, 8, 23) * 60 + argi(args, 9, 59);
        groups = hour_groups(ts, start_min, end_min);
        bracket_secs = argi(args, 14, 30) * 60;
        ib_default = 3600;
    } else {
        let gkind = match kind {
            1 => 1,
            3 => 2,
            4 => 3,
            5 => 4,
            _ => 1,
        };
        groups = period_groups(ts, gkind);
        let bmin = match kind {
            1 => argi(args, 14, 30),
            3 => argi(args, 15, 240),
            4 => argi(args, 16, 720),
            5 => argi(args, 17, 720),
            _ => argi(args, 14, 30),
        };
        bracket_secs = bmin * 60;
        ib_default = match kind {
            1 => 3600,
            3 => 43200,
            4 => 86400,
            5 => 6 * 86400,
            _ => 3600,
        };
    }

    let mut blocks: Vec<Option<[f64; 16]>> = Vec::with_capacity(groups.len());
    for &(a, b) in &groups {
        let start_time = ts[a] as f64;
        let end_time = ts[b - 1] as f64 + 1.0;
        let block = tpo_block(
            s.high, s.low, ts, a, b, rows, bin_mode, ticks, tick, va_pct,
            bracket_secs, start_time, end_time, ib_default,
        );
        blocks.push(if block[15] >= 0.5 { Some(block) } else { None });
    }
    let mut out = vec![vec![0.0f64; n]; TPO_KEYS];
    for g in 1..groups.len() {
        let Some(block) = blocks[g - 1] else { continue };
        let start = groups[g].0;
        let stop = if g + 1 < groups.len() { groups[g + 1].0 } else { n };
        for key in 0..TPO_KEYS {
            let v = block[key];
            for slot in out[key][start..stop].iter_mut() {
                *slot = v;
            }
        }
    }
    out
}
