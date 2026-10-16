"use client";

import { useEffect, useState } from "react";
import { PlayCircle, ShieldAlert, ShieldCheck, RefreshCw, AlertTriangle } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal } from "../TerminalProviders";
import styles from "../terminal.module.css";

const clock = (sec) => {
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
};

export default function SessionControlWidget({ onClose }) {
  const { telemetry, actions } = useTerminal();
  const session = telemetry?.session || {};
  const defense = telemetry?.advisory?.emergency_defense_active;
  const [elapsed, setElapsed] = useState(0);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!session.is_active || !session.started_at) {
      setElapsed(0);
      return undefined;
    }
    const tick = () => setElapsed(Math.max(0, Math.floor(Date.now() / 1000 - session.started_at)));
    tick();
    const t = setInterval(tick, 1000);
    return () => clearInterval(t);
  }, [session.is_active, session.started_at]);

  const run = (fn) => async () => {
    setBusy(true);
    try {
      await fn();
    } finally {
      setBusy(false);
    }
  };

  return (
    <WidgetFrame title="Session Control" icon={PlayCircle} badge={session.is_active ? "RECORDING" : "STANDBY"} onClose={onClose}>
      <div className={styles.metricGrid} style={{ marginBottom: 10 }}>
        <div className={styles.metricCard}>
          <div className={styles.metricLabel}>Elapsed</div>
          <div className={styles.metricValue}>{clock(elapsed)}</div>
        </div>
        <div className={styles.metricCard}>
          <div className={styles.metricLabel}>1m Events</div>
          <div className={styles.metricValue}>{session.events_count || 0}</div>
        </div>
        <div className={styles.metricCard}>
          <div className={styles.metricLabel}>Trades</div>
          <div className={`${styles.metricValue} ${styles.up}`}>{session.trades_count || 0}</div>
        </div>
      </div>

      <div className={`${styles.kvRow}`}>
        <span className={styles.kvKey}>Run ID</span>
        <span className={`${styles.kvVal} ${styles.purple}`}>{session.session_id || "live_paper_standby"}</span>
      </div>

      <div style={{ display: "flex", gap: 8, marginTop: 10, flexWrap: "wrap" }}>
        {!session.is_active ? (
          <button className={styles.stripBtn} disabled={busy} onClick={run(actions.startSession)}>
            <PlayCircle size={14} /> Start Run
          </button>
        ) : (
          <button className={`${styles.stripBtn} ${styles.stripBtnActive}`} disabled={busy} onClick={run(actions.stopSession)}>
            <PlayCircle size={14} /> Stop &amp; Commit
          </button>
        )}
        <button className={styles.stripBtn} disabled={busy} onClick={run(actions.refresh)}>
          <RefreshCw size={14} /> Refresh
        </button>
      </div>

      <div style={{ display: "flex", gap: 8, marginTop: 8, flexWrap: "wrap" }}>
        {defense ? (
          <button className={styles.stripBtn} disabled={busy} onClick={run(() => actions.toggleDefense(false))}>
            <ShieldCheck size={14} /> Reset Defense
          </button>
        ) : (
          <button className={styles.stripBtn} disabled={busy} onClick={run(() => actions.toggleDefense(true))}>
            <ShieldAlert size={14} /> Arm L4 Defense
          </button>
        )}
        <button className={`${styles.stripBtn} ${styles.stripBtnDanger}`} disabled={busy} onClick={run(actions.emergencyFlatten)}>
          <AlertTriangle size={14} /> Emergency Flatten
        </button>
      </div>
    </WidgetFrame>
  );
}
