"use client";

import { Wallet } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal } from "../TerminalProviders";
import styles from "../terminal.module.css";
import { fmtUsd, fmtNum } from "../helpers";

export default function PortfolioWidget({ onClose }) {
  const { telemetry } = useTerminal();
  const v = telemetry?.vault || {};
  const positions = telemetry?.positions || [];
  const ex = telemetry?.execution || {};

  const floorPct = v.total_equity > 0 ? Math.min(100, (v.vault_floor / v.total_equity) * 100) : 0;
  const cushionPct = v.total_equity > 0 ? Math.min(100, (v.cushion / v.total_equity) * 100) : 0;

  return (
    <WidgetFrame title="Portfolio & Vault" icon={Wallet} badge={`${positions.length} POS`} onClose={onClose}>
      <div className={styles.metricGrid} style={{ marginBottom: 10 }}>
        <div className={styles.metricCard}>
          <div className={styles.metricLabel}>Total Equity</div>
          <div className={styles.metricValue}>{fmtUsd(v.total_equity)}</div>
        </div>
        <div className={styles.metricCard}>
          <div className={styles.metricLabel}>Vault Floor (F_V)</div>
          <div className={`${styles.metricValue} ${styles.purple}`}>{fmtUsd(v.vault_floor)}</div>
        </div>
        <div className={styles.metricCard}>
          <div className={styles.metricLabel}>CPPI Cushion (C_t)</div>
          <div className={`${styles.metricValue} ${styles.up}`}>{fmtUsd(v.cushion)}</div>
        </div>
        <div className={styles.metricCard}>
          <div className={styles.metricLabel}>Active Kelly</div>
          <div className={styles.metricValue}>f* = {fmtNum((v.active_kelly || 0) * 100, 0)}%</div>
        </div>
      </div>

      <div style={{ display: "flex", height: 8, borderRadius: 4, overflow: "hidden", background: "rgba(255,255,255,0.06)", marginBottom: 12 }}>
        <div style={{ width: `${floorPct}%`, background: "#7c3aed" }} title="Protected floor" />
        <div style={{ width: `${cushionPct}%`, background: "#10b981" }} title="Active cushion" />
      </div>

      <div className={styles.kvRow}>
        <span className={styles.kvKey}>Max CPPI exposure</span>
        <span className={styles.kvVal}>{fmtUsd(v.cppi_max_exposure)}</span>
      </div>
      <div className={styles.kvRow}>
        <span className={styles.kvKey}>Resting limit orders</span>
        <span className={styles.kvVal}>{ex.resting_orders_count || 0}</span>
      </div>
      <div className={styles.kvRow}>
        <span className={styles.kvKey}>Shadow trades logged</span>
        <span className={styles.kvVal}>{ex.trades_count || 0}</span>
      </div>

      <div style={{ marginTop: 12 }}>
        {positions.length > 0 ? (
          <table className={styles.table}>
            <thead>
              <tr>
                <th>Symbol</th>
                <th>Side</th>
                <th>Qty</th>
                <th>Entry</th>
                <th>Mark</th>
                <th>uPnL</th>
              </tr>
            </thead>
            <tbody>
              {positions.map((p, i) => (
                <tr key={i}>
                  <td>{p.symbol}</td>
                  <td className={p.side === "LONG" ? styles.up : styles.down}>{p.side}</td>
                  <td>{fmtNum(p.quantity, 4)}</td>
                  <td>{fmtUsd(p.entry_price)}</td>
                  <td>{fmtUsd(p.mark_price)}</td>
                  <td className={p.unrealized_pnl >= 0 ? styles.up : styles.down}>
                    {fmtUsd(p.unrealized_pnl)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <div className={`${styles.empty} ${styles.note}`} style={{ height: "auto", padding: "12px 4px" }}>
            No open paper positions.
          </div>
        )}
      </div>
    </WidgetFrame>
  );
}
