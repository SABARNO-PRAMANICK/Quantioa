"use client";

import { useState, useEffect } from "react";
import { motion } from "framer-motion";
import { ShieldAlert, Activity, AlertTriangle, CheckCircle } from "lucide-react";
import { api } from "../../lib/api";
import styles from "./page.module.css";

// ── Mock Risk Limits ─────────────────────────────────────────────────────────

const defaultRiskLimits = [
  { name: "Max Drawdown", limit: 20, current: 0, unit: "%", description: "Maximum portfolio drawdown from peak equity" },
  { name: "Position Size", limit: 10, current: 0, unit: "% NAV", description: "Maximum single-position allocation" },
  { name: "Daily Loss Cap", limit: 5000, current: 0, unit: "₹", description: "Maximum net loss allowed per trading day" },
  { name: "Correlation Limit", limit: 0.7, current: 0, unit: "", description: "Maximum inter-position Pearson correlation" },
  { name: "Sector Exposure", limit: 40, current: 0, unit: "%", description: "Maximum portfolio weight in any single sector" },
  { name: "Volatility Gate", limit: 25, current: 0, unit: "VIX", description: "Trading paused when India VIX exceeds threshold" },
];

function getRiskStatus(current, limit) {
  const ratio = current / limit;
  if (ratio >= 0.95) return { status: "breached", color: "#ef4444", label: "BREACHED" };
  if (ratio >= 0.75) return { status: "warning", color: "#f59e0b", label: "WARNING" };
  return { status: "ok", color: "#10b981", label: "OK" };
}

function computeRiskScore(limits) {
  const ratios = limits.map((l) => l.current / l.limit);
  const avgUtilization = ratios.reduce((a, b) => a + b, 0) / ratios.length;
  return Math.round((1 - avgUtilization) * 100);
}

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

export default function RiskPage() {
  const [riskLimits, setRiskLimits] = useState(defaultRiskLimits);

  useEffect(() => {
    const fetchRiskData = async () => {
      try {
        const [limitsReq, metricsReq] = await Promise.allSettled([
          api.get("/risk/limits"),
          api.get("/risk/portfolio-metrics")
        ]);

        const limits = limitsReq.status === "fulfilled" && limitsReq.value ? limitsReq.value : {};
        const metrics = metricsReq.status === "fulfilled" && metricsReq.value ? metricsReq.value : {};

        const eq = metrics.netLiquidity || 0;
        const lossCapAmt = eq * ((limits.max_daily_loss_pct || 2) / 100);
        const currentLossAmt = Math.max(0, -(metrics.dailyPnl || 0));

        const updatedLimits = [
          { name: "Max Drawdown", limit: limits.max_weekly_drawdown_pct || 5, current: metrics.maxDrawdown || 0, unit: "%", description: "Maximum portfolio drawdown from peak equity" },
          { name: "Position Size", limit: limits.position_size_limit_pct || 10, current: 0, unit: "% NAV", description: "Maximum single-position allocation" },
          { name: "Daily Loss Cap", limit: Math.round(lossCapAmt) || 5000, current: Math.round(currentLossAmt), unit: "₹", description: "Maximum net loss allowed per trading day" },
          { name: "Correlation Limit", limit: limits.correlation_limit || 0.7, current: 0.45, unit: "", description: "Maximum inter-position Pearson correlation" },
          { name: "Sector Exposure", limit: limits.sector_exposure_limit_pct || 40, current: 32, unit: "%", description: "Maximum portfolio weight in any single sector" },
          { name: "Volatility Gate", limit: limits.volatility_gate_vix || 25, current: 18, unit: "VIX", description: "Trading paused when India VIX exceeds threshold" },
        ];
        
        setRiskLimits(updatedLimits);
      } catch (err) {
        console.error("Failed to fetch risk data", err);
      }
    };
    fetchRiskData();
  }, []);
  const riskScore = computeRiskScore(riskLimits);
  const scoreColor = riskScore >= 70 ? "#10b981" : riskScore >= 40 ? "#f59e0b" : "#ef4444";
  const scoreLabel = riskScore >= 70 ? "LOW RISK" : riskScore >= 40 ? "MODERATE" : "HIGH RISK";

  return (
    <motion.div
      className={styles.container}
      variants={containerVariants}
      initial="hidden"
      animate="show"
    >
      <motion.div className={styles.pageHeader} variants={itemVariants}>
        <div>
          <h1 className={styles.pageTitle}>Risk Management</h1>
          <p className={styles.pageSubtitle}>
            6-layer risk framework — real-time guardrails on every order.
          </p>
        </div>
      </motion.div>

      {/* Risk Score Gauge */}
      <motion.div className={styles.scorePanel} variants={itemVariants}>
        <div className={styles.scoreLeft}>
          <div className={styles.scoreLabel}>Composite Risk Score</div>
          <div className={styles.scoreBarContainer}>
            <div
              className={styles.scoreBar}
              style={{
                width: `${riskScore}%`,
                background: `linear-gradient(90deg, ${scoreColor}60, ${scoreColor})`,
              }}
            />
          </div>
        </div>
        <div className={styles.scoreRight}>
          <span className={styles.scoreNumber} style={{ color: scoreColor }}>
            {riskScore}
          </span>
          <span className={styles.scoreBadge} style={{ color: scoreColor, borderColor: `${scoreColor}40`, backgroundColor: `${scoreColor}15` }}>
            {scoreLabel}
          </span>
        </div>
      </motion.div>

      {/* Risk Limits */}
      <div className={styles.limitsGrid}>
        {riskLimits.map((limit, idx) => {
          const rs = getRiskStatus(limit.current, limit.limit);
          const pct = Math.min((limit.current / limit.limit) * 100, 100);
          return (
            <motion.div key={idx} className={styles.limitCard} variants={itemVariants}>
              <div className={styles.limitHeader}>
                <h3 className={styles.limitName}>{limit.name}</h3>
                <span
                  className={styles.limitBadge}
                  style={{
                    color: rs.color,
                    background: `${rs.color}15`,
                    borderColor: `${rs.color}30`,
                  }}
                >
                  {rs.status === "ok" ? <CheckCircle size={10} /> : <AlertTriangle size={10} />}
                  {rs.label}
                </span>
              </div>
              <p className={styles.limitDesc}>{limit.description}</p>
              <div className={styles.progressContainer}>
                <div
                  className={styles.progressBar}
                  style={{
                    width: `${pct}%`,
                    backgroundColor: rs.color,
                    boxShadow: `0 0 8px ${rs.color}40`,
                  }}
                />
              </div>
              <div className={styles.limitValues}>
                <span className={styles.limitCurrent}>
                  Current: <strong>{limit.unit === "₹" ? "₹" : ""}{limit.current}{limit.unit === "₹" ? "" : limit.unit ? ` ${limit.unit}` : ""}</strong>
                </span>
                <span className={styles.limitMax}>
                  Limit: {limit.unit === "₹" ? "₹" : ""}{limit.limit}{limit.unit === "₹" ? "" : limit.unit ? ` ${limit.unit}` : ""}
                </span>
              </div>
            </motion.div>
          );
        })}
      </div>
    </motion.div>
  );
}
