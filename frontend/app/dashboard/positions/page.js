"use client";

import { useState } from "react";
import { motion } from "framer-motion";
import {
  TrendingUp, TrendingDown, Clock, ArrowUpRight,
  ArrowDownRight, Filter,
} from "lucide-react";
import styles from "./page.module.css";

// ── Mock Data ────────────────────────────────────────────────────────────────

const openPositions = [
  { symbol: "MON100", strategy: "Mean Reversion", side: "LONG", qty: 50, entry: 2000, current: 2045, pnl: 2250, pnlPct: 2.3, stopLoss: 1960, openedAt: "09:22 IST" },
  { symbol: "INFY", strategy: "Momentum", side: "LONG", qty: 30, entry: 3500, current: 3520, pnl: 600, pnlPct: 0.6, stopLoss: 3430, openedAt: "10:15 IST" },
  { symbol: "TCS", strategy: "Trend Following", side: "LONG", qty: 25, entry: 4100, current: 4050, pnl: -1250, pnlPct: -1.2, stopLoss: 4000, openedAt: "11:30 IST" },
  { symbol: "RELIANCE", strategy: "Scalping", side: "SHORT", qty: 40, entry: 2850, current: 2830, pnl: 800, pnlPct: 0.7, stopLoss: 2890, openedAt: "13:05 IST" },
];

const closedPositions = [
  { symbol: "HDFCBANK", strategy: "Momentum", side: "LONG", qty: 60, entry: 1600, exit: 1645, pnl: 2700, pnlPct: 2.8, closedAt: "Yesterday 14:30" },
  { symbol: "SBIN", strategy: "Mean Reversion", side: "LONG", qty: 100, entry: 780, exit: 790, pnl: 1000, pnlPct: 1.3, closedAt: "Yesterday 11:15" },
  { symbol: "TATASTEEL", strategy: "Trend Following", side: "SHORT", qty: 50, entry: 155, exit: 160, pnl: -250, pnlPct: -3.2, closedAt: "2 days ago" },
  { symbol: "WIPRO", strategy: "Scalping", side: "LONG", qty: 80, entry: 485, exit: 492, pnl: 560, pnlPct: 1.4, closedAt: "2 days ago" },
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

// ── Component ────────────────────────────────────────────────────────────────

export default function PositionsPage() {
  const [tab, setTab] = useState("open");

  const positions = tab === "open" ? openPositions : closedPositions;
  const totalPnl = openPositions.reduce((sum, p) => sum + p.pnl, 0);
  const todayPnl = openPositions.reduce((sum, p) => sum + p.pnl, 0);
  const winCount = openPositions.filter((p) => p.pnl > 0).length;
  const winRate = openPositions.length > 0 ? Math.round((winCount / openPositions.length) * 100) : 0;

  return (
    <motion.div
      className={styles.container}
      variants={containerVariants}
      initial="hidden"
      animate="show"
    >
      {/* Header */}
      <motion.div className={styles.pageHeader} variants={itemVariants}>
        <div>
          <h1 className={styles.pageTitle}>Positions</h1>
          <p className={styles.pageSubtitle}>Manage your open and historical trades.</p>
        </div>
        <div className={styles.tabGroup}>
          <button
            className={`${styles.tabBtn} ${tab === "open" ? styles.tabActive : ""}`}
            onClick={() => setTab("open")}
          >
            Open ({openPositions.length})
          </button>
          <button
            className={`${styles.tabBtn} ${tab === "closed" ? styles.tabActive : ""}`}
            onClick={() => setTab("closed")}
          >
            Closed ({closedPositions.length})
          </button>
        </div>
      </motion.div>

      {/* Summary Cards */}
      <div className={styles.summaryGrid}>
        <motion.div className={styles.summaryCard} variants={itemVariants}>
          <div className={styles.summaryLabel}>Total P&L</div>
          <div className={`${styles.summaryValue} ${totalPnl >= 0 ? styles.positive : styles.negative}`}>
            {totalPnl >= 0 ? "+" : ""}₹{Math.abs(totalPnl).toLocaleString()}
          </div>
        </motion.div>
        <motion.div className={styles.summaryCard} variants={itemVariants}>
          <div className={styles.summaryLabel}>Today&apos;s P&L</div>
          <div className={`${styles.summaryValue} ${todayPnl >= 0 ? styles.positive : styles.negative}`}>
            {todayPnl >= 0 ? "+" : ""}₹{Math.abs(todayPnl).toLocaleString()}
          </div>
        </motion.div>
        <motion.div className={styles.summaryCard} variants={itemVariants}>
          <div className={styles.summaryLabel}>Open Positions</div>
          <div className={styles.summaryValue}>{openPositions.length}</div>
        </motion.div>
        <motion.div className={styles.summaryCard} variants={itemVariants}>
          <div className={styles.summaryLabel}>Win Rate</div>
          <div className={styles.summaryValue}>{winRate}%</div>
        </motion.div>
      </div>

      {/* Positions Table */}
      <motion.div className={styles.panel} variants={itemVariants}>
        <div className={styles.tableWrapper}>
          <table className={styles.table}>
            <thead>
              <tr>
                <th>Symbol / Strategy</th>
                <th>Side</th>
                <th>Qty</th>
                <th>Entry</th>
                <th>{tab === "open" ? "LTP" : "Exit"}</th>
                <th>{tab === "open" ? "Stop Loss" : "Closed"}</th>
                <th className={styles.textRight}>P&L</th>
              </tr>
            </thead>
            <tbody>
              {positions.map((pos, idx) => {
                const isPositive = pos.pnl > 0;
                return (
                  <tr key={idx}>
                    <td>
                      <div className={styles.cellSymbol}>{pos.symbol}</div>
                      <div className={styles.cellMeta}>{pos.strategy}</div>
                    </td>
                    <td>
                      <span className={`${styles.sideBadge} ${pos.side === "LONG" ? styles.sideLong : styles.sideShort}`}>
                        {pos.side === "LONG" ? <ArrowUpRight size={12} /> : <ArrowDownRight size={12} />}
                        {pos.side}
                      </span>
                    </td>
                    <td className={styles.cellMono}>{pos.qty}</td>
                    <td className={styles.cellMono}>₹{pos.entry.toLocaleString()}</td>
                    <td className={styles.cellMono}>
                      ₹{(pos.current || pos.exit || 0).toLocaleString()}
                    </td>
                    <td className={styles.cellMono}>
                      {tab === "open" ? `₹${pos.stopLoss?.toLocaleString()}` : pos.closedAt}
                    </td>
                    <td className={styles.textRight}>
                      <div className={`${styles.cellPnl} ${isPositive ? styles.positive : styles.negative}`}>
                        {isPositive ? "+" : ""}₹{Math.abs(pos.pnl).toLocaleString()}
                        <span className={styles.pnlPct}>
                          ({isPositive ? "+" : ""}{pos.pnlPct}%)
                        </span>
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
