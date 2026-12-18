"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  Activity,
  Brain,
  CandlestickChart,
  Check,
  Compass,
  ExternalLink,
  Layers,
  Play,
  ShieldCheck,
  Square,
  TrendingDown,
  TrendingUp,
  X,
} from "lucide-react";
import { api } from "../lib/api";
import { useTelemetryStream } from "../../components/terminal/useTelemetryStream";
import styles from "./page.module.css";

const SYMBOLS = ["BTC/USDC:USDC", "ETH/USDC:USDC", "SOL/USDC:USDC"];
const baseAsset = (sym) => (sym ? sym.split(":")[0].split("/")[0] : "");

const fmtUsd = (v, digits = 2) => {
  if (v == null || Number.isNaN(Number(v))) return "—";
  return `$${Number(v).toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })}`;
};

const fmtNum = (v, digits = 2) => {
  if (v == null || Number.isNaN(Number(v))) return "—";
  return Number(v).toFixed(digits);
};

const cardStyle = {
  background: "rgba(22, 6, 12, 0.92)",
  border: "1px solid rgba(173, 0, 33, 0.28)",
  borderRadius: "12px",
  padding: "16px 18px",
};

const pillStyle = (color) => ({
  display: "inline-flex",
  alignItems: "center",
  gap: "5px",
  padding: "3px 9px",
  borderRadius: "999px",
  fontSize: "0.72rem",
  fontFamily: "var(--font-mono)",
  fontWeight: 600,
  color,
  border: `1px solid ${color}`,
  background: "rgba(0,0,0,0.25)",
});

const fmtCompactUsd = (v) => {
  if (v == null || Number.isNaN(Number(v))) return "—";
  const n = Number(v);
  if (n >= 1e9) return `$${(n / 1e9).toFixed(2)}B`;
  if (n >= 1e6) return `$${(n / 1e6).toFixed(2)}M`;
  if (n >= 1e3) return `$${(n / 1e3).toFixed(1)}K`;
  return fmtUsd(n, 0);
};

