"use client";

import { Coins } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal, baseAsset } from "../TerminalProviders";
import styles from "../terminal.module.css";
import { priceOf, marketOf, readerSentiment, newsSentiment, fmtUsd, fmtUsdCompact, fmtNum, signed } from "../helpers";

export default function CryptoTableWidget({ onClose }) {
  const { telemetry, sentimentBySymbol, news, markets, symbols, selectedSymbol, setSelectedSymbol } = useTerminal();
  const rows = symbols?.length ? symbols : ["BTC/USDC:USDC", "ETH/USDC:USDC", "SOL/USDC:USDC", "PAXG/USDC:USDC"];

  return (
    <WidgetFrame title="Crypto Markets" icon={Coins} badge="PERPS" onClose={onClose}>
      <table className={styles.table}>
        <thead>
          <tr>
            <th>Symbol</th>
            <th>Last</th>
            <th>Δ 24h</th>
            <th>24h Vol</th>
            <th>Sentiment</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((sym) => {
            const mkt = marketOf(markets, sym);
            const price = priceOf(telemetry, sym) ?? mkt?.mark;
            const chg = mkt?.change_24h_pct ?? null;
            const vol = mkt?.day_volume_usd ?? null;
            const sent = readerSentiment(sentimentBySymbol, sym) || newsSentiment(news, sym);
            const score = sent?.score;
            return (
              <tr
                key={sym}
                onClick={() => setSelectedSymbol(sym)}
                style={{ cursor: "pointer" }}
                className={sym === selectedSymbol ? styles.watchRowActive : ""}
              >
                <td style={{ color: "var(--text-primary)", fontWeight: 600 }}>{baseAsset(sym)}</td>
                <td>{fmtUsd(price)}</td>
                <td className={chg == null ? styles.muted : chg >= 0 ? styles.up : styles.down}>
                  {chg == null ? "—" : signed(chg, 2, "%")}
                </td>
                <td>{fmtUsdCompact(vol)}</td>
                <td className={score == null ? styles.muted : score >= 0 ? styles.up : styles.down}>
                  {score == null ? "—" : fmtNum(score, 2)}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </WidgetFrame>
  );
}
