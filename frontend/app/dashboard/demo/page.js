"use client";

import { useEffect, useState, useRef } from "react";
import {
  LineChart, Line, XAxis, YAxis, CartesianGrid,
  Tooltip as RechartsTooltip, ResponsiveContainer, ReferenceLine
} from "recharts";
import styles from "./page.module.css";
import { getToken } from "../../lib/auth";
import { API_BASE_URL } from "../../lib/api";

// ── Scenario definitions ────────────────────────────────────────────────────────
const SCENARIOS = {
  ftx_collapse: {
    label: "FTX Collapse & Cascade (Nov 2022)",
    start: "2022-11-02",
    end: "2022-11-11"
  },
  etf_approval: {
    label: "BTC ETF Approval Bull (Oct '23-Jan '24)",
    start: "2023-10-01",
    end: "2024-01-15"
  },
  volatility_desert: {
    label: "Volatility Desert (Summer Chop '23)",
    start: "2023-06-13",
    end: "2023-08-15"
  },
  yen_flash_crash: {
    label: "Yen Carry Unwind Flash Crash (Aug 2024)",
    start: "2024-07-24",
    end: "2024-08-10"
  },
  meme_mania: {
    label: "Alt-Season Meme Mania (Mar 2024)",
    start: "2024-03-01",
    end: "2024-03-31"
  }
};

// ── Equity Y-axis formatter ──────────────────────────────────────────────────
function fmtEquity(v) {
  if (v >= 1_000_000) return `$${(v / 1_000_000).toFixed(2)}M`;
  if (v >= 1_000) return `$${(v / 1_000).toFixed(1)}k`;
  return `$${v.toFixed(0)}`;
}

// ── Custom Tooltip ───────────────────────────────────────────────────────────
function EquityTooltip({ active, payload, label }) {
  if (!active || !payload?.length) return null;
  const equity = payload[0]?.value;
  const vaultFloor = payload[0]?.payload?.vaultFloor;
  return (
    <div className={styles.tooltip}>
      <div className={styles.tooltipTime}>{label}</div>
      <div className={styles.tooltipEquity}>{fmtEquity(equity)}</div>
      {vaultFloor && (
        <div style={{ color: "#00f2fe", fontSize: "0.75rem", marginTop: "2px" }}>
          Vault: {fmtEquity(vaultFloor)}
        </div>
      )}
    </div>
  );
}

