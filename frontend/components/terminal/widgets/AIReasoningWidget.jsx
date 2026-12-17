"use client";

import { useState } from "react";
import { Brain, Sparkles, RefreshCw, ShieldCheck, Check, X } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal, baseAsset } from "../TerminalProviders";
import styles from "../terminal.module.css";
import { fmtNum, fmtUsd } from "../helpers";

function signalPill(signal) {
  if (signal === "BUY" || signal === "LONG") return styles.pillGreen;
  if (signal === "SELL" || signal === "SHORT") return styles.pillRed;
  return styles.pillMuted;
}

export default function AIReasoningWidget({ onClose }) {
  const { telemetry, selectedSymbol, actions } = useTerminal();
  const active = !!telemetry?.session?.is_active;
  const ai = telemetry?.ai_reasoning || {};
  const advisor = telemetry?.advisor || {};
  const isAdvisorMode = advisor.mode !== "AUTO";
  const pendingProposals = advisor.pending || [];
  const deliberations = ai.recent_deliberations || [];
  const latest =
    [...deliberations].reverse().find((d) => d.symbol === selectedSymbol) ||
    ai.latest_deliberation ||
    null;
  const [busy, setBusy] = useState(false);
  const [proposeBusy, setProposeBusy] = useState(false);
  const [confirmBusyId, setConfirmBusyId] = useState(null);

  const trigger = async () => {
    setBusy(true);
    try {
      await actions.evaluateAI(selectedSymbol);
    } finally {
      setBusy(false);
    }
  };

  const askAdvisor = async () => {
    setProposeBusy(true);
    try {
      await actions.requestAdvisorProposal(selectedSymbol, "15m", 2500);
    } finally {
      setProposeBusy(false);
    }
  };

  const handleConfirm = async (proposalId, approved) => {
    setConfirmBusyId(proposalId);
    try {
      await actions.confirmAdvisorProposal(proposalId, approved);
    } finally {
      setConfirmBusyId(null);
    }
  };

  const audit = deliberations.slice(-10).reverse();
  const conf = latest?.confidence ?? 0.5;

  return (
    <WidgetFrame
      title={`AI Advisor · ${baseAsset(selectedSymbol)}`}
      icon={Brain}
      badge={isAdvisorMode ? `ADVISOR${pendingProposals.length ? ` · ${pendingProposals.length}` : ""}` : active ? latest?.degradation_level || "AUTO" : "IDLE"}
      onClose={onClose}
    >
      <div style={{ display: "flex", gap: 6, marginBottom: 10 }}>
        <button
          type="button"
          className={styles.stripBtn}
          disabled={proposeBusy}
          onClick={askAdvisor}
          style={{ flex: 1 }}
          title="Ask AI Advisor to build a complete trade plan with entry, SL, TP, Trade/No-Trade zones (places NO trade)"
        >
          {proposeBusy ? <RefreshCw size={13} /> : <ShieldCheck size={13} />} Ask AI Advisor
        </button>
        <button
          type="button"
          className={styles.stripBtn}
          disabled={busy}
          onClick={trigger}
          style={{ flex: 1 }}
          title="Trigger an immediate multi-agent CoT evaluation (with live Order Flow & Volume)"
        >
          {busy ? <RefreshCw size={13} /> : <Sparkles size={13} />} CoT Deliberation
        </button>
      </div>

      {pendingProposals.length > 0 ? (
        <div style={{ marginBottom: 10, display: "flex", flexDirection: "column", gap: 8 }}>
          {pendingProposals.map((p) => {
            const isBusy = confirmBusyId === p.proposal_id;
            const of = p.orderflow_summary || telemetry?.incoming_data?.orderflow?.[p.symbol] || null;
            const latestSweep = of?.recent_sweeps?.length
              ? of.recent_sweeps[of.recent_sweeps.length - 1]
              : null;
            return (
              <div
                key={p.proposal_id}
                className={styles.cotBox}
                style={{ borderColor: "rgba(251,191,36,0.45)", background: "rgba(251,191,36,0.05)" }}
              >
                <div className={styles.cotHead}>
                  <span className={`${styles.pill} ${signalPill(p.direction)}`}>
                    PROPOSAL: {p.direction} {baseAsset(p.symbol)}
                  </span>
                  <span className={`${styles.note} ${styles.amber}`}>AWAITING YES</span>
                </div>

                <div className={styles.kvRow}>
                  <span className={styles.kvKey}>Entry / Size</span>
                  <span className={styles.kvVal}>
                    {fmtUsd(p.entry_price)} · {fmtUsd(p.notional_usd, 0)} ({fmtNum(p.quantity, 4)})
                  </span>
                </div>
                <div className={styles.kvRow}>
                  <span className={styles.kvKey}>Stop Loss / Risk</span>
                  <span className={`${styles.kvVal} ${styles.down}`}>
                    {fmtUsd(p.stop_loss)} (-{fmtUsd(p.max_risk_usd)})
                  </span>
                </div>
                <div className={styles.kvRow}>
                  <span className={styles.kvKey}>Take Profit / Reward</span>
                  <span className={`${styles.kvVal} ${styles.up}`}>
                    {p.take_profit != null ? `${fmtUsd(p.take_profit)} (+${fmtUsd(p.expected_reward_usd)})` : "—"}
                    {p.risk_reward != null ? ` · ${fmtNum(p.risk_reward, 2)}R` : ""}
                  </span>
                </div>
                {p.trade_zone ? (
                  <div className={styles.kvRow}>
                    <span className={styles.kvKey}>Trade Zone</span>
                    <span className={`${styles.kvVal} ${styles.up}`}>
                      {fmtUsd(p.trade_zone.low)} – {fmtUsd(p.trade_zone.high)}
                    </span>
                  </div>
                ) : null}
                {p.no_trade_zone ? (
                  <div className={styles.kvRow}>
                    <span className={styles.kvKey}>No-Trade Zone</span>
                    <span className={`${styles.kvVal} ${styles.amber}`}>
                      {fmtUsd(p.no_trade_zone.low)} – {fmtUsd(p.no_trade_zone.high)}
                    </span>
                  </div>
                ) : null}
                <div className={styles.kvRow}>
                  <span className={styles.kvKey}>Pathways / Conf</span>
                  <span className={styles.kvVal}>
                    {p.pathway_count} paths (RVOL {fmtNum(p.rvol, 2)}x) · {(p.confidence * 100).toFixed(0)}% · Kelly {(p.kelly_fraction || 0).toFixed(2)}x
                  </span>
                </div>
                {of ? (
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 6, marginBottom: 4 }}>
                    <span
                      className={`${styles.pill} ${
                        (of.obi || 0) > 0.05 ? styles.pillGreen : (of.obi || 0) < -0.05 ? styles.pillRed : styles.pillMuted
                      }`}
                    >
                      OBI {(of.obi || 0) >= 0 ? "+" : ""}{fmtNum(of.obi || 0, 2)}
                    </span>
                    <span
                      className={`${styles.pill} ${
                        (of.cvd_5m_slope || 0) > 0.05 ? styles.pillGreen : (of.cvd_5m_slope || 0) < -0.05 ? styles.pillRed : styles.pillMuted
                      }`}
                    >
                      CVD 5m {(of.cvd_5m_slope || 0) >= 0 ? "+" : ""}{fmtNum(of.cvd_5m_slope || 0, 2)}
                    </span>
                    <span className={`${styles.pill} ${styles.pillMuted}`}>
                      BUY {Math.round((of.buy_ratio ?? 0.5) * 100)}%
                    </span>
                    {of.divergence ? (
                      <span
                        className={`${styles.pill} ${
                          of.divergence === "BULLISH_ABSORPTION" ? styles.pillGreen : styles.pillRed
                        }`}
                      >
                        {of.divergence.replace("_", " ")}
                      </span>
                    ) : null}
                    {latestSweep ? (
                      <span
                        className={`${styles.pill} ${
                          latestSweep.side === "BULLISH_SWEEP" ? styles.pillGreen : styles.pillRed
                        }`}
                      >
                        {latestSweep.side.replace("_", " ")}
                      </span>
                    ) : null}
                  </div>
                ) : null}
                <div className={styles.cotText} style={{ marginTop: 6, marginBottom: 8 }}>
                  &ldquo;{p.reasoning}&rdquo;
                </div>

                <div style={{ display: "flex", gap: 6 }}>
                  <button
                    type="button"
                    className={styles.sideBuy}
                    style={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center", gap: 4, padding: "6px 8px" }}
                    disabled={isBusy || !active}
                    onClick={() => handleConfirm(p.proposal_id, true)}
                    title={active ? "Confirm YES and execute this paper trade" : "Start live paper session first to execute"}
                  >
                    <Check size={13} /> YES — EXECUTE
                  </button>
                  <button
                    type="button"
                    className={styles.sideSell}
                    style={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center", gap: 4, padding: "6px 8px" }}
                    disabled={isBusy}
                    onClick={() => handleConfirm(p.proposal_id, false)}
                  >
                    <X size={13} /> NO — DISMISS
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      ) : null}

      {!active && latest ? (
        <div className={`${styles.note} ${styles.muted}`} style={{ marginBottom: 8 }}>
          Session ended — showing the last run. Start a fresh run to resume deliberation.
        </div>
      ) : null}

      {latest ? (
        <div className={styles.cotBox}>
          <div className={styles.cotHead}>
            <span className={`${styles.pill} ${signalPill(latest.signal)}`}>SIGNAL: {latest.signal || "HOLD"}</span>
            <span className={`${styles.note} ${styles.purple}`}>
              {latest.degradation_level || "L0_FULL_AI"}
              {latest.timestamp ? ` · ${Math.max(0, Math.floor(Date.now() / 1000 - latest.timestamp))}s ago` : ""}
            </span>
          </div>
          <div className={styles.cotText}>&ldquo;{latest.reasoning || "Advisory regime verified."}&rdquo;</div>
          <div className={styles.confBar}>
            <div className={styles.factorTop}>
              <span>Consensus confidence</span>
              <span className={styles.up}>{(conf * 100).toFixed(0)}%</span>
            </div>
            <div className={styles.confTrack}>
              <div className={styles.confFill} style={{ width: `${Math.max(8, conf * 100)}%` }} />
            </div>
          </div>
          <div className={styles.kvRow} style={{ marginTop: 8 }}>
            <span className={styles.kvKey}>Sentiment contribution</span>
            <span className={`${styles.kvVal} ${(latest.sentiment_score || 0) >= 0 ? styles.up : styles.down}`}>
              {(latest.sentiment_score || 0).toFixed(2)}
            </span>
          </div>
          <div className={styles.kvRow}>
            <span className={styles.kvKey}>Kelly risk multiplier</span>
            <span className={`${styles.kvVal} ${styles.purple}`}>{(latest.risk_multiplier || 1).toFixed(2)}x</span>
          </div>
        </div>
      ) : (
        <div className={`${styles.note} ${styles.muted}`} style={{ marginBottom: 10 }}>
          {active ? "No deliberation yet — trigger one above." : "Session idle — start live paper trading to begin AI deliberation."}
        </div>
      )}

      <div className={styles.auditList}>
        {audit.length ? (
          audit.map((d, i) => (
            <div key={i} className={styles.auditItem}>
              <div className={styles.auditTop}>
                <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                  <span className={`${styles.pill} ${signalPill(d.signal)}`}>{d.signal}</span>
                  <strong className={styles.mono}>{baseAsset(d.symbol)}</strong>
                </div>
                <span className={`${styles.note}`}>
                  conf <span className={styles.up}>{((d.confidence || 0.5) * 100).toFixed(0)}%</span>
                </span>
              </div>
              <div className={styles.auditText}>{d.reasoning}</div>
            </div>
          ))
        ) : (
          <div className={`${styles.note} ${styles.muted}`}>Audit trail empty.</div>
        )}
      </div>
    </WidgetFrame>
  );
}
