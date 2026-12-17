"use client";

import { Layers } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal, baseAsset } from "../TerminalProviders";
import styles from "../terminal.module.css";
import { fmtUsd, fmtNum } from "../helpers";

/** Compact live view of open paper positions. */
export default function PositionsWidget({ onClose }) {
  const { telemetry } = useTerminal();
  const positions = telemetry?.positions || [];

  return (
    <WidgetFrame title="Open Positions" icon={Layers} badge={`${positions.length}`} onClose={onClose}>
      {positions.length ? (
        <table className={styles.table}>
          <thead>
            <tr>
              <th>Sym</th>
              <th>Side</th>
              <th>Qty</th>
              <th>Entry</th>
              <th>Trail / BE</th>
              <th>uPnL</th>
            </tr>
          </thead>
          <tbody>
            {positions.map((p, i) => (
              <tr key={i}>
                <td style={{ color: "var(--text-primary)", fontWeight: 600 }}>{baseAsset(p.symbol)}</td>
                <td className={p.side === "LONG" ? styles.up : styles.down}>{p.side}</td>
                <td>{fmtNum(p.quantity, 4)}</td>
                <td>{fmtUsd(p.entry_price)}</td>
                <td className={p.breakeven_locked ? styles.up : styles.muted} title={`MFE: +${fmtNum(p.mfe_pct || 0, 2)}% · Hold: ${fmtNum(p.hold_minutes || 0, 1)}m`}>
                  {p.trailing_stop_price != null
                    ? `${p.breakeven_locked ? "BE " : ""}${fmtUsd(p.trailing_stop_price)}`
                    : `${fmtNum(p.hold_minutes || 0, 0)}m`}
                </td>
                <td className={p.unrealized_pnl >= 0 ? styles.up : styles.down}>
                  {fmtUsd(p.unrealized_pnl)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div className={`${styles.note} ${styles.muted}`}>No open paper positions.</div>
      )}
    </WidgetFrame>
  );
}
