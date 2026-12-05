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
