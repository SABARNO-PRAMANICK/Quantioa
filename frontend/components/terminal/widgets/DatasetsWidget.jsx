"use client";

import { useState } from "react";
import { Database, Eye, X, RefreshCw } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal, baseAsset } from "../TerminalProviders";
import styles from "../terminal.module.css";
import { fmtNum } from "../helpers";

function signalPill(signal) {
  if (signal === "BUY" || signal === "LONG") return styles.pillGreen;
  if (signal === "SELL" || signal === "SHORT") return styles.pillRed;
  return styles.pillMuted;
}

export default function DatasetsWidget({ onClose }) {
  const { telemetry, actions } = useTerminal();
  const datasets = telemetry?.saved_datasets || [];
  const [open, setOpen] = useState(null);
  const [detail, setDetail] = useState(null);
  const [loading, setLoading] = useState(false);
  const [tab, setTab] = useState("trajectory");
  const [showAll, setShowAll] = useState(false);

  const inspect = async (filename) => {
    setOpen(filename);
    setDetail(null);
    setLoading(true);
    setTab("trajectory");
    try {
      setDetail(await actions.fetchDataset(filename));
    } catch {
      setDetail(null);
    } finally {
      setLoading(false);
    }
  };

  const visible = showAll ? datasets : datasets.slice(0, 4);
  const records = detail?.records || [];

  return (
    <WidgetFrame title="Trajectory Datasets" icon={Database} badge={`${datasets.length} RUNS`} onClose={onClose}>
      {datasets.length ? (
        <>
          {visible.map((ds) => (
            <div key={ds.filename} className={styles.datasetRow}>
              <div>
                <div className={styles.datasetName}>
                  <Database size={13} /> {ds.filename}
                </div>
                <div className={styles.datasetMeta}>
                  {ds.size_kb} KB · {new Date(ds.created_at * 1000).toLocaleString()}
                </div>
              </div>
              <button type="button" className={styles.stripBtn} onClick={() => inspect(ds.filename)}>
                <Eye size={13} /> Inspect
              </button>
            </div>
          ))}
          {datasets.length > 4 ? (
            <button type="button" className={styles.presetBtn} onClick={() => setShowAll((s) => !s)}>
              {showAll ? "Show latest 4" : `Show all (${datasets.length})`}
            </button>
          ) : null}
        </>
      ) : (
        <div className={`${styles.note} ${styles.muted}`}>No saved runs in datasets/live_paper/ yet.</div>
      )}

      {open ? (
        <div className={styles.modalOverlay} onClick={() => setOpen(null)}>
          <div className={styles.modal} onClick={(e) => e.stopPropagation()}>
            <div className={styles.modalHead}>
              <div>
                <div style={{ fontSize: "0.85rem", color: "var(--text-primary)" }}>{open}</div>
                <div className={`${styles.note} ${styles.muted}`}>
                  {detail?.total_records ?? 0} events · {detail?.total_trades ?? 0} trades
                </div>
              </div>
              <button type="button" className={styles.widgetBtn} onClick={() => setOpen(null)}>
                <X size={16} />
              </button>
            </div>
            <div className={styles.modalTabs}>
              {["trajectory", "trades", "raw"].map((t) => (
                <button
                  key={t}
                  type="button"
                  className={`${styles.modalTab} ${tab === t ? styles.modalTabActive : ""}`}
                  onClick={() => setTab(t)}
                >
                  {t === "trajectory" ? `Trajectory (${records.length})` : t === "trades" ? `Trades (${detail?.trades?.length || 0})` : "Raw"}
                </button>
              ))}
            </div>
            <div className={styles.modalBody}>
              {loading ? (
                <div className={`${styles.note} ${styles.muted}`}>
                  <RefreshCw size={14} /> Parsing trajectory…</div>
              ) : tab === "raw" ? (
                <pre style={{ fontSize: "0.7rem", color: "#c084fc", whiteSpace: "pre-wrap" }}>
                  {JSON.stringify(detail, null, 2)}
                </pre>
              ) : tab === "trades" ? (
                <table className={styles.table}>
                  <thead>
                    <tr><th>Side</th><th>Entry</th><th>Size</th><th>Slippage</th><th>Kelly</th></tr>
                  </thead>
                  <tbody>
                    {(detail?.trades || []).map((t, i) => (
                      <tr key={i}>
                        <td className={t.side === "BUY" ? styles.up : styles.down}>{t.side}</td>
                        <td>${fmtNum(t.entry_price, 2)}</td>
                        <td>${fmtNum(t.position_size_usd, 2)}</td>
                        <td>{fmtNum(t.predicted_slippage_bps, 2)} bps</td>
                        <td>f* {fmtNum((t.kelly_fraction_used || 0) * 100, 0)}%</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                records.map((r, i) => (
                  <div key={i} className={styles.auditItem} style={{ marginBottom: 6 }}>
                    <div className={styles.auditTop}>
                      <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                        <span className={`${styles.pill} ${styles.pillMuted}`}>#{i + 1}</span>
                        <strong className={styles.mono}>{baseAsset(r.symbol)}</strong>
                        <span className={styles.purple}>${fmtNum(r.price, 2)}</span>
                        <span className={`${styles.pill} ${signalPill(r.signal)}`}>{r.signal}</span>
                      </div>
                      <span className={styles.note}>{r.timestamp_iso || ""}</span>
                    </div>
                    {r.ai_reasoning ? <div className={styles.auditText}>{r.ai_reasoning}</div> : null}
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      ) : null}
    </WidgetFrame>
  );
}
