"use client";

import { Star } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal, baseAsset } from "../TerminalProviders";
import styles from "../terminal.module.css";
import { priceOf, marketOf, readerSentiment, newsSentiment, fmtUsd, fmtNum, signed } from "../helpers";

export default function WatchlistWidget({ onClose }) {
  const { telemetry, sentimentBySymbol, news, markets, symbols, selectedSymbol, setSelectedSymbol } = useTerminal();
  const rows = symbols?.length ? symbols : ["BTC/USDC:USDC", "ETH/USDC:USDC", "SOL/USDC:USDC", "PAXG/USDC:USDC"];

  return (
    <WidgetFrame title="Watchlist" icon={Star} badge={`${rows.length}`} onClose={onClose}>
      {rows.map((sym) => {
        const mkt = marketOf(markets, sym);
        const chg = mkt?.change_24h_pct ?? null;
        const sent = readerSentiment(sentimentBySymbol, sym) || newsSentiment(news, sym);
        return (
          <div
            key={sym}
            className={`${styles.watchRow} ${sym === selectedSymbol ? styles.watchRowActive : ""}`}
            onClick={() => setSelectedSymbol(sym)}
          >
            <div className={styles.watchLeft}>
              <Star size={12} className={styles.amber} />
              <span style={{ color: "var(--text-primary)" }}>{baseAsset(sym)}</span>
            </div>
            <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
              <span>{fmtUsd(priceOf(telemetry, sym) ?? mkt?.mark)}</span>
              <span className={chg == null ? styles.muted : chg >= 0 ? styles.up : styles.down} style={{ minWidth: 56, textAlign: "right" }}>
                {chg == null ? "—" : signed(chg, 2, "%")}
              </span>
              <span className={styles.muted} style={{ minWidth: 40, textAlign: "right" }}>
                {sent?.score != null ? fmtNum(sent.score, 2) : "—"}
              </span>
            </div>
          </div>
        );
      })}
    </WidgetFrame>
  );
}
