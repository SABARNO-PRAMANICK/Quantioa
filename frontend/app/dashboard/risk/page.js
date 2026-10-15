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
  const [telemetry, setTelemetry] = useState(null);
  const [flattening, setFlattening] = useState(false);
  const [defenseActive, setDefenseActive] = useState(false);

  useEffect(() => {
    const fetchRiskData = async () => {
      try {
        const [limitsReq, metricsReq, telemReq] = await Promise.allSettled([
          api.get("/risk/limits"),
          api.get("/risk/portfolio-metrics"),
          api.get("/telemetry/overview")
        ]);

        const limits = limitsReq.status === "fulfilled" && limitsReq.value ? limitsReq.value : {};
        const metrics = metricsReq.status === "fulfilled" && metricsReq.value ? metricsReq.value : {};
        if (telemReq.status === "fulfilled" && telemReq.value) {
          setTelemetry(telemReq.value);
          setDefenseActive(telemReq.value?.advisory?.emergency_defense_active || false);
        }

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

  const handleToggleDefense = async () => {
    try {
      const next = !defenseActive;
      await api.post("/emergency/defense", { enabled: next });
      setDefenseActive(next);
    } catch (err) {
      console.error("Failed to toggle defense", err);
    }
  };

  const handleEmergencyFlatten = async () => {
    if (!window.confirm("CONFIRM EMERGENCY FLATTEN: This will cancel all resting orders and close ALL open positions at market!")) return;
    setFlattening(true);
    try {
      await api.post("/emergency/flatten");
      alert("Emergency Flatten successfully executed.");
    } catch (err) {
      console.error("Emergency flatten failed", err);
    } finally {
      setFlattening(false);
    }
  };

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

      {/* Institutional Mission Control — Phase 4 Vault & Inactivity Gate */}
      <motion.div className="grid grid-cols-1 md:grid-cols-3 gap-4 mb-6" variants={itemVariants}>
        {/* Card 1: Two-Tier Vault Engine */}
        <div className="bg-slate-900/80 border border-amber-500/30 rounded-xl p-5 shadow-lg relative overflow-hidden">
          <div className="flex justify-between items-start mb-3">
            <div>
              <span className="text-amber-400 font-mono text-xs font-semibold tracking-wider uppercase">Shielded Treasury</span>
              <h3 className="text-lg font-bold text-white">Two-Tier Vault Engine</h3>
            </div>
            <span className="px-2 py-0.5 rounded text-xs font-mono bg-amber-500/10 text-amber-300 border border-amber-500/20">CPPI 85%</span>
          </div>
          <div className="space-y-2 font-mono text-xs">
            <div className="flex justify-between text-slate-400">
              <span>Protected Floor F_V:</span>
              <span className="text-amber-400 font-bold">${telemetry?.vault?.vault_floor?.toLocaleString() ?? "42,500"}</span>
            </div>
            <div className="flex justify-between text-slate-400">
              <span>Active Cushion C_t:</span>
              <span className="text-emerald-400 font-bold">${telemetry?.vault?.cushion?.toLocaleString() ?? "7,500"}</span>
            </div>
            <div className="flex justify-between text-slate-400">
              <span>CPPI Max Exposure:</span>
              <span className="text-white font-bold">${telemetry?.vault?.cppi_max_exposure?.toLocaleString() ?? "26,250"}</span>
            </div>
            <div className="flex justify-between text-slate-400">
              <span>Active Kelly Scale:</span>
              <span className="text-cyan-400 font-bold">{(telemetry?.vault?.active_kelly ?? 0.25).toFixed(4)}</span>
            </div>
          </div>
        </div>

        {/* Card 2: Low-Volatility Inactivity Gate */}
        <div className="bg-slate-900/80 border border-cyan-500/30 rounded-xl p-5 shadow-lg relative overflow-hidden">
          <div className="flex justify-between items-start mb-3">
            <div>
              <span className="text-cyan-400 font-mono text-xs font-semibold tracking-wider uppercase">Regime Guard</span>
              <h3 className="text-lg font-bold text-white">Inactivity Gate</h3>
            </div>
            <span className={`px-2 py-0.5 rounded text-xs font-mono border ${telemetry?.inactivity_gate?.is_entry_allowed ? "bg-emerald-500/10 text-emerald-400 border-emerald-500/30" : "bg-rose-500/10 text-rose-400 border-rose-500/30"}`}>
              {telemetry?.inactivity_gate?.is_entry_allowed ? "ENTRIES ACTIVE" : "CHOP FROZEN"}
            </span>
          </div>
          <div className="space-y-2 font-mono text-xs">
            <div className="flex justify-between text-slate-400">
              <span>ADX Threshold:</span>
              <span className="text-white font-bold">&gt; {telemetry?.inactivity_gate?.adx_threshold ?? 20.0}</span>
            </div>
            <div className="flex justify-between text-slate-400">
              <span>ATR Rank Threshold:</span>
              <span className="text-white font-bold">&gt; {telemetry?.inactivity_gate?.atr_rank_threshold ?? 30.0}%</span>
            </div>
            <div className="flex justify-between text-slate-400">
              <span>Hysteresis Lockout:</span>
              <span className="text-cyan-300 font-bold">6 Hours (21,600s)</span>
            </div>
            <div className="flex justify-between text-slate-400">
              <span>Recovery Remaining:</span>
              <span className="text-amber-400 font-bold">{telemetry?.inactivity_gate?.recovery_seconds_remaining ?? 0}s</span>
            </div>
          </div>
        </div>

        {/* Card 3: Mission Control Emergency Circuit Breaker */}
        <div className="bg-slate-900/80 border border-rose-500/30 rounded-xl p-5 shadow-lg relative overflow-hidden flex flex-col justify-between">
          <div>
            <div className="flex justify-between items-start mb-3">
              <div>
                <span className="text-rose-400 font-mono text-xs font-semibold tracking-wider uppercase">Mission Control</span>
                <h3 className="text-lg font-bold text-white">Emergency Controls</h3>
              </div>
              <span className={`px-2 py-0.5 rounded text-xs font-mono border ${defenseActive ? "bg-rose-500 text-white border-rose-600 animate-pulse" : "bg-slate-800 text-slate-400 border-slate-700"}`}>
                {defenseActive ? "L4 DEFENSE ON" : "NORMAL"}
              </span>
            </div>
            <p className="text-xs text-slate-400 mb-3">
              Institutional circuit breakers for flash crash defense and instant book liquidation.
            </p>
          </div>
          <div className="flex gap-2">
            <button
              onClick={handleToggleDefense}
              className={`flex-1 py-2 px-3 rounded-lg text-xs font-bold font-mono transition border ${defenseActive ? "bg-emerald-600 hover:bg-emerald-500 text-white border-emerald-400" : "bg-amber-600/80 hover:bg-amber-600 text-white border-amber-500"}`}
            >
              {defenseActive ? "De-arm L4" : "Arm L4 Defense"}
            </button>
            <button
              onClick={handleEmergencyFlatten}
              disabled={flattening}
              className="flex-1 py-2 px-3 rounded-lg text-xs font-bold font-mono bg-rose-600/90 hover:bg-rose-600 text-white border border-rose-500 shadow-rose-900/40 shadow-sm transition disabled:opacity-50"
            >
              {flattening ? "Flattening..." : "EMERGENCY FLATTEN"}
            </button>
          </div>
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
