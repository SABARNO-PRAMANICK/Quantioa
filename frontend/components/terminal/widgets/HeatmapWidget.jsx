"use client";

import { Grid2X2 } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal, SYMBOLS, baseAsset } from "../TerminalProviders";
import styles from "../terminal.module.css";
import { priceOf, marketOf, readerSentiment, newsSentiment, fmtUsd, fmtNum, signed } from "../helpers";

function tileStyle(chg) {
  if (chg == null) return { background: "rgba(255,255,255,0.04)" };
  const a = Math.min(0.62, 0.12 + Math.abs(chg) * 0.9);
  return {
    background:
      chg >= 0
        ? `rgba(16, 185, 129, ${a})`
        : `rgba(239, 68, 68, ${a})`,
  };
}

export default function HeatmapWidget({ onClose }) {
  const { telemetry, sentimentBySymbol, news, markets, selectedSymbol, setSelectedSymbol } = useTerminal();

  return (
    <WidgetFrame title="Heatmap" icon={Grid2X2} badge="24H / SENTIMENT" onClose={onClose}>
      <div className={styles.heatGrid}>
        {SYMBOLS.map((sym) => {
          const mkt = marketOf(markets, sym);
          const chg = mkt?.change_24h_pct ?? null;
          const sent = readerSentiment(sentimentBySymbol, sym) || newsSentiment(news, sym);
          return (
            <button
              key={sym}
              type="button"
              className={styles.heatTile}
              style={{ ...tileStyle(chg), outline: sym === selectedSymbol ? "1px solid var(--accent)" : "none" }}
              onClick={() => setSelectedSymbol(sym)}
            >
              <div className={styles.heatSym}>{baseAsset(sym)}</div>
              <div className={styles.heatVal}>{fmtUsd(priceOf(telemetry, sym) ?? mkt?.mark)}</div>
              <div className={styles.heatSub}>
                {chg == null ? "Δ —" : signed(chg, 2, "%")} · sent {sent?.score != null ? fmtNum(sent.score, 2) : "—"}
              </div>
            </button>
          );
        })}
      </div>
    </WidgetFrame>
  );
}
