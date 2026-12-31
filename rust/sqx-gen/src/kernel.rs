//! Port of `sqx.engine._simulate` (the numba `nogil` kernel), branch for branch.
//!
//! Reason codes, exit order and commission handling are kept literally:
//! forced exit 6/8, max bars 7, random close 10, indicator exit 4, opposite
//! reversal 5, stop 1, take profit 2, trailing 3, end of data 9.
//!
//! Distances are evaluated per M1 bar through `Dist`; spreads come from the
//! snapshot's per-bar `m1_spread` array (the data's own Spread column) the
//! same way the Python engine uses it: the spread is paid on the ask side only.

pub struct Trade {
    pub entry_i: i64,
    pub exit_i: i64,
    pub side: i64,
    pub entry_px: f64,
    pub exit_px: f64,
    pub pnl: f64,
    pub reason: i64,
}

/// A stop/target/trailing distance, evaluated per M1 bar.
pub enum Dist<'a> {
    /// Policy disabled.
    Zero,
    /// Fixed pips converted to price.
    Fixed(f64),
    /// ATR (% of close, per timeframe bar) times a multiplier, mapped to M1.
    Mapped {
        tf: &'a [f64],
        prev: &'a [i64],
        mult: f64,
    },
}

impl Dist<'_> {
    #[inline(always)]
    pub fn is_zero(&self) -> bool {
        matches!(self, Dist::Zero)
    }

    #[inline(always)]
    pub fn at(&self, i: usize) -> f64 {
        match self {
            Dist::Zero => 0.0,
            Dist::Fixed(v) => *v,
            Dist::Mapped { tf, prev, mult } => {
                let v = tf[prev[i] as usize] * *mult;
                if v.is_finite() {
                    v
                } else {
                    0.0
                }
            }
        }
    }
}

/// A pending-order distance, evaluated per M1 bar.
pub enum OrderDist<'a> {
    Const(f64),
    Mapped {
        tf: &'a [f64],
        prev: &'a [i64],
        mult: f64,
    },
}

impl OrderDist<'_> {
    #[inline(always)]
    pub fn at(&self, i: usize) -> f64 {
        match self {
            OrderDist::Const(v) => *v,
            OrderDist::Mapped { tf, prev, mult } => {
                let v = tf[prev[i] as usize] * *mult;
                if v.is_finite() {
                    v
                } else {
                    0.0
                }
            }
        }
    }
}

#[inline(always)]
fn flag(mask: &[u8], i: usize) -> bool {
    !mask.is_empty() && mask[i] != 0
}

pub struct Sim<'a> {
    pub op: &'a [f64],
    pub hi: &'a [f64],
    pub lo: &'a [f64],
    pub cl: &'a [f64],
    pub day_id: &'a [i64],
    pub n_days: usize,
    pub entry_long: &'a [u8],
    pub entry_short: &'a [u8],
    pub exit_long: &'a [u8],
    pub exit_short: &'a [u8],
    pub entry_ok: &'a [u8],
    /// 1 while the symbol's trading session is open (exits blocked otherwise).
    pub trade_ok: &'a [u8],
    pub force_close: &'a [u8],
    pub split_idx: usize,
    pub sl: Dist<'a>,
    pub tp: Dist<'a>,
    pub trail: Dist<'a>,
    pub lots: f64,
    /// 0 fixed_lot, 1 risk_percent, 2 lot_per_10k, 3 fixed_risk.
    pub sizing_mode: i64,
    pub sizing_value: f64,
    pub leverage: f64,
    pub contract: f64,
    pub pip: f64,
    /// Per-bar spread in price units, paid on buys (ask = bid + spread).
    pub spread: &'a [f64],
    pub slippage: f64,
    pub commission: f64,
    /// Overnight swap: per-lot charge and the per-bar rollover factor (0/1/3).
    pub swap_long: f64,
    pub swap_short: f64,
    pub swap_factor: &'a [u8],
    pub opposite_reverse: i64,
    pub max_bars: i64,
    pub cooldown_bars: i64,
    pub balance: f64,
    pub skip_entry: &'a [u8],
    pub skip_exit: &'a [u8],
    pub random_close: &'a [u8],
    pub order_types: &'a [i64],
    pub order_dists: &'a [OrderDist<'a>],
    pub order_expiry: i64,
    /// 1 when P/L must be converted through the exit price (account held in
    /// the quote currency, e.g. USDJPY on a USD account), 0 for a direct quote.
    pub inverse: i64,
    /// Stop the forward pass after this many M1 bars (0 = all of them).
    pub stop_at: usize,
    /// Bars on which an entry can fire, ascending.  Empty means "visit every
    /// bar"; a populated list lets the loop jump over stretches where the
    /// strategy is flat and nothing can happen.
    pub events: &'a [u32],
}

