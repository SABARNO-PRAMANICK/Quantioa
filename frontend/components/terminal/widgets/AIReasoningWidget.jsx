"use client";

import { useState } from "react";
import { Brain, Sparkles, RefreshCw } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal, baseAsset } from "../TerminalProviders";
import styles from "../terminal.module.css";

function signalPill(signal) {
  if (signal === "BUY" || signal === "LONG") return styles.pillGreen;
  if (signal === "SELL" || signal === "SHORT") return styles.pillRed;
  return styles.pillMuted;
}

export default function AIReasoningWidget({ onClose }) {
  const { telemetry, selectedSymbol, actions } = useTerminal();
  const active = !!telemetry?.session?.is_active;
  const ai = telemetry?.ai_reasoning || {};
  const deliberations = ai.recent_deliberations || [];
  const latest =
    [...deliberations].reverse().find((d) => d.symbol === selectedSymbol) ||
    ai.latest_deliberation ||
    null;
  const [busy, setBusy] = useState(false);

  const trigger = async () => {
    setBusy(true);
    try {
      await actions.evaluateAI(selectedSymbol);
    } finally {
      setBusy(false);
    }
  };

  const audit = deliberations.slice(-10).reverse();
  const conf = latest?.confidence ?? 0.5;

  return (
    <WidgetFrame
      title={`AI Reasoning · ${baseAsset(selectedSymbol)}`}
      icon={Brain}
      badge={active ? latest?.degradation_level || "—" : "IDLE"}
      onClose={onClose}
    >
      <button
        type="button"
        className={styles.stripBtn}
        disabled={busy || !active}
        onClick={trigger}
        style={{ marginBottom: 10 }}
        title={active ? "Trigger an immediate multi-agent evaluation" : "Start the live paper session first"}
      >
        {busy ? <RefreshCw size={13} /> : <Sparkles size={13} />} Trigger CoT Deliberation
      </button>

      {!active && latest ? (
        <div className={`${styles.note} ${styles.muted}`} style={{ marginBottom: 8 }}>
          Session ended — showing the last run. Start a fresh run to resume deliberation.
        </div>
      ) : null}

      {latest ? (
        <div className={styles.cotBox}>
          <div className={styles.cotHead}>
            <span className={`${styles.pill} ${signalPill(latest.signal)}`}>SIGNAL: {latest.signal || "HOLD"}</span>
            <span className={`${styles.note} ${styles.purple}`}>{latest.degradation_level || "L0_FULL_AI"}</span>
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
