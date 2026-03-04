"use client";

import { useState } from "react";
import { motion } from "framer-motion";
import {
  Layers, TrendingUp, BarChart3, Pause, Play,
  Settings, AlertTriangle,
} from "lucide-react";
import styles from "./page.module.css";

// ── Mock Strategies ──────────────────────────────────────────────────────────

const mockStrategies = [
  {
    id: "mean-rev",
    name: "Mean Reversion",
    type: "Statistical Arbitrage",
    status: "ACTIVE",
    description: "Exploits short-term price deviations from historical means using Bollinger Bands and z-score thresholds.",
    winRate: 62,
    sharpeRatio: 1.82,
    totalTrades: 142,
    maxDrawdown: -8.4,
    avgHoldingPeriod: "4.2 hrs",
  },
  {
    id: "momentum",
    name: "Momentum",
    type: "Trend Following",
    status: "ACTIVE",
    description: "Captures directional moves using RSI crossover and volume confirmation on 15-min candles.",
    winRate: 48,
    sharpeRatio: 1.21,
    totalTrades: 89,
    maxDrawdown: -14.2,
    avgHoldingPeriod: "1.8 days",
  },
  {
    id: "trend",
    name: "Trend Following",
    type: "Systematic",
    status: "PAUSED",
    description: "Long-term trend capture using EMA crossovers (20/50) with ATR-based position sizing.",
    winRate: 41,
    sharpeRatio: 0.95,
    totalTrades: 56,
    maxDrawdown: -18.1,
    avgHoldingPeriod: "5.3 days",
  },
  {
    id: "scalp",
    name: "Scalping",
    type: "High Frequency",
    status: "DISABLED",
    description: "Sub-minute trades targeting ₹2-5 moves on liquid F&O contracts. Requires sub-10ms latency.",
    winRate: 55,
    sharpeRatio: 0.68,
    totalTrades: 1240,
    maxDrawdown: -5.2,
    avgHoldingPeriod: "45 sec",
  },
];

// ── Animation Variants ───────────────────────────────────────────────────────

const containerVariants = {
  hidden: { opacity: 0 },
  show: { opacity: 1, transition: { staggerChildren: 0.07 } },
};

const itemVariants = {
  hidden: { opacity: 0, y: 14 },
  show: { opacity: 1, y: 0, transition: { type: "spring", stiffness: 400, damping: 28 } },
};

const STATUS_CONFIG = {
  ACTIVE: { color: "#10b981", bg: "rgba(16,185,129,0.12)", label: "Active", icon: Play },
  PAUSED: { color: "#f59e0b", bg: "rgba(245,158,11,0.12)", label: "Paused", icon: Pause },
  DISABLED: { color: "#6b7280", bg: "rgba(107,114,128,0.12)", label: "Disabled", icon: AlertTriangle },
};

// ── Component ────────────────────────────────────────────────────────────────

export default function StrategiesPage() {
  const [filter, setFilter] = useState("all");

  const filtered = filter === "all"
    ? mockStrategies
    : mockStrategies.filter((s) => s.status === filter.toUpperCase());

  return (
    <motion.div
      className={styles.container}
      variants={containerVariants}
      initial="hidden"
      animate="show"
    >
      <motion.div className={styles.pageHeader} variants={itemVariants}>
        <div>
          <h1 className={styles.pageTitle}>Strategies</h1>
          <p className={styles.pageSubtitle}>
            View and manage your AI trading strategies.
          </p>
        </div>
        <div className={styles.tabGroup}>
          {["all", "active", "paused"].map((f) => (
            <button
              key={f}
              className={`${styles.tabBtn} ${filter === f ? styles.tabActive : ""}`}
              onClick={() => setFilter(f)}
            >
              {f.charAt(0).toUpperCase() + f.slice(1)}
            </button>
          ))}
        </div>
      </motion.div>

      <div className={styles.cardGrid}>
        {filtered.map((strat) => {
          const sc = STATUS_CONFIG[strat.status];
          const Icon = sc.icon;
          return (
            <motion.div
              key={strat.id}
              className={styles.strategyCard}
              variants={itemVariants}
            >
              <div className={styles.cardTop}>
                <div>
                  <h3 className={styles.stratName}>{strat.name}</h3>
                  <span className={styles.stratType}>{strat.type}</span>
                </div>
                <span
                  className={styles.statusBadge}
                  style={{
                    color: sc.color,
                    background: sc.bg,
                    borderColor: `${sc.color}30`,
                  }}
                >
                  <Icon size={12} /> {sc.label}
                </span>
              </div>
              <p className={styles.stratDesc}>{strat.description}</p>
              <div className={styles.statsGrid}>
                <div className={styles.stat}>
                  <span className={styles.statLabel}>Win Rate</span>
                  <span className={styles.statValue}>{strat.winRate}%</span>
                </div>
                <div className={styles.stat}>
                  <span className={styles.statLabel}>Sharpe</span>
                  <span className={styles.statValue}>{strat.sharpeRatio.toFixed(2)}</span>
                </div>
                <div className={styles.stat}>
                  <span className={styles.statLabel}>Trades</span>
                  <span className={styles.statValue}>{strat.totalTrades}</span>
                </div>
                <div className={styles.stat}>
                  <span className={styles.statLabel}>Max DD</span>
                  <span className={`${styles.statValue} ${styles.negative}`}>{strat.maxDrawdown}%</span>
                </div>
              </div>
              <div className={styles.cardFooter}>
                <span className={styles.holdingPeriod}>
                  Avg hold: {strat.avgHoldingPeriod}
                </span>
                <button className={styles.configBtn}>
                  <Settings size={14} /> Configure
                </button>
              </div>
            </motion.div>
          );
        })}
      </div>
    </motion.div>
  );
}
