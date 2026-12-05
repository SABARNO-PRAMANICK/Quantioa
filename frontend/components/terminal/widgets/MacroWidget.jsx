"use client";

import { Globe2, Unlock } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal, baseAsset } from "../TerminalProviders";
import styles from "../terminal.module.css";
import { readerSentiment, normalizeSentiment, fmtNum, ago } from "../helpers";

const FACTORS = [
  ["on_chain_flows", "On-chain flows"],
  ["global_macro", "Global macro"],
  ["regulatory", "Regulatory"],
  ["defi_ecosystem", "DeFi ecosystem"],
  ["derivatives_positioning", "Derivatives positioning"],
];

function FactorBar({ label, score }) {
  const pct = Math.min(100, Math.abs(score) * 100);
  const color = score >= 0 ? "#10b981" : "#ef4444";
  return (
    <div className={styles.factorRow}>
      <div className={styles.factorTop}>
        <span>{label}</span>
        <span className={score >= 0 ? styles.up : styles.down}>{fmtNum(score, 2)}</span>
      </div>
      <div className={styles.factorTrack}>
        <div className={styles.factorFill} style={{ width: `${pct}%`, background: color }} />
      </div>
    </div>
  );
}

export default function MacroWidget({ onClose }) {
  const { telemetry, selectedSymbol, sentimentBySymbol, news, actions } = useTerminal();
  const sent = normalizeSentiment(readerSentiment(sentimentBySymbol, selectedSymbol));
  const g = news?.global || {};
  const gate = telemetry?.inactivity_gate || {};
  const cal = telemetry?.execution?.shadow_calibration || {};
  const horizons = sent?.time_horizons || {};
  const composite = sent?.score ?? 0;
  const factors = sent?.factors || {};

  return (
    <WidgetFrame title="Macro & Sentiment Engine" icon={Globe2} badge={baseAsset(selectedSymbol)} onClose={onClose}>
      <div className={styles.quoteHead} style={{ marginBottom: 8 }}>
        <div>
          <div className={styles.metricLabel}>Composite sentiment</div>
          <div className={`${styles.metricValue} ${composite >= 0 ? styles.up : styles.down}`}>
            {fmtNum(composite, 2)}
          </div>
        </div>
        <div style={{ textAlign: "right" }}>
          <span className={`${styles.pill} ${sent ? (sent.stale ? styles.pillAmber : styles.pillGreen) : styles.pillMuted}`}>
            {sent ? (sent.stale ? "STALE" : "FRESH") : "NO CACHE"}
          </span>
          <div className={`${styles.note} ${styles.muted}`} style={{ marginTop: 4 }}>
            age {sent ? ago(sent.ageSeconds) : "—"} · conf {sent ? fmtNum((sent.confidence || 0) * 100, 0) : "—"}%
          </div>
        </div>
      </div>

      {sent?.summary ? <div className={styles.sentSummary}>{sent.summary}</div> : null}

      <div style={{ display: "grid", gap: 0 }}>
        {FACTORS.map(([key, label]) => (
          <FactorBar key={key} label={label} score={factors[key]?.score ?? 0} />
        ))}
      </div>

      <div style={{ marginTop: 10 }}>
        <div className={`${styles.note} ${styles.muted}`} style={{ marginBottom: 4 }}>Time horizons</div>
        <div className={styles.kvRow}>
          <span className={styles.kvKey}>Intraday (1h–4h)</span>
          <span className={styles.kvVal}>{fmtNum(horizons.intraday_tape_1h_4h?.score, 2)}</span>
        </div>
        <div className={styles.kvRow}>
          <span className={styles.kvKey}>Session (24h)</span>
          <span className={styles.kvVal}>{fmtNum(horizons.session_24h?.score, 2)}</span>
        </div>
        <div className={styles.kvRow}>
          <span className={styles.kvKey}>Macro (72h)</span>
          <span className={styles.kvVal}>{fmtNum(horizons.macro_72h?.score, 2)}</span>
        </div>
      </div>

      <div style={{ marginTop: 10 }}>
        <div className={`${styles.note} ${styles.muted}`} style={{ marginBottom: 4 }}>
          Global / geopolitical (free multi-source)
        </div>
        <div className={styles.kvRow}>
          <span className={styles.kvKey}>Geo score</span>
          <span className={`${styles.kvVal} ${g.geo_score >= 0 ? styles.up : styles.down}`}>
            {g.geo_score == null ? "—" : `${fmtNum(g.geo_score, 2)} · ${g.tone_label}`}
          </span>
        </div>
        <div className={styles.kvRow}>
          <span className={styles.kvKey}>Headline tone avg</span>
          <span className={`${styles.kvVal} ${g.tone_avg >= 0 ? styles.up : styles.down}`}>{fmtNum(g.tone_avg, 3)}</span>
        </div>
        <div className={styles.kvRow}>
          <span className={styles.kvKey}>News breadth</span>
          <span className={styles.kvVal}>
            {g.positive ?? "—"}↑ / {g.negative ?? "—"}↓ · {g.article_count ?? "—"} articles
          </span>
        </div>
        <div className={styles.kvRow}>
          <span className={styles.kvKey}>Fear &amp; Greed</span>
          <span className={styles.kvVal}>
            {g.fear_greed == null ? "—" : `${g.fear_greed} (${g.fear_greed_label})`}
          </span>
        </div>
        <div className={styles.kvRow}>
          <span className={styles.kvKey}>BTC dominance</span>
          <span className={`${styles.kvVal} ${styles.purple}`}>
            {g.btc_dominance == null ? "—" : `${fmtNum(g.btc_dominance, 1)}%`}
          </span>
        </div>
      </div>

      <div style={{ marginTop: 10 }}>
        <div className={`${styles.note} ${styles.muted}`} style={{ marginBottom: 4 }}>Execution physics</div>
        <div className={styles.kvRow}>
          <span className={styles.kvKey}>Inactivity gate</span>
          <span className={styles.kvVal}>
            {gate.is_entry_allowed ? (
              <span className={styles.up}>ENTRIES ACTIVE</span>
            ) : (
              <button type="button" className={styles.presetBtn} onClick={actions.resetGate}>
                <Unlock size={11} /> Chop frozen — reset
              </button>
            )}
          </span>
        </div>
        <div className={styles.kvRow}>
          <span className={styles.kvKey}>ADX threshold</span>
          <span className={styles.kvVal}>{fmtNum(gate.adx_threshold, 1)}</span>
        </div>
        <div className={styles.kvRow}>
          <span className={styles.kvKey}>Modeled slippage</span>
          <span className={`${styles.kvVal} ${styles.up}`}>{fmtNum(cal.mean_slippage_modeled_bps, 1)} bps</span>
        </div>
        <div className={styles.kvRow}>
          <span className={styles.kvKey}>L1 reference slippage</span>
          <span className={`${styles.kvVal} ${styles.purple}`}>{fmtNum(cal.mean_slippage_ref_bps, 1)} bps</span>
        </div>
        <div className={styles.kvRow}>
          <span className={styles.kvKey}>Pessimism margin</span>
          <span className={`${styles.kvVal} ${styles.up}`}>{fmtNum(cal.mean_error_bps, 1)} bps</span>
        </div>
      </div>

      <div className={styles.tagList}>
        {(sent?.catalysts || []).slice(0, 4).map((c, i) => (
          <span key={`c${i}`} className={`${styles.pill} ${styles.pillGreen}`}>{c}</span>
        ))}
        {(sent?.risks || []).slice(0, 4).map((r, i) => (
          <span key={`r${i}`} className={`${styles.pill} ${styles.pillRed}`}>{r}</span>
        ))}
      </div>
    </WidgetFrame>
  );
}
