"use client";

import { useEffect, useRef, useState } from "react";
import { CandlestickChart } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal, baseAsset } from "../TerminalProviders";
import { api } from "../../../app/lib/api";
import styles from "../terminal.module.css";
import { sma, ema, bollinger, rsi, macd, toLineData, toHistData } from "../indicators";
import { fmtNum } from "../helpers";

const TIMEFRAMES = ["1m", "5m", "15m", "1h"];

const LEGEND = [
  { label: "SMA20", color: "#eab308" },
  { label: "SMA50", color: "#60a5fa" },
  { label: "SMA200", color: "#c084fc" },
  { label: "EMA21", color: "#34d399" },
  { label: "BOLL", color: "#94a3b8" },
];

export default function ChartWidget({ onClose }) {
  const { selectedSymbol } = useTerminal();
  const [timeframe, setTimeframe] = useState("1m");
  const [candles, setCandles] = useState([]);
  const [source, setSource] = useState("seeded");
  const [ready, setReady] = useState(false);
  const [error, setError] = useState(null);

  const containerRef = useRef(null);
  const chartRef = useRef(null);
  const seriesRef = useRef({});
  const lastLegendRef = useRef(null);

  // ── Fetch candles (interval + symbol aware) ─────────────────────────────
  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const data = await api.get(
          `/trading/telemetry/candles/${selectedSymbol}?interval=${timeframe}&limit=300`
        );
        if (!alive) return;
        setCandles(data?.candles || []);
        setSource(data?.source || "live");
      } catch {
        if (alive) setCandles([]);
      }
    };
    load();
    const t = setInterval(load, 5000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [selectedSymbol, timeframe]);

  // ── Create the chart once (lightweight-charts is client-only) ───────────
  useEffect(() => {
    let disposed = false;
    let observer = null;

    (async () => {
      try {
        const lw = await import("lightweight-charts");
        if (disposed || !containerRef.current) return;
        const { createChart, CandlestickSeries, LineSeries, HistogramSeries, ColorType, LineStyle } = lw;

        const chart = createChart(containerRef.current, {
          width: containerRef.current.clientWidth,
          height: containerRef.current.clientHeight || 320,
          layout: {
            background: { type: ColorType.Solid, color: "transparent" },
            textColor: "rgba(255,240,245,0.55)",
            fontFamily: "Space Mono, monospace",
            fontSize: 10,
          },
          grid: {
            vertLines: { color: "rgba(173,0,33,0.08)" },
            horzLines: { color: "rgba(173,0,33,0.08)" },
          },
          rightPriceScale: { borderColor: "rgba(173,0,33,0.2)" },
          timeScale: { borderColor: "rgba(173,0,33,0.2)", timeVisible: true, secondsVisible: false },
        });

        const candleSeries = chart.addSeries(CandlestickSeries, {
          upColor: "#34d399",
          downColor: "#f87171",
          borderVisible: false,
          wickUpColor: "#34d399",
          wickDownColor: "#f87171",
        }, 0);

        const volume = chart.addSeries(HistogramSeries, {
          priceFormat: { type: "volume" },
          priceScaleId: "vol",
          priceLineVisible: false,
          lastValueVisible: false,
        }, 0);
        chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.86, bottom: 0 } });

        const line = (color, width = 1, dashed = false) =>
          chart.addSeries(LineSeries, {
            color,
            lineWidth: width,
            lineStyle: dashed ? LineStyle.Dashed : LineStyle.Solid,
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
          }, 0);

        const sma20 = line("#eab308");
        const sma50 = line("#60a5fa");
        const sma200 = line("#c084fc");
        const ema21 = line("#34d399");
        const bbUpper = line("rgba(148,163,184,0.55)", 1, true);
        const bbLower = line("rgba(148,163,184,0.55)", 1, true);

        const rsiSeries = chart.addSeries(LineSeries, {
          color: "#c084fc", lineWidth: 1, priceLineVisible: false, lastValueVisible: true,
        }, 1);
        const macdLine = chart.addSeries(LineSeries, {
          color: "#60a5fa", lineWidth: 1, priceLineVisible: false, lastValueVisible: false,
        }, 2);
        const macdSignal = chart.addSeries(LineSeries, {
          color: "#eab308", lineWidth: 1, priceLineVisible: false, lastValueVisible: false,
        }, 2);
        const macdHist = chart.addSeries(HistogramSeries, {
          priceLineVisible: false, lastValueVisible: false,
        }, 2);

        chartRef.current = chart;
        seriesRef.current = {
          candles: candleSeries, volume, sma20, sma50, sma200, ema21, bbUpper, bbLower,
          rsi: rsiSeries, macdLine, macdSignal, macdHist,
        };

        observer = new ResizeObserver(() => {
          if (!containerRef.current || !chartRef.current) return;
          chartRef.current.applyOptions({
            width: containerRef.current.clientWidth,
            height: containerRef.current.clientHeight,
          });
        });
        observer.observe(containerRef.current);

        setReady(true);
      } catch (e) {
        setError(e.message || "chart failed to initialise");
      }
    })();

    return () => {
      disposed = true;
      if (observer) observer.disconnect();
      if (chartRef.current) {
        chartRef.current.remove();
        chartRef.current = null;
        seriesRef.current = {};
      }
      setReady(false);
    };
  }, []);

  // ── Push data into series whenever candles change ───────────────────────
  useEffect(() => {
    const s = seriesRef.current;
    if (!ready || !s.candles || candles.length === 0) return;

    s.candles.setData(
      candles.map((c) => ({ time: c.time, open: c.open, high: c.high, low: c.low, close: c.close }))
    );
    s.volume.setData(
      candles.map((c) => ({
        time: c.time,
        value: c.volume,
        color: c.close >= c.open ? "rgba(16,185,129,0.45)" : "rgba(239,68,68,0.45)",
      }))
    );

    const closes = candles.map((c) => c.close);
    s.sma20.setData(toLineData(candles, sma(closes, 20)));
    s.sma50.setData(toLineData(candles, sma(closes, 50)));
    s.sma200.setData(toLineData(candles, sma(closes, 200)));
    s.ema21.setData(toLineData(candles, ema(closes, 21)));
    const bb = bollinger(closes, 20, 2);
    s.bbUpper.setData(toLineData(candles, bb.upper));
    s.bbLower.setData(toLineData(candles, bb.lower));

    s.rsi.setData(toLineData(candles, rsi(closes, 14)));
    const m = macd(closes);
    s.macdLine.setData(toLineData(candles, m.macdLine));
    s.macdSignal.setData(toLineData(candles, m.signal));
    s.macdHist.setData(toHistData(candles, m.hist, "rgba(16,185,129,0.7)", "rgba(239,68,68,0.7)"));

    chartRef.current?.timeScale().fitContent();

    const last = {
      rsi: rsi(closes, 14).slice(-1)[0],
      macd: m.hist.slice(-1)[0],
    };
    lastLegendRef.current = last;
  }, [candles, ready]);

  const lastRsi = lastLegendRef.current?.rsi;
  const lastMacd = lastLegendRef.current?.macd;

  return (
    <WidgetFrame
      title={`Chart · ${baseAsset(selectedSymbol)}`}
      icon={CandlestickChart}
      badge={source.toUpperCase()}
      onClose={onClose}
      flush
    >
      <div className={styles.chartWrap} style={{ padding: 10 }}>
        <div className={styles.chartToolbar}>
          {TIMEFRAMES.map((tf) => (
            <button
              key={tf}
              type="button"
              className={`${styles.tfBtn} ${timeframe === tf ? styles.tfBtnActive : ""}`}
              onClick={() => setTimeframe(tf)}
            >
              {tf}
            </button>
          ))}
          {candles.length === 0 ? (
            <span className={`${styles.note} ${styles.amber}`} style={{ marginLeft: "auto" }}>
              awaiting live feed / venue backfill…
            </span>
          ) : (
            <span className={`${styles.note} ${styles.muted}`} style={{ marginLeft: "auto" }}>
              RSI {fmtNum(lastRsi, 1)} · MACD {fmtNum(lastMacd, 3)}
            </span>
          )}
        </div>

        <div className={styles.legendRow}>
          {LEGEND.map((l) => (
            <span key={l.label} className={styles.legendItem}>
              <span className={styles.legendSwatch} style={{ background: l.color }} />
              {l.label}
            </span>
          ))}
          <span className={styles.legendItem}>
            <span className={styles.legendSwatch} style={{ background: "#c084fc" }} />
            RSI(14)
          </span>
          <span className={styles.legendItem}>
            <span className={styles.legendSwatch} style={{ background: "#60a5fa" }} />
            MACD
          </span>
        </div>

        {error ? (
          <div className={styles.empty} style={{ height: 220 }}>{error}</div>
        ) : (
          <div ref={containerRef} className={styles.chartCanvas} />
        )}
      </div>
    </WidgetFrame>
  );
}
