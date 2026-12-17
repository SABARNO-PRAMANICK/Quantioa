"use client";

import { useState } from "react";
import { BarChart3, Zap } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal, baseAsset } from "../TerminalProviders";
import styles from "../terminal.module.css";
import { fmtUsd, fmtNum } from "../helpers";

export default function ExecutionBookWidget({ onClose }) {
  const { telemetry, selectedSymbol, actions } = useTerminal();
  const active = !!telemetry?.session?.is_active;
  const [side, setSide] = useState("BUY");
  const [amount, setAmount] = useState(2500);
  const [busy, setBusy] = useState(false);

  const book = telemetry?.incoming_data?.order_books?.[selectedSymbol];
  const bids = book?.bids || [];
  const asks = book?.asks || [];
  const maxBid = Math.max(1, ...bids.map((b) => b.size || 0));
  const maxAsk = Math.max(1, ...asks.map((a) => a.size || 0));
  const bestBid = bids[0]?.price;
  const bestAsk = asks[0]?.price;
  const midPx = bestBid && bestAsk ? (bestBid + bestAsk) / 2 : null;
  const spreadBps = midPx ? (((bestAsk - bestBid) / midPx) * 10000) : null;

  const submit = async () => {
    if (!amount || amount <= 0) return;
    setBusy(true);
    try {
      await actions.manualOrder({ symbol: selectedSymbol, side, amount_usd: amount });
    } finally {
      setBusy(false);
    }
  };

  return (
    <WidgetFrame
      title={`Book & Execution · ${baseAsset(selectedSymbol)}`}
      icon={BarChart3}
      badge={spreadBps != null ? `SPREAD ${fmtNum(spreadBps, 2)} bps` : "L2 DEPTH"}
      onClose={onClose}
    >
      <div className={styles.bookWrap}>
        <div className={styles.bookGrid}>
          <div className={styles.bookCol}>
            <div className={`${styles.bookColTitle} ${styles.up}`}>Bids</div>
            {bids.length ? (
              bids.slice(0, 8).map((b, i) => (
                <div key={i} className={styles.bookRow}>
                  <div className={`${styles.bookBar} ${styles.bookBarBid}`} style={{ width: `${((b.size || 0) / maxBid) * 100}%` }} />
                  <span className={styles.up}>{fmtNum(b.price, 2)}</span>
                  <span className={styles.muted}>{fmtNum(b.size, 3)}</span>
                </div>
              ))
            ) : (
              <div className={`${styles.note} ${styles.muted}`}>awaiting depth…</div>
            )}
          </div>
          <div className={styles.bookCol}>
            <div className={`${styles.bookColTitle} ${styles.down}`}>Asks</div>
            {asks.length ? (
              asks.slice(0, 8).map((a, i) => (
                <div key={i} className={styles.bookRow}>
                  <div className={`${styles.bookBar} ${styles.bookBarAsk}`} style={{ width: `${((a.size || 0) / maxAsk) * 100}%` }} />
                  <span className={styles.down}>{fmtNum(a.price, 2)}</span>
                  <span className={styles.muted}>{fmtNum(a.size, 3)}</span>
                </div>
              ))
            ) : (
              <div className={`${styles.note} ${styles.muted}`}>awaiting depth…</div>
            )}
          </div>
        </div>

        <div className={styles.ticket}>
          <div className={styles.ticketTitle}>
            <Zap size={13} /> Simulated Paper Order
          </div>
          <div className={styles.sideToggle}>
            <button
              type="button"
              className={`${styles.sideBuy} ${side === "BUY" ? styles.sideBuyActive : ""}`}
              onClick={() => setSide("BUY")}
            >
              LONG / BUY
            </button>
            <button
              type="button"
              className={`${styles.sideSell} ${side === "SELL" ? styles.sideSellActive : ""}`}
              onClick={() => setSide("SELL")}
            >
              SHORT / SELL
            </button>
          </div>
          <div className={styles.ticketInputRow}>
            <input
              type="number"
              className={styles.amountInput}
              min="100"
              step="100"
              value={amount}
              onChange={(e) => setAmount(Number(e.target.value))}
              placeholder="Notional (USD)"
            />
          </div>
          <div className={styles.presetRow}>
            {[500, 1000, 2500, 5000].map((a) => (
              <button key={a} type="button" className={styles.presetBtn} onClick={() => setAmount(a)}>
                ${a.toLocaleString()}
              </button>
            ))}
          </div>
          <button
            type="button"
            disabled={busy || !active}
            className={`${styles.submitBtn} ${side === "BUY" ? styles.submitBuy : styles.submitSell}`}
            onClick={submit}
            title={active ? undefined : "Start the live paper session first"}
          >
            {busy
              ? "Matching against L2 depth…"
              : active
                ? `EXECUTE ${side} ${baseAsset(selectedSymbol)} · ${fmtUsd(amount, 0)}`
                : "START SESSION TO TRADE"}
          </button>
        </div>
      </div>
    </WidgetFrame>
  );
}