export default function DashboardPage() {
  const router = useRouter();
  const { telemetry, connected, transport } = useTelemetryStream();
  const [markets, setMarkets] = useState({});
  const [topMarkets, setTopMarkets] = useState([]);
  const [forecasts, setForecasts] = useState({});
  const [busy, setBusy] = useState(false);
  const [bannerMsg, setBannerMsg] = useState(null);

  const loadMarketAndForecasts = useCallback(async () => {
    try {
      const mRes = await api.get("/trading/telemetry/markets");
      if (mRes?.markets) setMarkets(mRes.markets);
      if (Array.isArray(mRes?.top_10)) setTopMarkets(mRes.top_10);
    } catch {
      // keep previous market stats
    }

    const entries = await Promise.all(
      SYMBOLS.map(async (sym) => {
        try {
          const fc = await api.get(`/trading/telemetry/forecast/${sym}?interval=1m`);
          return [sym, fc?.available ? fc : null];
        } catch {
          return [sym, null];
        }
      })
    );
    setForecasts(Object.fromEntries(entries));
  }, []);

  useEffect(() => {
    loadMarketAndForecasts();
    const mTimer = setInterval(loadMarketAndForecasts, 3000);
    return () => clearInterval(mTimer);
  }, [loadMarketAndForecasts]);

  const notify = (type, text) => {
    setBannerMsg({ type, text });
    setTimeout(() => setBannerMsg(null), 5000);
  };

  const session = telemetry?.session || {};
  const perf = telemetry?.performance || {};
  const vault = telemetry?.vault || {};
  const advisor = telemetry?.advisor || {};
  const gate = telemetry?.inactivity_gate || {};
  const positions = telemetry?.positions || [];
  const deliberations = telemetry?.ai_reasoning?.recent_deliberations || [];
  const pendingProposals = advisor.pending || [];

  const isSessionActive = !!session.is_active;
  const isAdvisorMode = advisor.mode !== "AUTO";

  const toggleSession = async () => {
    setBusy(true);
    try {
      if (isSessionActive) {
        await api.post("/trading/telemetry/session/stop", {});
        notify("ok", "Live paper trading session stopped.");
      } else {
        await api.post("/trading/telemetry/session/start", { scenario_name: "live_paper" });
        notify("ok", "Fresh live paper trading session started.");
      }
    } catch (err) {
      notify("err", err.message || "Session action failed");
    } finally {
      setBusy(false);
    }
  };

  const toggleAdvisorMode = async () => {
    setBusy(true);
    try {
      const next = isAdvisorMode ? "AUTO" : "ADVISOR";
      await api.post("/trading/telemetry/advisor/mode", { mode: next });
      notify(
        "ok",
        next === "ADVISOR"
          ? "AI Advisor Mode ON — no trade placed without your YES."
          : "Auto Execution Mode ON."
      );
    } catch (err) {
      notify("err", err.message || "Mode switch failed");
    } finally {
      setBusy(false);
    }
  };

  const askAdvisor = async (symbol) => {
    setBusy(true);
    try {
      const res = await api.post("/trading/telemetry/advisor/propose", {
        symbol,
        interval: "1m",
        notional_usd: 2500,
      });
      notify(
        "ok",
        `Advisor prepared ${res?.proposal?.direction || ""} plan for ${baseAsset(symbol)} — review below.`
      );
    } catch (err) {
      notify("err", err.message || "Could not generate advisor proposal");
    } finally {
      setBusy(false);
    }
  };

  const confirmProposal = async (proposalId, approved) => {
    setBusy(true);
    try {
      const res = await api.post("/trading/telemetry/advisor/confirm", {
        proposal_id: proposalId,
        approved,
      });
      if (approved) {
        notify(
          "ok",
          `Executed ${res?.proposal?.side} ${baseAsset(res?.proposal?.symbol)} @ ${fmtUsd(res?.filled_price)}`
        );
      } else {
        notify("ok", "Proposal dismissed — no trade placed.");
      }
    } catch (err) {
      notify("err", err.message || "Confirmation failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className={styles.dashboard}>
      {/* ── Header & Primary Actions ── */}
      <div className={styles.header} style={{ flexWrap: "wrap", gap: 12 }}>
        <div>
          <h1 className={styles.title}>Quant Trade Desk</h1>
          <p className={styles.subtitle}>
            Live Hyperliquid L1 Feed • 3-Scenario Pathway Forecasting • AI Advisor Command Center
          </p>
        </div>

        <div className={styles.headerRight} style={{ flexWrap: "wrap" }}>
          <span className={styles.liveIndicator}>
            <span
              className={styles.pulseDot}
              style={{ color: connected ? "#34d399" : "#f87171", background: "currentColor" }}
            />
            {connected ? `LIVE (${transport.toUpperCase()})` : "CONNECTING…"}
          </span>

          <button
            type="button"
            className={styles.btnReset}
            disabled={busy}
            onClick={toggleAdvisorMode}
            style={{
              borderColor: isAdvisorMode ? "#34d399" : "#f87171",
              color: isAdvisorMode ? "#34d399" : "#f87171",
              display: "inline-flex",
              alignItems: "center",
              gap: 6,
            }}
          >
            <ShieldCheck size={14} />
            {isAdvisorMode ? "ADVISOR MODE" : "AUTO EXEC"}
          </button>

          <button
            type="button"
            className={styles.btnReset}
            disabled={busy}
            onClick={toggleSession}
            style={{
              borderColor: isSessionActive ? "#f87171" : "#34d399",
              color: isSessionActive ? "#f87171" : "#34d399",
              display: "inline-flex",
              alignItems: "center",
              gap: 6,
            }}
          >
            {isSessionActive ? <Square size={13} /> : <Play size={13} />}
            {isSessionActive ? "Stop Paper Session" : "Start Paper Session"}
          </button>

          <Link href="/dashboard/paper-trading" className={styles.btnCta}>
            <span>Open Live Terminal</span>
            <ExternalLink size={15} />
          </Link>
        </div>
      </div>

      {bannerMsg ? (
        <div
          style={{
            ...cardStyle,
            padding: "10px 14px",
            borderColor: bannerMsg.type === "err" ? "#f87171" : "#34d399",
            color: bannerMsg.type === "err" ? "#fca5a5" : "#6ee7b7",
            fontFamily: "var(--font-mono)",
            fontSize: "0.82rem",
          }}
        >
          {bannerMsg.text}
        </div>
      ) : null}

      {/* ── Live Portfolio & Risk KPI Strip ── */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
          gap: 14,
        }}
      >
        <div className={styles.metricCard}>
          <div className={styles.metricHeader}>
            <span className={styles.metricLabel}>Paper Equity</span>
          </div>
          <div className={styles.metricValue}>{fmtUsd(perf.total_equity)}</div>
          <div
            className={`${styles.metricMeta} ${
              (perf.roi_pct || 0) >= 0 ? styles.positive : styles.negative
            }`}
          >
            ROI {perf.roi_pct != null ? `${perf.roi_pct >= 0 ? "+" : ""}${fmtNum(perf.roi_pct)}%` : "—"} · Base{" "}
            {fmtUsd(perf.initial_capital, 0)}
          </div>
        </div>

        <div className={styles.metricCard}>
          <div className={styles.metricHeader}>
            <span className={styles.metricLabel}>Session P&amp;L</span>
          </div>
          <div
            className={styles.metricValue}
            style={{ color: (perf.total_pnl || 0) >= 0 ? "#34d399" : "#f87171" }}
          >
            {fmtUsd(perf.total_pnl)}
          </div>
          <div className={styles.metricMeta} style={{ color: "var(--text-muted)" }}>
            {perf.wins ?? 0}W / {perf.losses ?? 0}L · Win Rate {fmtNum(perf.win_rate, 1)}%
          </div>
        </div>

        <div className={styles.metricCard}>
          <div className={styles.metricHeader}>
            <span className={styles.metricLabel}>CPPI Safe Vault</span>
          </div>
          <div className={styles.metricValue} style={{ color: "#c084fc" }}>
            {fmtUsd(vault.vault_floor)}
          </div>
          <div className={styles.metricMeta} style={{ color: "var(--text-muted)" }}>
            Cushion {fmtUsd(vault.cushion)} · Max DD {fmtNum(perf.max_drawdown_pct, 2)}%
          </div>
        </div>

        <div className={styles.metricCard}>
          <div className={styles.metricHeader}>
            <span className={styles.metricLabel}>Engine &amp; Advisor</span>
          </div>
          <div className={styles.metricValue} style={{ fontSize: "1.25rem" }}>
            {isSessionActive ? "SESSION LIVE" : "STANDBY"}
          </div>
          <div className={styles.metricMeta} style={{ color: "var(--text-muted)" }}>
            {pendingProposals.length} Pending · Gate {gate.is_entry_allowed ? "OPEN" : "CHOP FROZEN"}
          </div>
        </div>
      </div>

      {/* ── Top 10 Cryptocurrencies by Real-Time 24h Volume (Click to Open Chart) ── */}
      <div style={cardStyle}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12, flexWrap: "wrap", gap: 8 }}>
          <h2 style={{ fontSize: "1.05rem", fontWeight: 600, display: "flex", alignItems: "center", gap: 8 }}>
            <CandlestickChart size={17} color="#f87171" /> Top 10 Cryptocurrencies by Real-Time Volume (Hyperliquid L1)
          </h2>
          <span style={{ fontSize: "0.76rem", color: "var(--text-muted)", fontFamily: "var(--font-mono)" }}>
            Click any asset to open its live chart, 10-candle pathways &amp; AI Advisor
          </span>
        </div>

        {topMarkets.length > 0 ? (
          <div style={{ overflowX: "auto" }}>
            <table style={{ width: "100%", borderCollapse: "collapse", fontFamily: "var(--font-mono)", fontSize: "0.82rem" }}>
              <thead>
                <tr style={{ color: "var(--text-muted)", textAlign: "left", borderBottom: "1px solid rgba(173,0,33,0.25)" }}>
                  <th style={{ padding: "8px 10px" }}>#</th>
                  <th style={{ padding: "8px 10px" }}>Asset</th>
                  <th style={{ padding: "8px 10px", textAlign: "right" }}>Mark Price</th>
                  <th style={{ padding: "8px 10px", textAlign: "right" }}>24h Change</th>
                  <th style={{ padding: "8px 10px", textAlign: "right" }}>24h Volume</th>
                  <th style={{ padding: "8px 10px", textAlign: "right" }}>Open Interest</th>
                  <th style={{ padding: "8px 10px", textAlign: "right" }}>Funding (1h)</th>
                  <th style={{ padding: "8px 10px", textAlign: "right" }}>Action</th>
                </tr>
              </thead>
              <tbody>
                {topMarkets.map((row, idx) => {
                  const chg = row.change_24h_pct;
                  const isUp = (chg || 0) >= 0;
                  const livePx = telemetry?.incoming_data?.latest_prices?.[row.symbol] || row.mark;
                  const targetUrl = `/dashboard/paper-trading?symbol=${encodeURIComponent(row.symbol)}`;
                  return (
                    <tr
                      key={row.symbol}
                      onClick={() => router.push(targetUrl)}
                      style={{
                        borderBottom: "1px solid rgba(255,255,255,0.05)",
                        cursor: "pointer",
                        transition: "background 0.15s ease",
                      }}
                      onMouseEnter={(e) => { e.currentTarget.style.background = "rgba(173,0,33,0.12)"; }}
                      onMouseLeave={(e) => { e.currentTarget.style.background = "transparent"; }}
                    >
                      <td style={{ padding: "10px", color: "var(--text-muted)" }}>{idx + 1}</td>
                      <td style={{ padding: "10px", fontWeight: 700, color: "var(--text-primary)" }}>
                        {row.coin} <span style={{ color: "var(--text-muted)", fontWeight: 400 }}>/ USDC</span>
                      </td>
                      <td style={{ padding: "10px", textAlign: "right", fontWeight: 600 }}>{fmtUsd(livePx)}</td>
                      <td style={{ padding: "10px", textAlign: "right", color: isUp ? "#34d399" : "#f87171" }}>
                        {chg != null ? `${isUp ? "+" : ""}${fmtNum(chg, 2)}%` : "—"}
                      </td>
                      <td style={{ padding: "10px", textAlign: "right", fontWeight: 600, color: "#eab308" }}>
                        {fmtCompactUsd(row.day_volume_usd)}
                      </td>
                      <td style={{ padding: "10px", textAlign: "right", color: "var(--text-secondary)" }}>
                        {fmtCompactUsd(row.open_interest_usd || row.open_interest * (livePx || 0))}
                      </td>
                      <td style={{ padding: "10px", textAlign: "right", color: (row.funding || 0) >= 0 ? "#34d399" : "#f87171" }}>
                        {row.funding != null ? `${(row.funding * 100).toFixed(4)}%` : "—"}
                      </td>
                      <td style={{ padding: "10px", textAlign: "right" }}>
                        <Link
                          href={targetUrl}
                          onClick={(e) => e.stopPropagation()}
                          style={{
                            ...pillStyle("#f87171"),
                            textDecoration: "none",
                          }}
                        >
                          Open Chart →
                        </Link>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div style={{ fontSize: "0.82rem", color: "var(--text-muted)", fontFamily: "var(--font-mono)" }}>
            Fetching real-time Hyperliquid L1 volume leaderboard…
          </div>
        )}
      </div>

      {/* ── Pending AI Advisor Confirmations (YES / NO) ── */}
      {pendingProposals.length > 0 ? (
        <div style={{ ...cardStyle, borderColor: "rgba(251, 191, 36, 0.55)" }}>
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              marginBottom: 12,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 8, fontWeight: 600 }}>
              <Brain size={17} color="#fbbf24" />
              <span>AI Advisor Trade Proposals Awaiting Confirmation</span>
            </div>
            <span style={pillStyle("#fbbf24")}>{pendingProposals.length} PENDING</span>
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))", gap: 12 }}>
            {pendingProposals.map((p) => (
              <div
                key={p.proposal_id}
                style={{
                  background: "rgba(0,0,0,0.3)",
                  border: "1px solid rgba(251,191,36,0.3)",
                  borderRadius: 10,
                  padding: 14,
                  display: "flex",
                  flexDirection: "column",
                  gap: 8,
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <strong style={{ fontFamily: "var(--font-mono)" }}>
                    {p.direction} {baseAsset(p.symbol)} ({p.side})
                  </strong>
                  <span style={pillStyle(p.direction === "LONG" ? "#34d399" : "#f87171")}>
                    {(p.confidence * 100).toFixed(0)}% CONF · {p.pathway_count} PATHS
                  </span>
                </div>
                <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.78rem", color: "var(--text-secondary)" }}>
                  Entry {fmtUsd(p.entry_price)} · Size {fmtUsd(p.notional_usd, 0)} · SL{" "}
                  <span style={{ color: "#f87171" }}>{fmtUsd(p.stop_loss)}</span> · TP{" "}
                  <span style={{ color: "#34d399" }}>{fmtUsd(p.take_profit)}</span>{" "}
                  {p.risk_reward ? `(${fmtNum(p.risk_reward, 2)}R)` : ""}
                </div>
                <div style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>{p.reasoning}</div>
                <div style={{ display: "flex", gap: 8, marginTop: 4 }}>
                  <button
                    type="button"
                    className={styles.btnCta}
                    style={{ flex: 1, justifyContent: "center", background: "#059669" }}
                    disabled={busy || !isSessionActive}
                    onClick={() => confirmProposal(p.proposal_id, true)}
                    title={isSessionActive ? "Confirm YES and execute" : "Start Paper Session first"}
                  >
                    <Check size={14} /> YES — EXECUTE
                  </button>
                  <button
                    type="button"
                    className={styles.btnReset}
                    style={{ flex: 1, display: "inline-flex", justifyContent: "center", alignItems: "center", gap: 5 }}
                    disabled={busy}
                    onClick={() => confirmProposal(p.proposal_id, false)}
                  >
                    <X size={14} /> NO — DISMISS
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {/* ── Live Markets & 10-Candle 3-Scenario Pathway Forecasts ── */}
      <div>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
          <h2 style={{ fontSize: "1.05rem", fontWeight: 600, display: "flex", alignItems: "center", gap: 8 }}>
            <Compass size={17} /> Live Markets &amp; 10-Candle Pathway Forecasts
          </h2>
          <Link href="/dashboard/paper-trading" style={{ fontSize: "0.82rem", color: "#f87171", fontFamily: "var(--font-mono)" }}>
            View Interactive Charts →
          </Link>
        </div>

        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))",
            gap: 14,
          }}
        >
          {SYMBOLS.map((sym) => {
            const m = markets[sym] || {};
            const fc = forecasts[sym];
            const livePx = telemetry?.incoming_data?.latest_prices?.[sym] || m.mark;
            const chg = m.change_24h_pct;
            const up = (chg || 0) >= 0;

            return (
              <div key={sym} style={cardStyle}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
                  <div>
                    <div style={{ fontFamily: "var(--font-mono)", fontWeight: 700, fontSize: "1.05rem" }}>
                      {baseAsset(sym)} / USDC
                    </div>
                    <div style={{ fontSize: "0.75rem", color: "var(--text-muted)", fontFamily: "var(--font-mono)" }}>
                      Funding {m.funding != null ? `${(m.funding * 100).toFixed(4)}%` : "—"} · OI{" "}
                      {m.open_interest != null ? fmtNum(m.open_interest, 0) : "—"}
                    </div>
                  </div>
                  <div style={{ textAlign: "right" }}>
                    <div style={{ fontFamily: "var(--font-mono)", fontWeight: 700, fontSize: "1.1rem" }}>
                      {fmtUsd(livePx)}
                    </div>
                    <div
                      style={{
                        fontFamily: "var(--font-mono)",
                        fontSize: "0.78rem",
                        color: up ? "#34d399" : "#f87171",
                        display: "inline-flex",
                        alignItems: "center",
                        gap: 3,
                      }}
                    >
                      {up ? <TrendingUp size={12} /> : <TrendingDown size={12} />}
                      {chg != null ? `${up ? "+" : ""}${fmtNum(chg, 2)}%` : "—"}
                    </div>
                  </div>
                </div>

                {fc ? (
                  <div
                    style={{
                      background: "rgba(0,0,0,0.28)",
                      borderRadius: 8,
                      padding: "10px 12px",
                      fontFamily: "var(--font-mono)",
                      fontSize: "0.76rem",
                      display: "flex",
                      flexDirection: "column",
                      gap: 5,
                      marginBottom: 10,
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                      <span
                        style={pillStyle(
                          fc.direction === "LONG" ? "#34d399" : fc.direction === "SHORT" ? "#f87171" : "#fbbf24"
                        )}
                      >
                        {fc.direction} · {fc.pathway_count} PATHS (RVOL {fmtNum(fc.rvol, 2)}x)
                      </span>
                      {fc.scenario_probs ? (
                        <span>
                          <span style={{ color: "#34d399" }}>↑{Math.round(fc.scenario_probs.up * 100)}%</span>{" "}
                          <span style={{ color: "#fbbf24" }}>→{Math.round(fc.scenario_probs.sideways * 100)}%</span>{" "}
                          <span style={{ color: "#f87171" }}>↓{Math.round(fc.scenario_probs.down * 100)}%</span>
                        </span>
                      ) : null}
                    </div>
                    <div style={{ color: "var(--text-secondary)" }}>
                      SL <span style={{ color: "#f87171" }}>{fmtUsd(fc.stop_loss)}</span>
                      {fc.take_profit ? (
                        <>
                          {" "}
                          · TP <span style={{ color: "#34d399" }}>{fmtUsd(fc.take_profit)}</span>
                          {fc.risk_reward ? ` (${fmtNum(fc.risk_reward, 2)}R)` : ""}
                        </>
                      ) : null}
                    </div>
                    <div style={{ color: "var(--text-muted)" }}>
                      {fc.trade_zone
                        ? `Trade: ${fmtUsd(fc.trade_zone.low)}–${fmtUsd(fc.trade_zone.high)}`
                        : `No-Trade: ${fmtUsd(fc.no_trade_zone?.low)}–${fmtUsd(fc.no_trade_zone?.high)}`}
                    </div>
                  </div>
                ) : (
                  <div style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginBottom: 10 }}>
                    Loading 10-candle pathway forecast…
                  </div>
                )}

                <div style={{ display: "flex", gap: 8 }}>
                  <button
                    type="button"
                    className={styles.btnReset}
                    style={{ flex: 1, fontSize: "0.78rem", padding: "7px 10px" }}
                    disabled={busy}
                    onClick={() => askAdvisor(sym)}
                  >
                    Ask AI Advisor
                  </button>
                  <Link
                    href={`/dashboard/paper-trading?symbol=${encodeURIComponent(sym)}`}
                    className={styles.btnExport}
                    style={{ flex: 1, textAlign: "center", fontSize: "0.78rem", padding: "7px 10px" }}
                  >
                    Open Chart →
                  </Link>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* ── Bottom Row: Open Positions + Latest AI Deliberations ── */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(340px, 1fr))",
          gap: 14,
        }}
      >
        <div style={cardStyle}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
            <h3 style={{ fontSize: "0.95rem", fontWeight: 600, display: "flex", alignItems: "center", gap: 7 }}>
              <Layers size={15} /> Open Paper Positions ({positions.length})
            </h3>
            <Link href="/dashboard/positions" style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>
              All Positions →
            </Link>
          </div>
          {positions.length ? (
            <table style={{ width: "100%", fontFamily: "var(--font-mono)", fontSize: "0.78rem", borderCollapse: "collapse" }}>
              <thead>
                <tr style={{ color: "var(--text-muted)", textAlign: "left" }}>
                  <th style={{ paddingBottom: 6 }}>Asset</th>
                  <th style={{ paddingBottom: 6 }}>Side</th>
                  <th style={{ paddingBottom: 6 }}>Qty</th>
                  <th style={{ paddingBottom: 6 }}>Entry</th>
                  <th style={{ paddingBottom: 6 }}>uPnL</th>
                </tr>
              </thead>
              <tbody>
                {positions.map((p, idx) => (
                  <tr key={idx} style={{ borderTop: "1px solid rgba(255,255,255,0.06)" }}>
                    <td style={{ padding: "6px 0", fontWeight: 600 }}>{baseAsset(p.symbol)}</td>
                    <td style={{ color: p.side === "LONG" ? "#34d399" : "#f87171" }}>{p.side}</td>
                    <td>{fmtNum(p.quantity, 4)}</td>
                    <td>{fmtUsd(p.entry_price)}</td>
                    <td style={{ color: (p.unrealized_pnl || 0) >= 0 ? "#34d399" : "#f87171" }}>
                      {fmtUsd(p.unrealized_pnl)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <div style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>
              No open paper positions. Start a session or ask the AI Advisor above.
            </div>
          )}
        </div>

        <div style={cardStyle}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
            <h3 style={{ fontSize: "0.95rem", fontWeight: 600, display: "flex", alignItems: "center", gap: 7 }}>
              <Activity size={15} /> Recent AI Deliberations
            </h3>
            <Link href="/dashboard/demo" style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>
              Historical Demo →
            </Link>
          </div>
          {deliberations.length ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {deliberations
                .slice(-3)
                .reverse()
                .map((d, idx) => (
                  <div
                    key={idx}
                    style={{
                      background: "rgba(0,0,0,0.25)",
                      borderRadius: 8,
                      padding: "8px 10px",
                      fontSize: "0.78rem",
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", fontFamily: "var(--font-mono)", marginBottom: 3 }}>
                      <strong>
                        {baseAsset(d.symbol)} · {d.signal || "HOLD"}
                      </strong>
                      <span style={{ color: "var(--text-muted)" }}>
                        {((d.confidence || 0.5) * 100).toFixed(0)}% conf · {d.degradation_level || "L0"}
                      </span>
                    </div>
                    <div style={{ color: "var(--text-muted)" }}>{d.reasoning}</div>
                  </div>
                ))}
            </div>
          ) : (
            <div style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>
              No deliberations recorded yet in this session.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
