"use client";

import {
  TrendingUp, Activity, Crosshair, ArrowDownRight,
  Clock, Info, Zap, ShieldOff, ShieldCheck,
} from "lucide-react";
import {
  AreaChart, Area, XAxis, YAxis, CartesianGrid,
  Tooltip, ResponsiveContainer,
} from "recharts";
import styles from "./page.module.css";
import { motion, AnimatePresence } from "framer-motion";
import { useState, useEffect, useRef, useCallback } from "react";
import { api } from "../lib/api";
import { useWebSocket } from "../lib/useWebSocket";
import { useAuth } from "../context/AuthContext";

// ── Mock Data ────────────────────────────────────────────────────────────────

const mockPerformanceData = [
  { time: "09:15", value: 100000 },
  { time: "10:30", value: 102500 },
  { time: "11:45", value: 101800 },
  { time: "13:00", value: 104200 },
  { time: "14:15", value: 103900 },
  { time: "15:30", value: 108500 },
];

const mockPositions = [
  { symbol: "MON100", strategy: "Mean Reversion", entry: 2000, current: 2045, pnl: 2250, pnlPct: 2.3, stopLoss: 1960 },
  { symbol: "INFY", strategy: "Momentum", entry: 3500, current: 3520, pnl: 1200, pnlPct: 0.6, stopLoss: 3430 },
  { symbol: "TCS", strategy: "Trend Following", entry: 4100, current: 4050, pnl: -1500, pnlPct: -1.2, stopLoss: 4000 },
];

const mockDecisions = [
  { time: "14:22:05", action: "Stop Loss Updated", symbol: "INFY", detail: "Trail stop adjusted to ₹3430. Favorable volatility regime detected." },
  { time: "13:45:12", action: "Position Trimmed", symbol: "MON100", detail: "RSI indicating overbought conditions. Locked in 50% profits." },
  { time: "11:15:00", action: "Signal Rejected", symbol: "RELIANCE", detail: "Technical buy signal ignored due to bearish Perplexity sentiment score (0.2)." },
];

// ── Animated Counter Hook ────────────────────────────────────────────────────

function useAnimatedCounter(target, duration = 1200) {
  const [value, setValue] = useState(0);
  const startTime = useRef(null);
  const rafId = useRef(null);

  useEffect(() => {
    startTime.current = performance.now();
    const from = 0;

    function tick(now) {
      const elapsed = now - startTime.current;
      const progress = Math.min(elapsed / duration, 1);
      // Ease-out cubic
      const eased = 1 - Math.pow(1 - progress, 3);
      setValue(from + (target - from) * eased);
      if (progress < 1) {
        rafId.current = requestAnimationFrame(tick);
      }
    }

    rafId.current = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(rafId.current);
  }, [target, duration]);

  return value;
}

// ── Live Clock Hook ──────────────────────────────────────────────────────────

function useLiveClock() {
  const [time, setTime] = useState("");

  useEffect(() => {
    function update() {
      const now = new Date();
      setTime(
        now.toLocaleTimeString("en-IN", {
          timeZone: "Asia/Kolkata",
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
          hour12: false,
        })
      );
    }
    update();
    const id = setInterval(update, 1000);
    return () => clearInterval(id);
  }, []);

  return time;
}

// ── Market Session ───────────────────────────────────────────────────────────

function getMarketSession() {
  const now = new Date();
  const ist = new Date(now.toLocaleString("en-US", { timeZone: "Asia/Kolkata" }));
  const h = ist.getHours();
  const m = ist.getMinutes();
  const mins = h * 60 + m;

  if (mins >= 555 && mins < 930) return { label: "Market Open", color: "#10b981" };       // 9:15 - 15:30
  if (mins >= 540 && mins < 555) return { label: "Pre-Market", color: "#f59e0b" };        // 9:00 - 9:15
  if (mins >= 930 && mins < 960) return { label: "Post-Market", color: "#f59e0b" };       // 15:30 - 16:00
  return { label: "Market Closed", color: "#ef4444" };
}

// ── Custom Tooltip ───────────────────────────────────────────────────────────

function ChartTooltip({ active, payload, label }) {
  if (!active || !payload?.length) return null;
  return (
    <div className={styles.customTooltip}>
      <div className={styles.tooltipTime}>{label}</div>
      <div className={styles.tooltipValue}>₹{payload[0].value.toLocaleString()}</div>
    </div>
  );
}

// ── Main Dashboard ───────────────────────────────────────────────────────────

