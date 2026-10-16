"use client";

import { Fragment, useState } from "react";
import { ListFilter } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal, SYMBOLS, baseAsset } from "../TerminalProviders";
import styles from "../terminal.module.css";
import { priceOf, marketOf, readerSentiment, newsSentiment, fmtUsd, fmtNum, signed } from "../helpers";

const COLUMNS = [
  { key: "symbol", label: "Symbol" },
  { key: "last", label: "Last" },
  { key: "chg", label: "Δ%" },
  { key: "rsi", label: "RSI" },
  { key: "adx", label: "ADX" },
  { key: "sent", label: "Sent" },
];

export default function ScreenerWidget({ onClose }) {
  const { telemetry, sentimentBySymbol, news, markets, selectedSymbol, setSelectedSymbol } = useTerminal();
  const [sortKey, setSortKey] = useState("chg");
  const [asc, setAsc] = useState(false);

  const rows = SYMBOLS.map((sym) => {
    const ind = telemetry?.incoming_data?.indicators?.[sym] || {};
    const mkt = marketOf(markets, sym);
    const sent = readerSentiment(sentimentBySymbol, sym) || newsSentiment(news, sym);
    return {
      symbol: sym,
      label: baseAsset(sym),
      last: priceOf(telemetry, sym) ?? mkt?.mark,
      chg: mkt?.change_24h_pct ?? null,
      rsi: ind.rsi ?? null,
      adx: ind.adx ?? null,
      sent: sent?.score ?? null,
    };
  });

  const sorted = [...rows].sort((a, b) => {
    const av = a[sortKey];
    const bv = b[sortKey];
    if (av == null) return 1;
    if (bv == null) return -1;
    const cmp = typeof av === "string" ? av.localeCompare(bv) : av - bv;
    return asc ? cmp : -cmp;
  });

  const click = (key) => {
    if (key === sortKey) setAsc((s) => !s);
    else {
      setSortKey(key);
      setAsc(false);
    }
  };

  const cell = (r, key) => {
    switch (key) {
      case "symbol":
        return <td style={{ color: "var(--text-primary)", fontWeight: 600 }}>{r.label}</td>;
      case "last":
        return <td>{fmtUsd(r.last)}</td>;
      case "chg":
        return <td className={r.chg == null ? styles.muted : r.chg >= 0 ? styles.up : styles.down}>{r.chg == null ? "—" : signed(r.chg, 2, "%")}</td>;
      case "rsi":
        return <td className={r.rsi > 70 ? styles.down : r.rsi < 30 ? styles.up : ""}>{fmtNum(r.rsi, 1)}</td>;
      case "adx":
        return <td className={r.adx >= 20 ? styles.up : styles.down}>{fmtNum(r.adx, 1)}</td>;
      case "sent":
        return <td className={r.sent == null ? styles.muted : r.sent >= 0 ? styles.up : styles.down}>{r.sent == null ? "—" : fmtNum(r.sent, 2)}</td>;
      default:
        return <td />;
    }
  };

  return (
    <WidgetFrame title="Screener" icon={ListFilter} badge={`${SYMBOLS.length} RESULTS`} onClose={onClose}>
      <table className={`${styles.table} ${styles.tableSortable}`}>
        <thead>
          <tr>
            {COLUMNS.map((c) => (
              <th key={c.key} onClick={() => click(c.key)}>
                {c.label}{sortKey === c.key ? (asc ? " ▲" : " ▼") : ""}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sorted.map((r) => (
            <tr
              key={r.symbol}
              onClick={() => setSelectedSymbol(r.symbol)}
              style={{ cursor: "pointer" }}
              className={r.symbol === selectedSymbol ? styles.watchRowActive : ""}
            >
              {COLUMNS.map((c) => (
                <Fragment key={c.key}>{cell(r, c.key)}</Fragment>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </WidgetFrame>
  );
}
