"use client";

import { useEffect, useState } from "react";
import { Timer } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal } from "../TerminalProviders";
import styles from "../terminal.module.css";

const clock = (sec) => {
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
};

/**
 * Session Telemetry — read-only view of the live paper run.
 * Starting / ending the run lives in the control bar above the workspace,
 * so this widget deliberately carries no action buttons.
 */
export default function SessionControlWidget({ onClose }) {
  const { telemetry } = useTerminal();
  const session = telemetry?.session || {};
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    if (!session.is_active || !session.started_at) return undefined;
    const tick = () => setElapsed(Math.max(0, Math.floor(Date.now() / 1000 - session.started_at)));
    const raf = requestAnimationFrame(tick);
    const t = setInterval(tick, 1000);
    return () => {
      cancelAnimationFrame(raf);
      clearInterval(t);
    };
  }, [session.is_active, session.started_at]);

  const elapsedSeconds = session.is_active ? elapsed : 0;

  return (
    <WidgetFrame
      title="Session Telemetry"
      icon={Timer}
      badge={session.is_active ? "RECORDING" : "STANDBY"}
      onClose={onClose}
    >
      <div className={styles.kvRow}>
        <span className={styles.kvKey}>State</span>
        <span className={`${styles.kvVal} ${session.is_active ? styles.up : styles.muted}`}>
          {session.is_active ? "● RUNNING" : "○ IDLE"}
        </span>
      </div>

      <div className={styles.metricGrid} style={{ margin: "8px 0" }}>
        <div className={styles.metricCard}>
          <div className={styles.metricLabel}>Elapsed</div>
          <div className={styles.metricValue}>{clock(elapsedSeconds)}</div>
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

      <div className={styles.kvRow}>
        <span className={styles.kvKey}>Run ID</span>
        <span className={`${styles.kvVal} ${styles.purple}`}>{session.session_id || "—"}</span>
      </div>

      <div className={`${styles.note} ${styles.muted}`} style={{ marginTop: 8 }}>
        Start / end the live paper run from the control bar above the workspace.
      </div>
    </WidgetFrame>
  );
}