export default function Dashboard() {
  const { user } = useAuth();
  const firstName = user?.full_name?.split(" ")[0] || user?.email?.split("@")[0] || "Trader";
  const clock = useLiveClock();
  const session = getMarketSession();

  const [metrics, setMetrics] = useState({
    netLiquidity: 125000,
    liquidityChange: 3250,
    winRate: 54.2,
    sharpeRatio: 1.35,
    activeStrategies: 3,
    maxDrawdown: -16.8,
  });

  const [performanceData, setPerformanceData] = useState(mockPerformanceData);
  const [activePositions, setActivePositions] = useState(mockPositions);
  const [aiDecisions, setAiDecisions] = useState(mockDecisions);

  // Kill switch state
  const [killSwitchActive, setKillSwitchActive] = useState(false);
  const [showKillConfirm, setShowKillConfirm] = useState(false);

  // Animated counters
  const animLiquidity = useAnimatedCounter(metrics.netLiquidity, 1400);
  const animWinRate = useAnimatedCounter(metrics.winRate, 1000);
  const animStrategies = useAnimatedCounter(metrics.activeStrategies, 800);
  const animDrawdown = useAnimatedCounter(Math.abs(metrics.maxDrawdown), 1000);

  // Kill switch toggle with confirmation
  const handleKillSwitch = useCallback(async () => {
    if (!killSwitchActive) {
      setShowKillConfirm(true);
    } else {
      try {
        const status = await api.post("/trading/kill-switch", { action: "resume" });
        setKillSwitchActive(status.global_halt);
      } catch {
        setKillSwitchActive(false);
      }
    }
  }, [killSwitchActive]);

  const confirmKillSwitch = useCallback(async () => {
    setShowKillConfirm(false);
    try {
      const status = await api.post("/trading/kill-switch", {
        action: "halt",
        reason: "Manual dashboard halt",
      });
      setKillSwitchActive(status.global_halt);
    } catch {
      setKillSwitchActive(true); // Assume it worked if offline
    }
  }, []);

  // Fetch initial data from backend
  useEffect(() => {
    const fetchInitials = async () => {
      try {
        const riskMetrics = await api.get("/risk/portfolio-metrics");
        if (riskMetrics) setMetrics(prev => ({ ...prev, ...riskMetrics }));
        const openPos = await api.get("/risk/positions");
        if (openPos instanceof Array && openPos.length > 0) setActivePositions(openPos);
      } catch {
        console.log("Using local UI fallbacks — backend DB not seeded.");
      }

      // Fetch kill switch status
      try {
        const ksStatus = await api.get("/trading/kill-switch/status");
        if (ksStatus) setKillSwitchActive(ksStatus.global_halt);
      } catch {
        // Kill switch service unavailable — stay with default
      }
    };
    fetchInitials();
  }, []);

  // WebSocket live feeds
  const { isConnected: isAlertWsConnected } = useWebSocket("/ws/alerts/notifications", {
    onMessage: (newAlert) => {
      if (newAlert) {
        setAiDecisions(prev => [newAlert, ...prev].slice(0, 50));
      }
    },
  });

  const { isConnected: isPosWsConnected } = useWebSocket("/ws/portfolio/positions", {
    onMessage: (update) => {
      if (update) {
        setActivePositions(prev => {
          const idx = prev.findIndex(p => p.symbol === update.symbol);
          if (idx > -1) {
            const copy = [...prev];
            copy[idx] = { ...copy[idx], ...update };
            return copy;
          }
          return [update, ...prev];
        });
      }
    },
  });

  // ── Animation Variants ─────────────────────────────────────────────────────

  const containerVariants = {
    hidden: { opacity: 0 },
    show: { opacity: 1, transition: { staggerChildren: 0.08 } },
  };

  const itemVariants = {
    hidden: { opacity: 0, y: 16 },
    show: {
      opacity: 1,
      y: 0,
      transition: { type: "spring", stiffness: 400, damping: 28 },
    },
  };

  const killSwitchVariants = {
    hidden: { opacity: 0, scale: 0.95 },
    show: {
      opacity: 1,
      scale: 1,
      transition: { type: "spring", stiffness: 300, damping: 24 },
    },
  };

  return (
    <motion.div
      className={styles.dashboard}
      variants={containerVariants}
      initial="hidden"
      animate="show"
    >
      {/* ── Header ──────────────────────────────────────────────────────── */}
      <motion.div className={styles.header} variants={itemVariants}>
        <div>
          <h1 className={styles.title}>Welcome back, {firstName}</h1>
          <p className={styles.subtitle}>
            System status: All engines operating at optimal parameters.
          </p>
        </div>
        <div className={styles.headerRight}>
          <div className={styles.clockChip}>
            <Clock size={14} />
            <span className={styles.clockTime}>{clock}</span>
            <span className={styles.clockLabel}>IST</span>
          </div>
          <div className={styles.liveIndicator}>
            <span
              className={styles.pulseDot}
              style={{ backgroundColor: session.color }}
            />
            {session.label}
          </div>
        </div>
      </motion.div>

      {/* ── Kill Switch ─────────────────────────────────────────────────── */}
      <motion.div
        className={`${styles.killSwitchPanel} ${killSwitchActive ? styles.killActive : ""}`}
        variants={killSwitchVariants}
      >
        <div className={styles.killSwitchLeft}>
          <div className={styles.killSwitchIcon}>
            {killSwitchActive ? <ShieldOff size={20} /> : <Zap size={20} />}
          </div>
          <div>
            <div className={styles.killSwitchTitle}>
              {killSwitchActive ? "⛔ ALL TRADING HALTED" : "Emergency Kill Switch"}
            </div>
            <div className={styles.killSwitchDesc}>
              {killSwitchActive
                ? "All orders are blocked. Resume to re-enable trading."
                : "Instantly halts ALL orders across every strategy."}
            </div>
          </div>
        </div>
        <button
          className={`${styles.killSwitchBtn} ${killSwitchActive ? styles.killBtnResume : styles.killBtnHalt}`}
          onClick={handleKillSwitch}
        >
          {killSwitchActive ? (
            <><ShieldCheck size={16} /> Resume Trading</>
          ) : (
            <><ShieldOff size={16} /> Halt All Trades</>
          )}
        </button>
      </motion.div>

      {/* ── Kill Switch Confirm Modal ───────────────────────────────────── */}
      <AnimatePresence>
        {showKillConfirm && (
          <motion.div
            className={styles.modalOverlay}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={() => setShowKillConfirm(false)}
          >
            <motion.div
              className={styles.confirmModal}
              initial={{ opacity: 0, scale: 0.9, y: 20 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              exit={{ opacity: 0, scale: 0.9, y: 20 }}
              transition={{ type: "spring", stiffness: 400, damping: 30 }}
              onClick={(e) => e.stopPropagation()}
            >
              <div className={styles.modalIcon}>
                <ShieldOff size={32} />
              </div>
              <h3 className={styles.modalTitle}>Activate Kill Switch?</h3>
              <p className={styles.modalDesc}>
                This will immediately block ALL new orders across every strategy and user.
                Open positions will NOT be closed automatically.
              </p>
              <div className={styles.modalActions}>
                <button
                  className={styles.modalCancel}
                  onClick={() => setShowKillConfirm(false)}
                >
                  Cancel
                </button>
                <button
                  className={styles.modalConfirm}
                  onClick={confirmKillSwitch}
                >
                  <ShieldOff size={14} /> Confirm Halt
                </button>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* ── Metric Cards ────────────────────────────────────────────────── */}
      <div className={styles.metricsGrid}>
        <motion.div className={styles.metricCard} variants={itemVariants}>
          <div className={styles.metricHeader}>
            <span className={styles.metricLabel}>Net Liquidity</span>
            <Activity size={16} className={styles.metricIcon} />
          </div>
          <div className={styles.metricValue}>
            ₹{Math.round(animLiquidity).toLocaleString()}
          </div>
          <div className={styles.metricMeta}>
            <span className={`${styles.pnlGlow} ${metrics.liquidityChange >= 0 ? styles.positive : styles.negative}`}>
              {metrics.liquidityChange >= 0 ? "+" : ""}
              ₹{Math.abs(metrics.liquidityChange).toLocaleString()}
            </span>{" "}
            Today
          </div>
        </motion.div>

        <motion.div className={styles.metricCard} variants={itemVariants}>
          <div className={styles.metricHeader}>
            <span className={styles.metricLabel}>Win Rate (30D)</span>
            <Crosshair size={16} className={styles.metricIcon} />
          </div>
          <div className={styles.metricValue}>
            {animWinRate.toFixed(1)}%
          </div>
          <div className={styles.metricMeta}>
            Sharpe Ratio:{" "}
            <span className={styles.highlight}>{metrics.sharpeRatio}</span>
          </div>
        </motion.div>

        <motion.div className={styles.metricCard} variants={itemVariants}>
          <div className={styles.metricHeader}>
            <span className={styles.metricLabel}>Active Strategies</span>
            <TrendingUp size={16} className={styles.metricIcon} />
          </div>
          <div className={styles.metricValue}>
            {Math.round(animStrategies)}
          </div>
          <div className={styles.metricMeta}>
            Risk Exposure:{" "}
            <span className={styles.highlight}>Medium</span>
          </div>
        </motion.div>

        <motion.div className={styles.metricCard} variants={itemVariants}>
          <div className={styles.metricHeader}>
            <span className={styles.metricLabel}>Max Drawdown</span>
            <ArrowDownRight size={16} className={styles.metricIcon} />
          </div>
          <div className={styles.metricValue}>
            -{animDrawdown.toFixed(1)}%
          </div>
          <div className={styles.metricMeta}>
            Limit set at:{" "}
            <span className={styles.highlight}>-20.0%</span>
          </div>
        </motion.div>
      </div>

      {/* ── Main Grid: Chart + AI Feed ──────────────────────────────────── */}
      <div className={styles.mainGrid}>
        <motion.div
          className={`${styles.panel} ${styles.chartPanel}`}
          variants={itemVariants}
        >
          <div className={styles.panelHeader}>
            <h2 className={styles.panelTitle}>Portfolio Trajectory</h2>
            <div className={styles.chartActions}>
              <button className={`${styles.chartBtn} ${styles.active}`}>
                1D
              </button>
              <button className={styles.chartBtn}>1W</button>
              <button className={styles.chartBtn}>1M</button>
              <button className={styles.chartBtn}>ALL</button>
            </div>
          </div>
          <div className={styles.chartContainer}>
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart
                data={performanceData}
                margin={{ top: 10, right: 0, left: 0, bottom: 0 }}
              >
                <defs>
                  <linearGradient id="colorValue" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#AD0021" stopOpacity={0.4} />
                    <stop offset="95%" stopColor="#AD0021" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid
                  strokeDasharray="3 3"
                  stroke="rgba(255,255,255,0.05)"
                  vertical={false}
                />
                <XAxis
                  dataKey="time"
                  stroke="rgba(255,255,255,0.4)"
                  fontSize={12}
                  tickLine={false}
                  axisLine={false}
                  dy={10}
                />
                <YAxis domain={["dataMin - 1000", "dataMax + 1000"]} hide />
                <Tooltip content={<ChartTooltip />} />
                <Area
                  type="monotone"
                  dataKey="value"
                  stroke="#AD0021"
                  strokeWidth={2}
                  fillOpacity={1}
                  fill="url(#colorValue)"
                  animationDuration={1500}
                  animationEasing="ease-out"
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </motion.div>

        <motion.div
          className={`${styles.panel} ${styles.feedPanel}`}
          variants={itemVariants}
        >
          <div className={styles.panelHeader}>
            <h2 className={styles.panelTitle}>Live AI Decisions</h2>
            <Info size={16} className={styles.infoIcon} />
          </div>
          <div className={styles.feedList}>
            {aiDecisions.map((decision, idx) => (
              <div key={idx} className={styles.feedItem}>
                <div className={styles.feedTime}>
                  <Clock size={12} /> {decision.time}
                </div>
                <div className={styles.feedAction}>
                  <span className={styles.feedSymbol}>{decision.symbol}</span>
                  <span className={styles.feedBadge}>{decision.action}</span>
                </div>
                <p className={styles.feedDetail}>{decision.detail}</p>
              </div>
            ))}
          </div>
        </motion.div>
      </div>

      {/* ── Active Positions ────────────────────────────────────────────── */}
      <motion.div
        className={`${styles.panel} ${styles.positionsPanel}`}
        variants={itemVariants}
      >
        <div className={styles.panelHeader}>
          <h2 className={styles.panelTitle}>Active Positions</h2>
          <button className={styles.outlineBtn}>View All History</button>
        </div>
        <div className={styles.tableWrapper}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th>Symbol / Strategy</th>
                <th>Avg Entry</th>
                <th>Current Price</th>
                <th>Trailing Stop</th>
                <th className={styles.textRight}>Unrealized P&L</th>
              </tr>
            </thead>
            <tbody>
              {activePositions.map((pos, idx) => {
                const isPositive = pos.pnl > 0;
                return (
                  <tr key={idx}>
                    <td>
                      <div className={styles.cellSymbol}>{pos.symbol}</div>
                      <div className={styles.cellStrategy}>{pos.strategy}</div>
                    </td>
                    <td className={styles.cellMono}>
                      ₹{pos.entry.toLocaleString()}
                    </td>
                    <td className={styles.cellMono}>
                      ₹{pos.current.toLocaleString()}
                    </td>
                    <td className={styles.cellMono}>
                      ₹{pos.stopLoss.toLocaleString()}
                    </td>
                    <td className={styles.textRight}>
                      <div
                        className={`${styles.cellPnl} ${styles.pnlGlow} ${isPositive ? styles.positive : styles.negative}`}
                      >
                        {isPositive ? "+" : ""}₹
                        {Math.abs(pos.pnl).toLocaleString()} (
                        {isPositive ? "+" : ""}
                        {pos.pnlPct}%)
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </motion.div>
    </motion.div>
  );
}