export default function LiveDemoPage() {
  const [status, setStatus]           = useState("Idle");
  const [dataPoints, setDataPoints]   = useState([]);
  const [aiLogs, setAiLogs]           = useState([]);
  const [trades, setTrades]           = useState([]);
  const [metrics, setMetrics]         = useState({
    return: 0, maxDD: 0, trades: 0, wins: 0, winRate: 0,
    totalPnl: 0, instrument: "—", posSize: "—", liveEquity: 0,
    vaultFloor: 85000, activeCapital: 15000, fsmState: "IDLE",
  });
  const [capitalInput, setCapitalInput] = useState(100_000);
  const [activeCapital, setActiveCapital] = useState(100_000);
  const [timeframe, setTimeframe]     = useState("1m");
  const [scenarioId, setScenarioId]   = useState("ftx_collapse");
  const [finalStats, setFinalStats]   = useState(null);

  const currentPeakRef = useRef(100_000);
  const eventSourceRef = useRef(null);
  const logsEndRef     = useRef(null);
  const tradesEndRef   = useRef(null);

  useEffect(() => {
    logsEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [aiLogs]);

  const startSimulation = () => {
    if (eventSourceRef.current) eventSourceRef.current.close();

    setDataPoints([]);
    setTrades([]);
    setFinalStats(null);
    setMetrics({
      return: 0, maxDD: 0, trades: 0, wins: 0, winRate: 0, totalPnl: 0,
      instrument: "—", posSize: "—", liveEquity: capitalInput,
      vaultFloor: capitalInput * 0.85, activeCapital: capitalInput * 0.15, fsmState: "IDLE",
    });
    setAiLogs([{
      time: new Date().toLocaleTimeString(),
      level: "info",
      msg: "Initializing Live Streaming Backtest connection...",
    }]);
    setStatus("Running");
    currentPeakRef.current = capitalInput;
    setActiveCapital(capitalInput);

    const activeScenario = SCENARIOS[scenarioId];
    const startDate = activeScenario.start;
    const endDate = activeScenario.end;

    const token = getToken();
    const symbol = "BTC/USDT";
    const url = `${API_BASE_URL}/backtest/stream?token=${token}&timeframe=${timeframe}&capital=${capitalInput}&start_date=${startDate}&end_date=${endDate}&scenario=${scenarioId}&symbol=${encodeURIComponent(symbol)}`;

    const es = new EventSource(url);
    eventSourceRef.current = es;

    // ── SSE: status ──────────────────────────────────────────────────────────
    es.addEventListener("status", (e) => {
      const parsed = JSON.parse(e.data);
      if (parsed.message === "Backtest Complete") {
        setStatus("Complete");
        es.close();
        if (parsed.stats) setFinalStats(parsed.stats);
        setAiLogs(prev => [...prev, {
          time: new Date().toLocaleTimeString(), level: "info",
          msg: "DEMO COMPLETE — See Investor Scorecard below.",
        }]);
      } else {
        setAiLogs(prev => [...prev, {
          time: new Date().toLocaleTimeString(), level: "info",
          msg: parsed.message,
        }]);
      }
    });

    // ── SSE: config ──────────────────────────────────────────────────────────
    es.addEventListener("config", (e) => {
      const parsed = JSON.parse(e.data);
      setActiveCapital(parsed.capital);
      currentPeakRef.current = parsed.capital;
      setAiLogs(prev => [...prev, {
        time: new Date().toLocaleTimeString(), level: "info",
        msg: `Loaded configuration for ${parsed.symbol} | Capital $${Number(parsed.capital).toLocaleString('en-US')} | AI: ${parsed.ai_enabled ? "LangGraph Active" : "Technical Only"}`,
      }]);
    });

    // ── SSE: tick ────────────────────────────────────────────────────────────
    es.addEventListener("tick", (e) => {
      const parsed = JSON.parse(e.data);
      const timeStr = new Date(parsed.timestamp).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      setDataPoints(prev => {
        // Downsample for chart performance: keep max 1500 points
        const next = [...prev, {
          time: timeStr,
          equity: parsed.equity,
          price: parsed.close,
          vaultFloor: parsed.vault_floor,
        }];
        return next.length > 1500 ? next.slice(next.length - 1500) : next;
      });
      setMetrics(prev => {
        const cap = activeCapital;
        const ret = ((parsed.equity - cap) / cap) * 100;
        if (parsed.equity > currentPeakRef.current) currentPeakRef.current = parsed.equity;
        const currentDD = ((currentPeakRef.current - parsed.equity) / currentPeakRef.current) * 100;
        return {
          ...prev,
          return: ret,
          maxDD: Math.max(prev.maxDD, currentDD),
          liveEquity: parsed.equity,
          vaultFloor: parsed.vault_floor !== undefined ? parsed.vault_floor : prev.vaultFloor,
          activeCapital: parsed.active_capital !== undefined ? parsed.active_capital : prev.activeCapital,
          fsmState: parsed.fsm_state || prev.fsmState,
        };
      });
    });

    // ── SSE: log ─────────────────────────────────────────────────────────────
    es.addEventListener("log", (e) => {
      const parsed = JSON.parse(e.data);
      // Extract instrument info from sizing log
      const msg = parsed.message || "";
      if (msg.startsWith("Position sizing:") || msg.startsWith("\uD83D\uDCD0 Position sizing:")) {
        setMetrics(prev => ({ ...prev, posSize: msg.replace(/^(\uD83D\uDCD0 )?Position sizing: /, "") }));
      }
      setAiLogs(prev => {
        const next = [...prev, {
          time: new Date().toLocaleTimeString(),
          level: parsed.level,
          msg,
        }];
        // Keep terminal bounded to last 300 entries
        return next.length > 300 ? next.slice(next.length - 300) : next;
      });
    });

    // ── SSE: trade ───────────────────────────────────────────────────────────
    es.addEventListener("trade", (e) => {
      const parsed = JSON.parse(e.data);
      setTrades(prev => {
        const next = [parsed, ...prev];
        return next.length > 50 ? next.slice(0, 50) : next;
      });
      setMetrics(prev => {
        if (parsed.action === "ENTRY") {
          return prev;
        }
        const newTotal = prev.trades + 1;
        const isWin = (parsed.pnl || 0) > 0;
        const newWins = prev.wins + (isWin ? 1 : 0);
        return {
          ...prev,
          trades: newTotal,
          wins: newWins,
          winRate: newTotal > 0 ? (newWins / newTotal) * 100 : 0,
          totalPnl: prev.totalPnl + (parsed.pnl || 0),
        };
      });
    });

    es.onerror = () => {
      setStatus("Error");
      setAiLogs(prev => [...prev, {
        time: new Date().toLocaleTimeString(), level: "warn",
        msg: "Connection to backtest engine lost.",
      }]);
      es.close();
    };
  };

  const stopSimulation = () => {
    eventSourceRef.current?.close();
    setStatus("Stopped");
    setAiLogs(prev => [...prev, {
      time: new Date().toLocaleTimeString(), level: "warn",
      msg: "Simulation halted manually.",
    }]);
  };

  // ── Derived display values ─────────────────────────────────────────────────
  const liveEquity = metrics.liveEquity || activeCapital;
  const pnlColor   = metrics.return >= 0 ? styles.textGreen : styles.textRed;
  const activeScenario = SCENARIOS[scenarioId];
  const dateStart = activeScenario.start;
  const dateEnd = activeScenario.end;

  return (
    <div className={styles.container}>

      {/* ── HEADER ─────────────────────────────────────────────────────────────── */}
      <header className={styles.header}>
        <div>
          <h1 className={styles.title}>AI Portfolio Manager — Live Backtest</h1>
          <p className={styles.subtitle}>
            Crypto Perpetuals · Hyperliquid · LangGraph Multi-Agent · SSE Streaming · Z-Score Boundary
          </p>
        </div>
        <div className={styles.controls}>
          <div className={styles.inputGroup}>
            <label className={styles.inputLabel}>Capital ($)</label>
            <input
              type="number" className={styles.inputField}
              value={capitalInput}
              onChange={(e) => setCapitalInput(e.target.value ? Number(e.target.value) : "")}
              disabled={status === "Running"}
            />
          </div>
          <div className={styles.inputGroup}>
            <label className={styles.inputLabel}>Interval</label>
            <select className={styles.select} value={timeframe}
              onChange={(e) => setTimeframe(e.target.value)} disabled={status === "Running"}>
              <option value="1m">1-Minute</option>
              <option value="3m">3-Minute</option>
            </select>
          </div>
          <div className={styles.inputGroup}>
            <label className={styles.inputLabel}>Scenario</label>
            <select className={styles.select} value={scenarioId}
              onChange={(e) => setScenarioId(e.target.value)} disabled={status === "Running"}>
              {Object.entries(SCENARIOS).map(([id, s]) => (
                 <option key={id} value={id}>{s.label}</option>
              ))}
            </select>
          </div>
          {status === "Running"
            ? <button className={`${styles.btn} ${styles.btnDanger}`} onClick={stopSimulation}>Halt</button>
            : <button className={`${styles.btn} ${styles.btnPrimary}`} onClick={startSimulation}>
                {status === "Idle" ? "Launch AI Simulation" : "Rerun"}
              </button>
          }
          <span className={`${styles.badge} ${styles["status" + status]}`}>{status}</span>
        </div>
      </header>

      {/* ── KPI CARDS ──────────────────────────────────────────────────────────── */}
      <div className={styles.kpiRow}>
        <div className={styles.card}>
          <div className={styles.cardHeader}>Total Return</div>
          <div className={`${styles.cardValue} ${pnlColor}`}>
            {metrics.return >= 0 ? "+" : ""}{metrics.return.toFixed(3)}%
          </div>
          <div className={styles.cardSub}>
            {metrics.totalPnl >= 0 ? "+" : ""}${Math.abs(metrics.totalPnl).toLocaleString("en-US", { maximumFractionDigits: 0 })} P&amp;L
          </div>
        </div>
        <div className={styles.card}>
          <div className={styles.cardHeader}>Live Capital</div>
          <div className={styles.cardValue}>
            ${liveEquity.toLocaleString("en-US", { maximumFractionDigits: 0 })}
          </div>
          <div className={styles.cardSub}>Started ${Number(activeCapital).toLocaleString("en-US")}</div>
        </div>
        <div className={styles.card}>
          <div className={styles.cardHeader}>Shielded Vault Floor</div>
          <div className={`${styles.cardValue} ${styles.textCyan}`}>
            ${(metrics.vaultFloor || (activeCapital * 0.85)).toLocaleString("en-US", { maximumFractionDigits: 0 })}
          </div>
          <div className={styles.cardSub}>
            Active Risk: ${Number(metrics.activeCapital || (activeCapital * 0.15)).toLocaleString("en-US", { maximumFractionDigits: 0 })} · {metrics.fsmState || "IDLE"}
          </div>
        </div>
        <div className={styles.card}>
          <div className={styles.cardHeader}>Max Drawdown</div>
          <div className={`${styles.cardValue} ${metrics.maxDD > 3 ? styles.textRed : styles.textGreen}`}>
            {metrics.maxDD.toFixed(3)}%
          </div>
          <div className={styles.cardSub}>Capital Preservation</div>
        </div>
        <div className={styles.card}>
          <div className={styles.cardHeader}>Win Rate</div>
          <div className={`${styles.cardValue} ${metrics.winRate >= 50 ? styles.textGreen : styles.textRed}`}>
            {metrics.winRate.toFixed(1)}%
          </div>
          <div className={styles.cardSub}>{metrics.wins}W / {metrics.trades - metrics.wins}L · {metrics.trades} total</div>
        </div>
      </div>

      {/* ── MAIN CONTENT GRID — 3 equal columns, fixed height ──────────────── */}
      <div className={styles.mainGrid}>

        {/* Column 1: Equity Curve */}
        <div className={`${styles.panel} ${styles.chartPanel}`}>
          <div className={styles.panelHeader}>
            <span>Real-Time Equity Curve</span>
            <span className={styles.panelMeta}>
              BTC/USDC PERP · {dateStart} → {dateEnd}
            </span>
          </div>
          <div className={styles.chartWrapper}>
            {dataPoints.length === 0
              ? <div className={styles.emptyChart}>Waiting for simulation data...</div>
              : <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={dataPoints} margin={{ top: 5, right: 10, left: 10, bottom: 0 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.05)" vertical={false} />
                    <XAxis dataKey="time" stroke="#444" tick={{ fill: "#666", fontSize: 11 }} minTickGap={40} />
                    <YAxis
                      domain={["auto", "auto"]} stroke="#444"
                      tick={{ fill: "#666", fontSize: 11 }}
                      tickFormatter={fmtEquity} width={70}
                    />
                    <ReferenceLine y={activeCapital} stroke="rgba(255,255,255,0.15)" strokeDasharray="4 4" />
                    <ReferenceLine y={metrics.vaultFloor || (activeCapital * 0.85)} stroke="#00f2fe" strokeDasharray="3 3" />
                    <RechartsTooltip content={<EquityTooltip />} />
                    <Line
                      type="monotone" dataKey="equity"
                      stroke={metrics.return >= 0 ? "#4ade80" : "#ef4444"}
                      strokeWidth={2} dot={false}
                      activeDot={{ r: 5, fill: "#00f2fe" }}
                      isAnimationActive={false}
                    />
                  </LineChart>
                </ResponsiveContainer>
            }
          </div>
        </div>

        {/* Column 2: AI Terminal */}
        <div className={`${styles.panel} ${styles.terminalPanel}`}>
          <div className={styles.terminalHeader}>
            <span>LangGraph Portfolio Manager Console</span>
            <span className={styles.terminalMeta}>{aiLogs.length} events</span>
          </div>
          <div className={styles.terminalBody}>
            {aiLogs.map((log, idx) => (
              <div key={idx} className={`${styles.logRow} ${styles["log_" + log.level]}`}>
                <span className={styles.logTime}>[{log.time}]</span>
                <span className={styles.logMsg}>{log.msg}</span>
              </div>
            ))}
            <div ref={logsEndRef} />
          </div>
        </div>

        {/* Column 3: Trade Feed / Scorecard */}
        <div className={`${styles.panel} ${styles.tradePanel}`}>
          {finalStats ? (
            <>
              <div className={styles.panelHeader}>
                <span>Investor Scorecard</span>
                <span className={styles.panelMeta}>Final Results</span>
              </div>
              <div className={styles.scorecardBody}>
                {[
                  ["Total Return",    `${finalStats.total_return_pct >= 0 ? "+" : ""}${Number(finalStats.total_return_pct).toFixed(3)}%`],
                  ["Final Equity",    `$${Number(finalStats.final_equity).toLocaleString("en-US", { maximumFractionDigits: 0 })}`],
                  ["Vault Floor Lock", `$${Number(finalStats.vault_floor || 0).toLocaleString("en-US", { maximumFractionDigits: 0 })}`],
                  ["Profit Swept",     `+$${Number(finalStats.profit_swept_to_vault || 0).toLocaleString("en-US", { maximumFractionDigits: 0 })}`],
                  ["Total P&L",       `$${Number(finalStats.total_pnl).toLocaleString("en-US", { maximumFractionDigits: 0 })}`],
                  ["Max Drawdown",    `${Number(finalStats.max_drawdown_pct).toFixed(3)}%`],
                  ["Win Rate",        `${finalStats.total_trades > 0 ? (finalStats.wins / finalStats.total_trades * 100).toFixed(1) : 0}%`],
                  ["Total Trades",    finalStats.total_trades],
                  ["Stops Hit",       finalStats.stops_hit],
                  ["Ticks Processed", finalStats.ticks_processed],
                ].map(([label, value]) => (
                  <div key={label} className={styles.scorecardRow}>
                    <span className={styles.scorecardLabel}>{label}</span>
                    <span className={styles.scorecardValue}>{value}</span>
                  </div>
                ))}
              </div>
            </>
          ) : (
            <>
              <div className={styles.panelHeader}>
                <span>Live Trade Feed</span>
                <span className={styles.panelMeta}>{trades.length} executions</span>
              </div>
              <div className={styles.tradeBody}>
                {trades.length === 0
                  ? <div className={styles.emptyState}>No trades yet — AI is analysing...</div>
                  : trades.map((t, i) => {
                      const isEntry = t.action === "ENTRY";
                      const isWin = (t.pnl || 0) >= 0;
                      const rowClass = isEntry
                        ? styles.tradeEntry
                        : isWin
                        ? styles.tradeWin
                        : styles.tradeLoss;

                      return (
                        <div key={i} className={`${styles.tradeRow} ${rowClass}`}>
                          <span className={styles.tradeAction}>{t.action}</span>
                          <span className={styles.tradeSide}>{t.side}</span>
                          <span className={styles.tradePrice}>
                            ${Number(t.price).toLocaleString("en-US", { maximumFractionDigits: 0 })}
                          </span>
                          <span className={styles.tradePnl}>
                            {isEntry ? (
                              <span style={{ color: "#666" }}>OPEN</span>
                            ) : (
                              `${(t.pnl || 0) >= 0 ? "+" : ""}$${Math.abs(t.pnl || 0).toLocaleString("en-US", { maximumFractionDigits: 0 })}`
                            )}
                          </span>
                        </div>
                      );
                    })
                }
                <div ref={tradesEndRef} />
              </div>
            </>
          )}
        </div>

      </div>
    </div>
  );
}
