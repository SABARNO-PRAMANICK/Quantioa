"use client";

import { Quote } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal, baseAsset } from "../TerminalProviders";
import styles from "../terminal.module.css";
import { priceOf, marketOf, ticksFor, bestBidAsk, fmtUsd, fmtUsdCompact, fmtNum, signed } from "../helpers";

function Row({ k, v, cls }) {
  return (
    <div className={styles.kvRow}>
      <span className={styles.kvKey}>{k}</span>
      <span className={`${styles.kvVal} ${cls || ""}`}>{v}</span>
    </div>
  );
}

const px = (v) => (v != null && v > 0 ? fmtUsd(v) : "—");

export default function QuoteWidget({ onClose }) {
  const { telemetry, selectedSymbol, markets } = useTerminal();
  const mkt = marketOf(markets, selectedSymbol);
  const price = priceOf(telemetry, selectedSymbol) ?? mkt?.mark;
  const ticks = ticksFor(telemetry, selectedSymbol);
  const chg = mkt?.change_24h_pct ?? null;
  const { bid, ask } = bestBidAsk(telemetry, selectedSymbol);

  const lastTick = ticks[ticks.length - 1];
  const bufferPrices = ticks.map((t) => t.price);
  const high = lastTick?.high || (bufferPrices.length ? Math.max(...bufferPrices) : null);
  const low = lastTick?.low || (bufferPrices.length ? Math.min(...bufferPrices) : null);
  const open = lastTick?.open || null;
  const ind = telemetry?.incoming_data?.indicators?.[selectedSymbol] || {};

  return (
    <WidgetFrame title={`Quote · ${baseAsset(selectedSymbol)}`} icon={Quote} badge="HYPERLIQUID" onClose={onClose}>
      <div className={styles.quoteHead}>
        <div>
          <div className={styles.quoteSym}>{baseAsset(selectedSymbol)}</div>
          <div className={`${styles.muted} ${styles.note}`}>Perpetual · USDC margined</div>
        </div>
        <div style={{ textAlign: "right" }}>
          <div className={styles.quotePrice}>{fmtUsd(price)}</div>
          <div className={`${styles.quoteChange} ${chg == null ? styles.muted : chg >= 0 ? styles.up : styles.down}`}>
            {chg == null ? "24h n/a" : `${signed(chg, 2, "%")} 24h`}
          </div>
        </div>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(2, minmax(0, 1fr))", gap: "0 12px" }}>
        <Row k="Bid" v={px(bid)} cls={styles.up} />
        <Row k="Ask" v={px(ask)} cls={styles.down} />
        <Row k="High" v={px(high)} />
        <Row k="Low" v={px(low)} />
        <Row k="Funding (1h)" v={mkt?.funding != null ? `${fmtNum(mkt.funding * 100, 4)}%` : "—"} cls={styles.purple} />
        <Row k="Spread" v={lastTick?.spread_bps != null ? `${fmtNum(lastTick.spread_bps, 2)} bps` : "—"} />
        <Row k="Open interest" v={mkt?.open_interest != null ? fmtNum(mkt.open_interest, 0) : "—"} />
        <Row k="24h volume" v={fmtUsdCompact(mkt?.day_volume_usd)} />
        <Row k="RSI(14)" v={fmtNum(ind.rsi, 1)} cls={ind.rsi > 70 ? styles.down : ind.rsi < 30 ? styles.up : styles.amber} />
        <Row k="ADX" v={fmtNum(ind.adx, 1)} cls={ind.adx >= 20 ? styles.up : styles.down} />
        <Row k="EMA9 / 21" v={`${fmtNum(ind.ema_9, 1)} / ${fmtNum(ind.ema_21, 1)}`} />
        <Row k="MACD hist" v={fmtNum(ind.macd_hist, 3)} cls={(ind.macd_hist || 0) >= 0 ? styles.up : styles.down} />
      </div>
    </WidgetFrame>
  );
}
