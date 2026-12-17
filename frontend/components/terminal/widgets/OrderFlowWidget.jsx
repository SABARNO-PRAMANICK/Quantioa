"use client";

import { useEffect, useState } from "react";
import { Activity, Zap } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal, baseAsset } from "../TerminalProviders";
import { api } from "../../../app/lib/api";
import styles from "../terminal.module.css";
import { fmtNum, fmtUsd } from "../helpers";

function fmtAge(ts) {
  if (!ts) return "—";
  const sec = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (sec < 60) return `${sec}s ago`;
  return `${Math.floor(sec / 60)}m ago`;
}

export default function OrderFlowWidget({ onClose }) {
  const { telemetry, selectedSymbol } = useTerminal();
  const [snapshot, setSnapshot] = useState(null);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const data = await api.get(`/trading/telemetry/orderflow/${selectedSymbol}?bars=36`);
        if (alive && data) setSnapshot(data);
      } catch {
        // keep last snapshot on transient error
      }
    };
    load();
    const t = setInterval(load, 10000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [selectedSymbol]);

  const of = snapshot || telemetry?.incoming_data?.orderflow?.[selectedSymbol];

  const obi = Number(of?.obi || 0);
  const cvd1m = Number(of?.cvd_1m || 0);
  const cvd5m = Number(of?.cvd_5m_slope || 0);
  const cvd15m = Number(of?.cvd_15m_slope || 0);
  const cvdTotal = Number(of?.cvd_total || 0);
  const buyRatio = of?.buy_ratio != null ? Number(of.buy_ratio) : 0.5;
  const buyPct = Math.round(buyRatio * 100);
  const sellPct = 100 - buyPct;
  const divergence = of?.divergence || null;
  const sweeps = (of?.recent_sweeps || []).slice().reverse();
  const bars = (of?.bars || []).slice(-30);
  const maxAbsDelta = Math.max(1e-6, ...bars.map((b) => Math.abs(b.delta || 0)));

  const obiPct = Math.min(50, Math.abs(obi) * 50);

  return (
    <WidgetFrame
      title={`Order Flow · ${baseAsset(selectedSymbol)}`}
      icon={Activity}
      badge={divergence ? divergence.replace("_", " ") : "10s WINDOW"}
      onClose={onClose}
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        {/* L2 Order Book Imbalance Meter */}
        <div>
          <div className={styles.factorTop}>
            <span>L2 Order Book Imbalance (Top 5)</span>
            <span className={obi > 0.05 ? styles.up : obi < -0.05 ? styles.down : styles.muted}>
              {obi >= 0 ? "+" : ""}
              {fmtNum(obi, 2)}
            </span>
          </div>
          <div
            style={{
              position: "relative",
              height: 8,
              borderRadius: 4,
              background: "rgba(255,255,255,0.06)",
              overflow: "hidden",
              marginTop: 4,
            }}
          >
            <div
              style={{
                position: "absolute",
                left: "50%",
                top: 0,
                bottom: 0,
                width: 1,
                background: "rgba(255,255,255,0.22)",
              }}
            />
            <div
              style={{
                position: "absolute",
                top: 0,
                bottom: 0,
                left: obi >= 0 ? "50%" : `${50 - obiPct}%`,
                width: `${obiPct}%`,
                background: obi >= 0 ? "#34d399" : "#f87171",
                transition: "all 200ms ease",
              }}
            />
          </div>
        </div>

        {/* Taker Buy vs Sell Volume Ratio */}
        <div>
          <div className={styles.factorTop}>
            <span className={styles.up}>BUY {buyPct}%</span>
            <span className={styles.muted}>5m Taker Flow</span>
            <span className={styles.down}>SELL {sellPct}%</span>
          </div>
          <div
            style={{
              display: "flex",
              height: 6,
              borderRadius: 3,
              overflow: "hidden",
              background: "rgba(255,255,255,0.06)",
              marginTop: 4,
            }}
          >
            <div style={{ width: `${buyPct}%`, background: "rgba(52,211,153,0.8)", transition: "width 200ms ease" }} />
            <div style={{ width: `${sellPct}%`, background: "rgba(248,113,113,0.8)", transition: "width 200ms ease" }} />
          </div>
        </div>

        {/* CVD Slope & Divergence Badges */}
        <div style={{ display: "grid", gridTemplateColumns: "repeat(4, minmax(0, 1fr))", gap: 6 }}>
          <div className={styles.cotBox} style={{ padding: "6px 8px" }}>
            <div className={styles.kvKey} style={{ fontSize: 10 }}>CVD 1m</div>
            <div className={`${styles.kvVal} ${cvd1m >= 0 ? styles.up : styles.down}`}>
              {cvd1m >= 0 ? "+" : ""}{fmtNum(cvd1m, 3)}
            </div>
          </div>
          <div className={styles.cotBox} style={{ padding: "6px 8px" }}>
            <div className={styles.kvKey} style={{ fontSize: 10 }}>5m Slope</div>
            <div className={`${styles.kvVal} ${cvd5m >= 0 ? styles.up : styles.down}`}>
              {cvd5m >= 0 ? "+" : ""}{fmtNum(cvd5m, 2)}
            </div>
          </div>
          <div className={styles.cotBox} style={{ padding: "6px 8px" }}>
            <div className={styles.kvKey} style={{ fontSize: 10 }}>15m Slope</div>
            <div className={`${styles.kvVal} ${cvd15m >= 0 ? styles.up : styles.down}`}>
              {cvd15m >= 0 ? "+" : ""}{fmtNum(cvd15m, 2)}
            </div>
          </div>
          <div className={styles.cotBox} style={{ padding: "6px 8px" }}>
            <div className={styles.kvKey} style={{ fontSize: 10 }}>Cum. CVD</div>
            <div className={`${styles.kvVal} ${cvdTotal >= 0 ? styles.up : styles.down}`}>
              {cvdTotal >= 0 ? "+" : ""}{fmtNum(cvdTotal, 2)}
            </div>
          </div>
        </div>

        {/* 1m Volume Delta Spark-Bars */}
        <div>
          <div className={styles.factorTop} style={{ marginBottom: 4 }}>
            <span>1m Volume Delta Bars ({bars.length})</span>
            {divergence ? (
              <span
                className={`${styles.pill} ${
                  divergence === "BULLISH_ABSORPTION" ? styles.pillGreen : styles.pillRed
                }`}
              >
                {divergence.replace("_", " ")}
              </span>
            ) : (
              <span className={`${styles.note} ${styles.muted}`}>No divergence</span>
            )}
          </div>
          {bars.length ? (
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: 2,
                height: 44,
                padding: "4px 6px",
                borderRadius: 6,
                background: "rgba(255,255,255,0.03)",
                border: "1px solid rgba(255,255,255,0.06)",
              }}
            >
              {bars.map((b) => {
                const hPct = Math.max(8, Math.round((Math.abs(b.delta || 0) / maxAbsDelta) * 100));
                const pos = (b.delta || 0) >= 0;
                return (
                  <div
                    key={b.time}
                    title={`${new Date(b.time * 1000).toLocaleTimeString()} · Δ ${fmtNum(b.delta, 4)} (Buy ${fmtNum(b.buy_vol, 3)} / Sell ${fmtNum(b.sell_vol, 3)})`}
                    style={{
                      flex: 1,
                      height: "100%",
                      display: "flex",
                      flexDirection: "column",
                      justifyContent: pos ? "flex-end" : "flex-start",
                      alignItems: "stretch",
                    }}
                  >
                    <div
                      style={{
                        height: `${hPct * 0.48}%`,
                        marginTop: pos ? "auto" : "50%",
                        marginBottom: pos ? "50%" : "auto",
                        borderRadius: 1,
                        background: pos ? "rgba(52,211,153,0.85)" : "rgba(248,113,113,0.85)",
                      }}
                    />
                  </div>
                );
              })}
            </div>
          ) : (
            <div className={`${styles.note} ${styles.muted}`}>Awaiting live public trades…</div>
          )}
        </div>

        {/* Aggressive Sweep Alerts Feed */}
        <div>
          <div className={styles.factorTop} style={{ marginBottom: 4 }}>
            <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
              <Zap size={11} /> Aggressive Sweeps (&lt;1s &gt;3x)
            </span>
            <span className={styles.muted}>{sweeps.length}</span>
          </div>
          {sweeps.length ? (
            <div className={styles.auditList} style={{ maxHeight: 96 }}>
              {sweeps.map((sw, idx) => (
                <div key={`${sw.ts}-${idx}`} className={styles.auditItem} style={{ padding: "5px 8px" }}>
                  <div className={styles.auditTop}>
                    <span
                      className={`${styles.pill} ${
                        sw.side === "BULLISH_SWEEP" ? styles.pillGreen : styles.pillRed
                      }`}
                    >
                      {sw.side.replace("_", " ")}
                    </span>
                    <span className={styles.mono}>
                      {fmtUsd(sw.notional, 0)} · {fmtNum(sw.ratio, 1)}x ({sw.count})
                    </span>
                    <span className={`${styles.note} ${styles.muted}`}>{fmtAge(sw.ts)}</span>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div className={`${styles.note} ${styles.muted}`}>No aggressive sweeps in last 5m.</div>
          )}
        </div>
      </div>
    </WidgetFrame>
  );
}