impl Sim<'_> {
    #[inline(always)]
    fn pnl(&self, diff: f64, px: f64, lots: f64) -> f64 {
        let gross = diff * self.contract * lots;
        if self.inverse == 1 {
            gross / px
        } else {
            gross
        }
    }

    #[inline(always)]
    fn spread_at(&self, i: usize) -> f64 {
        if self.spread.len() > i {
            self.spread[i]
        } else {
            0.0
        }
    }
}

pub struct SimOut {
    pub final_eq: f64,
    pub maxdd: f64,
    pub trades: Vec<Trade>,
    pub daily_eq: Vec<f64>,
}

#[inline(always)]
fn close_price(
    s: &Sim,
    i: usize,
    pos: i64,
    raw: f64,
) -> f64 {
    if pos == 1 {
        raw - s.slippage
    } else {
        raw + s.spread_at(i) + s.slippage
    }
}

pub fn simulate(s: &Sim) -> SimOut {
    let n = if s.stop_at > 0 && s.stop_at < s.cl.len() {
        s.stop_at
    } else {
        s.cl.len()
    };
    let n_days = s.n_days;
    let mut eq = s.balance;
    let mut peak = s.balance;
    let mut maxdd = 0.0f64;
    let mut pos: i64 = 0;
    let mut entry_px = 0.0f64;
    let mut entry_i: usize = 0;
    let mut lots_cur = 0.0f64;
    let mut sl = 0.0f64;
    let mut tp = 0.0f64;
    let mut trail = 0.0f64;
    let mut cooldown_until: i64 = -1;
    let mut swap_acc = 0.0f64;
    let mut pending_exit: i64 = 0;
    let mut daily_eq = vec![s.balance; n_days];
    let mut trades: Vec<Trade> = Vec::with_capacity(1024);
    let n_orders = s.order_types.len();
    let mut pending_side = vec![0i64; n_orders];
    let mut pending_px = vec![0.0f64; n_orders];
    let mut pending_until = vec![0i64; n_orders];
    let mut has_pending = false;
    let m = 0usize; // placeholder to keep unchanged branches readable

    let mut i = 0usize;
    let mut ei = 0usize;
    while i < n {
        // Flat, no pending order: the kernel jumps to the next bar that can
        // enter and fills the daily equity the skipped bars would have written.
        if pos == 0 && !has_pending && !s.events.is_empty() {
            while ei < s.events.len() && (s.events[ei] as usize) < i {
                ei += 1;
            }
            let next = if ei < s.events.len() { s.events[ei] as usize } else { n };
            if next > i {
                if eq > peak {
                    peak = eq;
                }
                let dd = if peak > 0.0 { (peak - eq) / peak } else { 0.0 };
                if dd > maxdd {
                    maxdd = dd;
                }
                let last = next.min(n) - 1;
                let d0 = s.day_id[i] as usize;
                let d1 = (s.day_id[last] as usize).min(n_days.saturating_sub(1));
                for d in d0..=d1 {
                    daily_eq[d] = eq;
                }
                i = next;
                continue;
            }
        }
        let _ = m;

        // overnight swap charge on the first bar of a new trading day
        if pos != 0 && flag(s.swap_factor, i) && i > entry_i {
            let sw = (if pos == 1 { s.swap_long } else { s.swap_short })
                * s.swap_factor[i] as f64
                * lots_cur;
            eq += sw;
            swap_acc += sw;
        }

        // First tick of the bar: fill an exit blocked by a closed session,
        // otherwise let a broker-side stop or target touched by the open tick
        // execute before the EA handles the new bar's signal exits.
        let mut early_reason = 0i64;
        let mut early_px = 0.0f64;
        let tok = flag(s.trade_ok, i);
        if pos != 0 && pending_exit != 0 && tok {
            early_reason = pending_exit;
            early_px = close_price(s, i, pos, s.op[i]);
        }
        if early_reason == 0 && pos != 0 && tok {
            let mut stop_lvl = 0.0f64;
            let mut stop_rsn = 0i64;
            if pos == 1 {
                if !s.trail.is_zero()
                    && i > entry_i
                    && trail > 0.0
                    && (s.sl.is_zero() || trail > sl)
                {
                    stop_lvl = trail;
                    stop_rsn = 3;
                } else if !s.sl.is_zero() {
                    stop_lvl = sl;
                    stop_rsn = 1;
                }
                let px_open = s.op[i] - s.slippage;
                if stop_rsn != 0 && px_open <= stop_lvl {
                    early_px = stop_lvl;
                    early_reason = stop_rsn;
                } else if !s.tp.is_zero() && px_open >= tp {
                    early_px = tp;
                    early_reason = 2;
                }
            } else {
                if !s.trail.is_zero()
                    && i > entry_i
                    && trail > 0.0
                    && (s.sl.is_zero() || trail < sl)
                {
                    stop_lvl = trail;
                    stop_rsn = 3;
                } else if !s.sl.is_zero() {
                    stop_lvl = sl;
                    stop_rsn = 1;
                }
                let px_open = s.op[i] + s.spread_at(i) + s.slippage;
                if stop_rsn != 0 && px_open >= stop_lvl {
                    early_px = stop_lvl;
                    early_reason = stop_rsn;
                } else if !s.tp.is_zero() && px_open <= tp {
                    early_px = tp;
                    early_reason = 2;
                }
            }
        }
        if pos != 0 && early_reason != 0 {
            let exit_px = early_px;
            let pnl = s.pnl(
                if pos == 1 { exit_px - entry_px } else { entry_px - exit_px },
                exit_px,
                lots_cur,
            );
            eq += pnl - s.commission * lots_cur;
            trades.push(Trade {
                entry_i: entry_i as i64,
                exit_i: i as i64,
                side: pos,
                entry_px,
                exit_px,
                pnl: pnl - 2.0 * s.commission * lots_cur + swap_acc,
                reason: early_reason,
            });
            cooldown_until = i as i64 + s.cooldown_bars;
            pos = 0;
            pending_exit = 0;
            swap_acc = 0.0;
        }

        // forced exits at the bar open
        if pos != 0 {
            let mut reason = 0i64;
            let mut raw = 0.0f64;
            if s.force_close[i] != 0 || i == s.split_idx {
                reason = if s.force_close[i] != 0 { 6 } else { 8 };
                raw = s.op[i];
            } else if s.max_bars > 0 && (i - entry_i) as i64 >= s.max_bars {
                reason = 7;
                raw = s.op[i];
            } else if flag(s.random_close, i) && i > entry_i {
                reason = 10;
                raw = s.op[i];
            }
            if reason != 0 {
                if !tok {
                    if pending_exit == 0 {
                        pending_exit = reason;
                    }
                } else {
                    let exit_px = close_price(s, i, pos, raw);
                    let pnl = s.pnl(
                        if pos == 1 { exit_px - entry_px } else { entry_px - exit_px },
                        exit_px,
                        lots_cur,
                    );
                    eq += pnl - s.commission * lots_cur;
                    trades.push(Trade {
                        entry_i: entry_i as i64,
                        exit_i: i as i64,
                        side: pos,
                        entry_px,
                        exit_px,
                        pnl: pnl - 2.0 * s.commission * lots_cur + swap_acc,
                        reason,
                    });
                    cooldown_until = i as i64 + s.cooldown_bars;
                    pos = 0;
                    swap_acc = 0.0;
                }
            }
        }

        // indicator exit at the open
        if pos != 0 && !flag(s.skip_exit, i) {
            let hit = (pos == 1 && s.exit_long[i] != 0)
                || (pos == -1 && s.exit_short[i] != 0);
            if hit {
                if !tok {
                    pending_exit = 4;
                } else {
                    let exit_px = close_price(s, i, pos, s.op[i]);
                    let pnl = s.pnl(
                        if pos == 1 { exit_px - entry_px } else { entry_px - exit_px },
                        exit_px,
                        lots_cur,
                    );
                    eq += pnl - s.commission * lots_cur;
                    trades.push(Trade {
                        entry_i: entry_i as i64,
                        exit_i: i as i64,
                        side: pos,
                        entry_px,
                        exit_px,
                        pnl: pnl - 2.0 * s.commission * lots_cur + swap_acc,
                        reason: 4,
                    });
                    cooldown_until = i as i64 + s.cooldown_bars;
                    pos = 0;
                    swap_acc = 0.0;
                }
            }
        }

        // opposite signal reversal / close at open
        if pos != 0
            && s.opposite_reverse == 1
            && s.entry_ok[i] == 1
            && tok
            && !flag(s.skip_exit, i)
        {
            let do_rev =
                (pos == 1 && s.entry_short[i] == 1) || (pos == -1 && s.entry_long[i] == 1);
            if do_rev {
                let exit_px = close_price(s, i, pos, s.op[i]);
                let pnl = s.pnl(
                    if pos == 1 { exit_px - entry_px } else { entry_px - exit_px },
                    exit_px,
                    lots_cur,
                );
                eq += pnl - s.commission * lots_cur;
                trades.push(Trade {
                    entry_i: entry_i as i64,
                    exit_i: i as i64,
                    side: pos,
                    entry_px,
                    exit_px,
                    pnl: pnl - 2.0 * s.commission * lots_cur + swap_acc,
                    reason: 5,
                });
                cooldown_until = i as i64 - 1;
                pos = 0;
                swap_acc = 0.0;
            }
        }

        // pending limit/stop orders trigger when price reaches the level
        let mut pending_fill_side = 0i64;
        let mut pending_fill_px = 0.0f64;
        if pos == 0 && has_pending && s.entry_ok[i] == 1 && !flag(s.skip_entry, i) {
            for k in 0..n_orders {
                if pending_side[k] == 0 {
                    continue;
                }
                if pending_until[k] >= 0 && (i as i64) > pending_until[k] {
                    pending_side[k] = 0;
                    continue;
                }
                let typ = s.order_types[k];
                let px = pending_px[k];
                let mut hit = false;
                let mut fill = 0.0;
                if typ == 1 && pending_side[k] == 1 && s.lo[i] <= px {
                    fill = s.op[i].min(px);
                    hit = true;
                } else if typ == 1 && pending_side[k] == -1 && s.hi[i] >= px {
                    fill = s.op[i].max(px);
                    hit = true;
                } else if typ == 2 && pending_side[k] == 1 && s.hi[i] >= px {
                    fill = s.op[i].max(px);
                    hit = true;
                } else if typ == 2 && pending_side[k] == -1 && s.lo[i] <= px {
                    fill = s.op[i].min(px);
                    hit = true;
                }
                if hit {
                    pending_fill_side = pending_side[k];
                    pending_fill_px = fill;
                    break;
                }
            }
            let mut still_pending = 0;
            for k in 0..n_orders {
                if pending_side[k] != 0 {
                    still_pending += 1;
                }
            }
            if pending_fill_side != 0 {
                for k in 0..n_orders {
                    pending_side[k] = 0;
                }
                has_pending = false;
            } else if still_pending == 0 {
                has_pending = false;
            }
        }

        // pending fills and fresh entries
        if pos == 0 && (i as i64) > cooldown_until && !flag(s.skip_entry, i) {
            let mut side = 0i64;
            let mut raw = 0.0f64;
            if pending_fill_side != 0 {
                side = pending_fill_side;
                raw = pending_fill_px;
            } else if s.entry_ok[i] == 1 {
                if s.entry_long[i] == 1 && s.entry_short[i] == 1 {
                    side = 1;
                } else if s.entry_long[i] == 1 {
                    side = 1;
                } else if s.entry_short[i] == 1 {
                    side = -1;
                }
                if side != 0 {
                    for k in 0..n_orders {
                        pending_side[k] = 0;
                    }
                    has_pending = false;
                    let mut has_market = false;
                    for k in 0..n_orders {
                        if s.order_types[k] == 0 {
                            has_market = true;
                        }
                    }
                    if has_market {
                        raw = s.op[i];
                    } else {
                        let mut placed = 0;
                        for k in 0..n_orders {
                            let d = s.order_dists[k].at(i);
                            if d <= 0.0 {
                                continue;
                            }
                            if s.order_types[k] == 1 {
                                pending_px[k] = if side == 1 { s.op[i] - d } else { s.op[i] + d };
                            } else {
                                pending_px[k] = if side == 1 { s.op[i] + d } else { s.op[i] - d };
                            }
                            pending_side[k] = side;
                            pending_until[k] = if s.order_expiry > 0 {
                                i as i64 + s.order_expiry
                            } else {
                                -1
                            };
                            placed += 1;
                        }
                        if placed > 0 {
                            has_pending = true;
                            side = 0;
                        } else {
                            raw = s.op[i];
                        }
                    }
                }
            }
            if side != 0 {
                let dist_sl = s.sl.at(i);
                let dist_tp = s.tp.at(i);
                let dist_tr = s.trail.at(i);
                if side == 1 {
                    entry_px = raw + s.spread_at(i) + s.slippage;
                    if !s.sl.is_zero() && dist_sl <= 0.0 {
                        side = 0;
                    }
                    if !s.tp.is_zero() && dist_tp <= 0.0 {
                        side = 0;
                    }
                    if !s.trail.is_zero() && dist_tr <= 0.0 {
                        side = 0;
                    }
                    if side != 0 {
                        sl = if !s.sl.is_zero() { entry_px - dist_sl } else { 0.0 };
                        tp = if !s.tp.is_zero() { entry_px + dist_tp } else { 0.0 };
                        trail = if !s.trail.is_zero() { entry_px - dist_tr } else { 0.0 };
                    }
                } else {
                    entry_px = raw - s.slippage;
                    if !s.sl.is_zero() && dist_sl <= 0.0 {
                        side = 0;
                    }
                    if !s.tp.is_zero() && dist_tp <= 0.0 {
                        side = 0;
                    }
                    if !s.trail.is_zero() && dist_tr <= 0.0 {
                        side = 0;
                    }
                    if side != 0 {
                        sl = if !s.sl.is_zero() { entry_px + dist_sl } else { 0.0 };
                        tp = if !s.tp.is_zero() { entry_px - dist_tp } else { 0.0 };
                        trail = if !s.trail.is_zero() { entry_px + dist_tr } else { 0.0 };
                    }
                }
                if side != 0 {
                    let pv = if entry_px > 0.0 {
                        s.pip * s.contract * (if s.inverse == 1 { 1.0 / entry_px } else { 1.0 })
                    } else {
                        0.0
                    };
                    let sl_pips = if s.pip > 0.0 {
                        (entry_px - sl).abs() / s.pip
                    } else {
                        0.0
                    };
                    lots_cur = match s.sizing_mode {
                        1 if !s.sl.is_zero() => {
                            let risk_money = eq * s.sizing_value / 100.0;
                            if sl_pips > 0.0 && pv > 0.0 {
                                risk_money / (sl_pips * pv)
                            } else {
                                s.lots
                            }
                        }
                        2 => {
                            if eq > 0.0 {
                                s.sizing_value * eq / 10000.0
                            } else {
                                s.lots
                            }
                        }
                        3 if !s.sl.is_zero() => {
                            if sl_pips > 0.0 && pv > 0.0 {
                                s.sizing_value / (sl_pips * pv)
                            } else {
                                s.lots
                            }
                        }
                        _ => s.lots,
                    };
                    let max_lots = if s.contract > 0.0 {
                        eq * s.leverage
                            / (s.contract
                                * entry_px
                                * (if s.inverse == 1 { 1.0 / entry_px } else { 1.0 }))
                    } else {
                        0.0
                    };
                    if lots_cur > max_lots {
                        lots_cur = max_lots;
                    }
                    if lots_cur > 0.0 {
                        pos = side;
                        entry_i = i;
                        swap_acc = 0.0;
                        pending_exit = 0;
                        eq -= s.commission * lots_cur;
                    } else {
                        pos = 0;
                    }
                }
            }
        }

        // Intrabar exits on MT5's 1 minute OHLC tick path: a bullish M1 bar
        // walks Open -> Low -> High -> Close, a bearish bar Open -> High ->
        // Low -> Close.  The trailing stop only moves after the entry bar.
        if pos != 0 && tok {
            let mut reason = 0i64;
            let mut exit_px = 0.0f64;
            let mut stop_lvl = 0.0f64;
            let mut stop_rsn = 0i64;
            if pos == 1 {
                if !s.trail.is_zero()
                    && i > entry_i
                    && trail > 0.0
                    && (s.sl.is_zero() || trail > sl)
                {
                    stop_lvl = trail;
                    stop_rsn = 3;
                } else if !s.sl.is_zero() {
                    stop_lvl = sl;
                    stop_rsn = 1;
                }
            } else if !s.trail.is_zero()
                && i > entry_i
                && trail > 0.0
                && (s.sl.is_zero() || trail < sl)
            {
                stop_lvl = trail;
                stop_rsn = 3;
            } else if !s.sl.is_zero() {
                stop_lvl = sl;
                stop_rsn = 1;
            }
            let bull = s.cl[i] >= s.op[i];
            for k in 0..4 {
                let tick = if k == 0 {
                    s.op[i]
                } else if bull {
                    match k {
                        1 => s.lo[i],
                        2 => s.hi[i],
                        _ => s.cl[i],
                    }
                } else {
                    match k {
                        1 => s.hi[i],
                        2 => s.lo[i],
                        _ => s.cl[i],
                    }
                };
                if pos == 1 {
                    let px = tick - s.slippage;
                    if stop_rsn != 0 && px <= stop_lvl {
                        exit_px = stop_lvl;
                        reason = stop_rsn;
                        break;
                    }
                    if !s.tp.is_zero() && px >= tp {
                        exit_px = tp;
                        reason = 2;
                        break;
                    }
                } else {
                    let px = tick + s.spread_at(i) + s.slippage;
                    if stop_rsn != 0 && px >= stop_lvl {
                        exit_px = stop_lvl;
                        reason = stop_rsn;
                        break;
                    }
                    if !s.tp.is_zero() && px <= tp {
                        exit_px = tp;
                        reason = 2;
                        break;
                    }
                }
            }
            if reason != 0 {
                let pnl = s.pnl(
                    if pos == 1 { exit_px - entry_px } else { entry_px - exit_px },
                    exit_px,
                    lots_cur,
                );
                eq += pnl - s.commission * lots_cur;
                trades.push(Trade {
                    entry_i: entry_i as i64,
                    exit_i: i as i64,
                    side: pos,
                    entry_px,
                    exit_px,
                    pnl: pnl - 2.0 * s.commission * lots_cur + swap_acc,
                    reason,
                });
                cooldown_until = i as i64 + s.cooldown_bars;
                pos = 0;
                swap_acc = 0.0;
            }
            if pos != 0 && !s.trail.is_zero() {
                let dist_tr = s.trail.at(i);
                if pos == 1 {
                    let cand = s.cl[i] - s.slippage - dist_tr;
                    if cand > trail {
                        trail = cand;
                    }
                    if trail < sl && !s.sl.is_zero() {
                        trail = sl;
                    }
                } else {
                    let cand = s.cl[i] + s.spread_at(i) + s.slippage + dist_tr;
                    if trail == 0.0 || cand < trail {
                        trail = cand;
                    }
                    if trail > sl && !s.sl.is_zero() {
                        trail = sl;
                    }
                }
            }
        }

        // mark to market
        let eq_mark = if pos == 1 {
            eq + s.pnl(s.cl[i] - entry_px, s.cl[i], lots_cur)
        } else if pos == -1 {
            let ask_close = s.cl[i] + s.spread_at(i);
            eq + s.pnl(entry_px - ask_close, ask_close, lots_cur)
        } else {
            eq
        };
        let d = s.day_id[i] as usize;
        if d < n_days {
            daily_eq[d] = eq_mark;
        }
        if eq_mark > peak {
            peak = eq_mark;
        }
        let dd = if peak > 0.0 {
            (peak - eq_mark) / peak
        } else {
            0.0
        };
        if dd > maxdd {
            maxdd = dd;
        }
        i += 1;
    }

    if pos != 0 {
        let i = n - 1;
        let exit_px = close_price(s, i, pos, s.cl[i]);
        let pnl = s.pnl(
            if pos == 1 { exit_px - entry_px } else { entry_px - exit_px },
            exit_px,
            lots_cur,
        );
        eq += pnl - s.commission * lots_cur;
        trades.push(Trade {
            entry_i: entry_i as i64,
            exit_i: i as i64,
            side: pos,
            entry_px,
            exit_px,
            pnl: pnl - 2.0 * s.commission * lots_cur + swap_acc,
            reason: 9,
        });
        let d = s.day_id[i] as usize;
        if d < n_days {
            daily_eq[d] = eq;
        }
    }

    SimOut {
        final_eq: eq,
        maxdd,
        trades,
        daily_eq,
    }
}
