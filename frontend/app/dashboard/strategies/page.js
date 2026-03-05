"use client";

import { useState, useEffect } from "react";
import { motion } from "framer-motion";
import {
  Layers, TrendingUp, BarChart3, Pause, Play,
  Settings, AlertTriangle,
} from "lucide-react";
import styles from "./page.module.css";

import { api } from "../../lib/api";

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
  const [strategies, setStrategies] = useState([]);
  const [pendingAction, setPendingAction] = useState(null); // { id, name, action }

  useEffect(() => {
    const fetchStrategies = async () => {
      try {
        const data = await api.get("/trading/strategies");
        if (Array.isArray(data)) setStrategies(data);
      } catch (err) {
        console.error("Failed to fetch strategies", err);
      }
    };
    fetchStrategies();
  }, []);

  const handleToggle = async (id, action) => {
    try {
      await api.post(`/trading/strategies/${id}/config`, { action });
      setStrategies((prev) =>
        prev.map((s) =>
          s.id === id ? { ...s, status: action === "pause" ? "PAUSED" : "ACTIVE" } : s
        )
      );
    } catch (err) {
      console.error(`Failed to ${action} strategy:`, err);
    } finally {
      setPendingAction(null);
    }
  };

  const filtered = filter === "all"
    ? strategies
    : strategies.filter((s) => s.status === filter.toUpperCase());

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
                  <span className={styles.statValue}>{(strat.sharpe || strat.sharpeRatio || 0).toFixed(2)}</span>
                </div>
                <div className={styles.stat}>
                  <span className={styles.statLabel}>Trades</span>
                  <span className={styles.statValue}>{strat.trades || strat.totalTrades || 0}</span>
                </div>
                <div className={styles.stat}>
                  <span className={styles.statLabel}>Max DD</span>
                  <span className={`${styles.statValue} ${styles.negative}`}>{strat.maxDrawdown}%</span>
                </div>
              </div>
              <div className={styles.cardFooter}>
                {strat.lastSignal && (
                  <span className={styles.holdingPeriod}>
                    {strat.lastSignal} · {strat.lastSignalTime || ""}
                  </span>
                )}
                {strat.status === "ACTIVE" ? (
                  <button
                    className={styles.configBtn}
                    style={{ color: "#f59e0b" }}
                    onClick={() => setPendingAction({ id: strat.id, name: strat.name, action: "pause" })}
                  >
                    <Pause size={14} /> Pause
                  </button>
                ) : (
                  <button
                    className={styles.configBtn}
                    style={{ color: "#10b981" }}
                    onClick={() => handleToggle(strat.id, "resume")}
                  >
                    <Play size={14} /> Resume
                  </button>
                )}
              </div>
            </motion.div>
          );
        })}
      </div>

      {/* Confirmation Modal */}
      {pendingAction && (
        <div
          style={{
            position: "fixed", inset: 0,
            background: "rgba(0,0,0,0.6)",
            display: "flex", alignItems: "center", justifyContent: "center",
            zIndex: 1000,
          }}
          onClick={() => setPendingAction(null)}
        >
          <div
            style={{
              background: "#1a1a2e", border: "1px solid rgba(255,255,255,0.1)",
              borderRadius: "12px", padding: "24px 28px", maxWidth: "420px",
              color: "#FFF0F5",
            }}
            onClick={(e) => e.stopPropagation()}
          >
            <h3 style={{ margin: "0 0 12px" }}>Pause Strategy?</h3>
            <p style={{ margin: "0 0 20px", opacity: 0.7, fontSize: "14px" }}>
              Are you sure you want to pause <strong>{pendingAction.name}</strong>?
              Open positions will <strong>NOT</strong> be auto-closed.
            </p>
            <div style={{ display: "flex", gap: "12px", justifyContent: "flex-end" }}>
              <button
                onClick={() => setPendingAction(null)}
                style={{
                  padding: "8px 16px", borderRadius: "8px",
                  background: "transparent", border: "1px solid rgba(255,255,255,0.2)",
                  color: "#FFF0F5", cursor: "pointer",
                }}
              >
                Cancel
              </button>
              <button
                onClick={() => handleToggle(pendingAction.id, pendingAction.action)}
                style={{
                  padding: "8px 16px", borderRadius: "8px",
                  background: "#f59e0b", border: "none",
                  color: "#000", fontWeight: 600, cursor: "pointer",
                }}
              >
                Confirm Pause
              </button>
            </div>
          </div>
        </div>
      )}
    </motion.div>
  );
}
