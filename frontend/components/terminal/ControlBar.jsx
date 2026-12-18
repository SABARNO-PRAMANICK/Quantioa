"use client";

import { useState } from "react";
import { Play, Square } from "lucide-react";
import { useTerminal } from "./TerminalProviders";
import styles from "./terminal.module.css";
import { fmtUsd, fmtNum, signed } from "./helpers";

// Values inside the noise band render neutral instead of red/green: a ~$50 /
// 0.05% mark-to-market wobble while a position is held is not a signal.
const NOISE_USD = 50;
const NOISE_ROI = 0.05;

const pnlCls = (v, band = 0) =>
  v == null ? styles.muted : Math.abs(v) <= band ? styles.muted : v > 0 ? styles.up : styles.down;

function Macro({ label, value, cls, hint }) {
  return (
    <div className={styles.macro} title={hint}>
      <span className={styles.macroLabel}>{label}</span>
      <span className={`${styles.macroValue} ${cls || ""}`}>{value}</span>
    </div>
  );
}

/** Live-paper-trading run controls + the Super Macros scorecard strip. */
export default function ControlBar() {
  const { telemetry, actions } = useTerminal();
  const session = telemetry?.session || {};
  const p = telemetry?.performance || {};
  const gate = telemetry?.inactivity_gate || {};
  const guard = telemetry?.kill_switch || {};
  const feed = telemetry?.feed || {};
  const advisor = telemetry?.advisor || {};
  const isAdvisorMode = advisor.mode !== "AUTO";
  const pendingCount = advisor.pending_count || 0;
  const active = !!session.is_active;
  const [busy, setBusy] = useState(false);

  const run = (fn) => async () => {
    setBusy(true);
    try {
      await fn();
    } finally {
      setBusy(false);
    }
  };

  const stopLossPct = guard.max_session_loss_pct != null ? (guard.max_session_loss_pct * 100).toFixed(1) : "3.0";
  const drawdownPct = guard.max_drawdown_pct != null ? (guard.max_drawdown_pct * 100).toFixed(1) : "5.0";

  return (
    <div className={styles.controlBar}>
      <div className={styles.runGroup}>
        <button
          type="button"
          className={`${styles.runBtn} ${styles.runStart}`}
          disabled={active || busy}
          onClick={run(actions.startSession)}
          title="Start the live paper trading session"
        >
          <Play size={13} fill="currentColor" /> START LIVE PAPER TRADING
        </button>
        <button
          type="button"
          className={`${styles.runBtn} ${styles.runStop}`}
          disabled={!active || busy}
          onClick={run(actions.stopSession)}
          title="End the live paper trading session"
        >
          <Square size={13} fill="currentColor" /> END LIVE PAPER TRADING
        </button>
        <span className={`${styles.runState} ${active ? styles.runStateOn : ""}`}>
          {active ? "● RUNNING" : "○ IDLE"}
        </span>
        <span
          className={`${styles.pill} ${gate.is_entry_allowed ? styles.pillGreen : styles.pillRed}`}
          style={{ marginLeft: 4 }}
          title="Inactivity gate — blocks new entries while the market is in low-volatility chop"
        >
          {gate.is_entry_allowed ? "ENTRIES OK" : "CHOP FROZEN"}
        </span>
        <span
          className={`${styles.pill} ${guard.triggered ? styles.pillRed : styles.pillGreen}`}
          style={{ marginLeft: 4 }}
          title={`Risk guard — the kill switch flattens all positions and freezes entries at ${stopLossPct}% session loss or ${drawdownPct}% equity drawdown${guard.triggered ? ` (TRIGGERED: ${guard.reason || "limit breach"})` : ""}`}
        >
          {guard.triggered ? "KILL SWITCH" : "GUARDED"}
        </span>
        {feed.healthy === false ? (
          <span
            className={`${styles.pill} ${styles.pillRed}`}
            style={{ marginLeft: 4 }}
            title="No market-data ticks recently — the engine cannot see prices; entries are frozen automatically until the feed recovers"
          >
            FEED STALE
          </span>
        ) : null}
        <button
          type="button"
          className={`${styles.pill} ${isAdvisorMode ? styles.pillGreen : styles.pillRed}`}
          style={{ marginLeft: 4, cursor: "pointer", border: "1px solid currentColor" }}
          disabled={busy}
          onClick={run(() => actions.setAdvisorMode(isAdvisorMode ? "AUTO" : "ADVISOR"))}
          title={
            isAdvisorMode
              ? "AI Advisor Mode: NO trades are placed unless you explicitly confirm YES. Click to switch to AUTO."
              : "Auto Execution Mode: strategy signals execute automatically. Click to switch to AI Advisor Mode."
          }
        >
          {isAdvisorMode ? "ADVISOR MODE" : "AUTO EXEC"}
          {pendingCount > 0 ? ` (${pendingCount} PENDING)` : ""}
        </button>
      </div>

      <div className={styles.macroRow}>
        <Macro label="CAPITAL" value={fmtUsd(p.initial_capital, 0)} hint="Capital allocated to live paper trading (session base)" />
        <Macro label="EQUITY" value={fmtUsd(p.total_equity)} hint="Cash + unrealized P&L" />
        <Macro
          label="PROFIT"
          value={fmtUsd(p.total_pnl)}
          cls={pnlCls(p.total_pnl, NOISE_USD)}
          hint="Session mark-to-market vs the $100k base (realized + unrealized − fees). Red marks while positions are open are normal — the hard stop and the kill switch cap the damage."
        />
        <Macro
          label="ROI"
          value={p.roi_pct == null ? "—" : signed(p.roi_pct, 2, "%")}
          cls={pnlCls(p.roi_pct, NOISE_ROI)}
          hint="Return on the $100k session base, mark-to-market. Moves within ±0.05% render neutral."
        />
        <Macro label="SAFE VAULT" value={fmtUsd(p.vault_floor)} cls={styles.purple} hint="Protected inviolable floor (F_V)" />
        <Macro label="CUSHION" value={fmtUsd(p.cushion)} cls={styles.up} hint="Active CPPI cushion (C_t)" />
        <Macro label="REALIZED" value={fmtUsd(p.realized_pnl)} cls={pnlCls(p.realized_pnl, NOISE_USD)} hint="P&L from closed trades this session" />
        <Macro label="UNREALIZED" value={fmtUsd(p.unrealized_pnl)} cls={pnlCls(p.unrealized_pnl, NOISE_USD)} hint="Open-position marks — moves with the market until the position closes" />
        <Macro label="WIN RATE" value={`${fmtNum(p.win_rate, 1)}%`} />
        <Macro label="TRADES" value={`${p.wins ?? 0}W / ${p.losses ?? 0}L`} hint={`${p.trades_closed ?? 0} closed`} />
        <Macro label="PROFIT FACTOR" value={p.profit_factor == null ? "—" : fmtNum(p.profit_factor, 2)} />
        <Macro label="AVG WIN" value={fmtUsd(p.avg_win)} cls={styles.up} />
        <Macro label="AVG LOSS" value={fmtUsd(p.avg_loss)} cls={styles.down} />
        <Macro label="PEAK" value={fmtUsd(p.peak_equity)} hint="Peak equity watermark" />
        <Macro
          label="MAX DD"
          value={`${fmtNum(p.max_drawdown_pct, 2)}%`}
          cls={p.max_drawdown_pct > NOISE_ROI ? styles.down : styles.muted}
          hint={`Worst peak-to-mark drawdown this session. The kill switch arms at ${stopLossPct}% session loss / ${drawdownPct}% drawdown.`}
        />
        <Macro label="FEES" value={fmtUsd(p.total_fees_paid)} />
      </div>
    </div>
  );
}
