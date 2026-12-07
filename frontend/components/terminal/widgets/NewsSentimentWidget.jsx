"use client";

import { useState } from "react";
import { Newspaper } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal, SYMBOLS, baseAsset } from "../TerminalProviders";
import styles from "../terminal.module.css";
import { newsSentiment, readerSentiment, normalizeSentiment, fmtNum, fmtPublished, ago } from "../helpers";

const FACTORS = [
  ["on_chain_flows", "On-chain"],
  ["global_macro", "Macro"],
  ["regulatory", "Regulatory"],
  ["defi_ecosystem", "DeFi"],
  ["derivatives_positioning", "Derivatives"],
];

const TABS = ["WORLD", "GLOBAL", ...SYMBOLS.map(baseAsset)];

export default function NewsSentimentWidget({ onClose }) {
  const { news, sentimentBySymbol } = useTerminal();
  const [tab, setTab] = useState("WORLD");

  const tabSymbol = SYMBOLS.find((s) => baseAsset(s) === tab) || null;
  const articles = news?.articles || [];
  const global = news?.global || {};
  const filtered =
    tab === "WORLD"
      ? articles.filter((a) => a.geopolitical)
      : tab === "GLOBAL"
        ? articles
        : articles.filter((a) => (a.symbols || []).includes(tabSymbol));

  const sent = normalizeSentiment(
    tabSymbol ? newsSentiment(news, tabSymbol) || readerSentiment(sentimentBySymbol, tabSymbol) : null
  );

  return (
    <WidgetFrame title="News & Sentiment" icon={Newspaper} badge={`${articles.length} ARTICLES`} onClose={onClose}>
      <div className={styles.newsTabs}>
        {TABS.map((t) => (
          <button
            key={t}
            type="button"
            className={`${styles.newsTab} ${tab === t ? styles.newsTabActive : ""}`}
            onClick={() => setTab(t)}
          >
            {t}
          </button>
        ))}
      </div>

      {global.geo_score != null ? (
        <div className={styles.newsMeta} style={{ marginBottom: 6, flexWrap: "wrap" }}>
          <span className={styles.newsSource}>GEO SCORE</span>
          <span className={`${styles.pill} ${global.geo_score >= 0 ? styles.pillGreen : styles.pillRed}`}>
            {fmtNum(global.geo_score, 2)} · {global.tone_label}
          </span>
          <span className={styles.muted}>
            {global.positive}↑ / {global.negative}↓ · {global.geopolitical_count} geo
          </span>
          <span className={`${styles.pill} ${styles.pillMuted}`} title="Materially relevant vs. filtered-out noise">
            {global.material_count ?? "—"} material / {global.noise_count ?? "—"} noise
          </span>
          {global.fear_greed != null ? (
            <span className={`${styles.pill} ${global.fear_greed >= 50 ? styles.pillGreen : styles.pillRed}`}>
              F&amp;G {global.fear_greed} {global.fear_greed_label}
            </span>
          ) : null}
          {global.btc_dominance != null ? (
            <span className={`${styles.pill} ${styles.pillMuted}`}>BTC.D {fmtNum(global.btc_dominance, 1)}%</span>
          ) : null}
        </div>
      ) : null}

      {news && news.available === false ? (
        <div className={`${styles.note} ${styles.amber}`}>{news.hint || "News feed unavailable."}</div>
      ) : filtered.length ? (
        <div className={styles.newsList}>
          {filtered.slice(0, 24).map((a, i) => (
            <a
              key={i}
              className={styles.newsItem}
              href={a.url || "#"}
              target="_blank"
              rel="noreferrer"
            >
              <div className={styles.newsMeta}>
                <span className={styles.newsSource}>{(a.source || "NEWS").toUpperCase()}</span>
                <span>{fmtPublished(a.published)}</span>
                {(a.symbols || []).map((s) => (
                  <span key={s} className={`${styles.pill} ${styles.pillMuted}`}>{baseAsset(s)}</span>
                ))}
                {a.sentiment_score != null ? (
                  <span className={`${styles.pill} ${a.sentiment_score >= 0 ? styles.pillGreen : styles.pillRed}`}>
                    {fmtNum(a.sentiment_score, 2)}
                  </span>
                ) : null}
                {a.tone ? (
                  <span className={`${styles.pill} ${a.tone > 0 ? styles.pillGreen : styles.pillRed}`}>
                    tone {fmtNum(a.tone, 2)}
                  </span>
                ) : null}
              </div>
              <div className={styles.newsTitle}>{a.title}</div>
            </a>
          ))}
        </div>
      ) : (
        <div className={`${styles.note} ${styles.muted}`} style={{ marginBottom: 8 }}>
          {news ? "No tagged articles for this filter." : "Loading news feed…"}
        </div>
      )}

      {tabSymbol ? (
        <div className={styles.sentPanel}>
          <div className={styles.sentHead}>
            <span className={styles.metricLabel}>{baseAsset(tabSymbol)} sentiment</span>
            <span className={`${styles.pill} ${sent ? (sent.stale ? styles.pillAmber : styles.pillGreen) : styles.pillMuted}`}>
              {sent ? (sent.stale ? "STALE" : "FRESH") : "NO CACHE"}
            </span>
          </div>
          {sent?.available === false || !sent ? (
            <div className={`${styles.note} ${styles.muted}`}>
              No cached sentiment for {baseAsset(tabSymbol)}. Run the deep-research trigger to populate.
            </div>
          ) : (
            <>
              <div className={styles.kvRow}>
                <span className={styles.kvKey}>Composite score</span>
                <span className={`${styles.kvVal} ${(sent.score || 0) >= 0 ? styles.up : styles.down}`}>
                  {fmtNum(sent.score, 2)}
                </span>
              </div>
              <div className={styles.kvRow}>
                <span className={styles.kvKey}>Confidence / age</span>
                <span className={styles.kvVal}>
                  {fmtNum((sent.confidence || 0) * 100, 0)}% · {ago(sent.ageSeconds)}
                </span>
              </div>
              {sent.summary ? <div className={styles.sentSummary}>{sent.summary}</div> : null}
              {FACTORS.map(([key, label]) => {
                const score = sent.factors?.[key]?.score ?? 0;
                return (
                  <div key={key} className={styles.factorRow}>
                    <div className={styles.factorTop}>
                      <span>{label}</span>
                      <span className={score >= 0 ? styles.up : styles.down}>{fmtNum(score, 2)}</span>
                    </div>
                    <div className={styles.factorTrack}>
                      <div
                        className={styles.factorFill}
                        style={{ width: `${Math.min(100, Math.abs(score) * 100)}%`, background: score >= 0 ? "#10b981" : "#ef4444" }}
                      />
                    </div>
                  </div>
                );
              })}
              <div className={styles.tagList}>
                {(sent.catalysts || []).map((c, i) => (
                  <span key={`c${i}`} className={`${styles.pill} ${styles.pillGreen}`}>{c}</span>
                ))}
                {(sent.risks || []).map((r, i) => (
                  <span key={`r${i}`} className={`${styles.pill} ${styles.pillRed}`}>{r}</span>
                ))}
              </div>
            </>
          )}
        </div>
      ) : null}
    </WidgetFrame>
  );
}
