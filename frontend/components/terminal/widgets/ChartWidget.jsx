"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { CandlestickChart, RefreshCw, Compass, Maximize2 } from "lucide-react";
import WidgetFrame from "../WidgetFrame";
import { useTerminal, baseAsset } from "../TerminalProviders";
import { API_BASE_URL, api } from "../../../app/lib/api";
import styles from "../terminal.module.css";
import { sma, ema, bollinger, rsi, macd, toLineData, toHistData } from "../indicators";
import { fmtNum } from "../helpers";

const TIMEFRAMES = ["1m", "5m", "15m", "1h"];
const INTERVAL_SEC = { "1m": 60, "5m": 300, "15m": 900, "1h": 3600 };
const FORECAST_REFRESH_MS = 12 * 60 * 1000; // 12-minute auto-refresh (10-15 min cadence)

const LEGEND = [
  { label: "SMA20", color: "#eab308" },
  { label: "SMA50", color: "#60a5fa" },
  { label: "SMA200", color: "#c084fc" },
  { label: "EMA21", color: "#34d399" },
  { label: "BOLL", color: "#94a3b8" },
];

export default function ChartWidget({ onClose }) {
  const { selectedSymbol, telemetry } = useTerminal();
  const [timeframe, setTimeframe] = useState("1m");
  const [candles, setCandles] = useState([]);
  const [source, setSource] = useState("seeded");
  const [forecast, setForecast] = useState(null);
  const [showForecast, setShowForecast] = useState(true);
  const [showDelta, setShowDelta] = useState(true);
  const [orderflow, setOrderflow] = useState(null);
  const [forecastBusy, setForecastBusy] = useState(false);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState(null);

  const containerRef = useRef(null);
  const chartRef = useRef(null);
  const seriesRef = useRef({});
  const pathwaySeriesRef = useRef([]);
  const priceLinesRef = useRef([]);
  const lwRef = useRef(null);
  const lastLegendRef = useRef(null);
  const candleMapRef = useRef(new Map());
  const autoFittedKeyRef = useRef("");
  const loadingMoreRef = useRef(false);
  const noMoreHistoryRef = useRef(false);
  const earliestTimeRef = useRef(null);

  const mergeCandles = useCallback((incoming) => {
    if (!incoming || incoming.length === 0) return false;
    const prevEarliest = earliestTimeRef.current;
    const map = candleMapRef.current;
    let added = false;
    for (const c of incoming) {
      const existing = map.get(c.time);
      if (!existing || existing.close !== c.close || existing.high !== c.high || existing.low !== c.low || existing.volume !== c.volume) {
        map.set(c.time, c);
        added = true;
      }
    }
    if (!added && prevEarliest !== null) return false;
    const sorted = Array.from(map.values()).sort((a, b) => a.time - b.time);
    earliestTimeRef.current = sorted.length ? sorted[0].time : null;
    setCandles(sorted);
    return true;
  }, []);

  // ── Reset history buffer when symbol or timeframe changes ───────────────
  useEffect(() => {
    candleMapRef.current = new Map();
    earliestTimeRef.current = null;
    noMoreHistoryRef.current = false;
    loadingMoreRef.current = false;
    autoFittedKeyRef.current = "";
    setCandles([]);
  }, [selectedSymbol, timeframe]);

  // ── Fetch latest candles (interval + symbol aware, preserves history) ───
  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const data = await api.get(
          `/trading/telemetry/candles/${selectedSymbol}?interval=${timeframe}&limit=1000`
        );
        if (!alive) return;
        mergeCandles(data?.candles || []);
        setSource(data?.source || "live");
      } catch {
        // keep existing history on transient error
      }
    };
    load();
    const t = setInterval(load, 5000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [selectedSymbol, timeframe, mergeCandles]);

  // ── Lazy-load older candles when user zooms/pans near the left edge ─────
  const loadOlderCandles = useCallback(async () => {
    const earliest = earliestTimeRef.current;
    if (!earliest || loadingMoreRef.current || noMoreHistoryRef.current) return;
    loadingMoreRef.current = true;
    try {
      const data = await api.get(
        `/trading/telemetry/candles/${selectedSymbol}?interval=${timeframe}&limit=1000&end_time=${earliest - 1}`
      );
      const older = data?.candles || [];
      if (older.length === 0) {
        noMoreHistoryRef.current = true;
        return;
      }
      const beforeCount = candleMapRef.current.size;
      mergeCandles(older);
      const addedCount = candleMapRef.current.size - beforeCount;
      if (addedCount === 0) {
        noMoreHistoryRef.current = true;
      } else if (chartRef.current) {
        // Keep the user's viewport locked to the same candles after prepending
        const lr = chartRef.current.timeScale().getVisibleLogicalRange();
        if (lr) {
          chartRef.current.timeScale().setVisibleLogicalRange({
            from: lr.from + addedCount,
            to: lr.to + addedCount,
          });
        }
      }
    } catch {
      // ignore transient error
    } finally {
      loadingMoreRef.current = false;
    }
  }, [selectedSymbol, timeframe, mergeCandles]);

  const resetToOgView = useCallback(() => {
    if (!chartRef.current) return;
    const total = candleMapRef.current.size;
    if (total > 0) {
      chartRef.current.timeScale().setVisibleLogicalRange({
        from: Math.max(0, total - 85),
        to: total + 12,
      });
    } else {
      chartRef.current.timeScale().fitContent();
    }
  }, []);

  // ── Fetch live volume-adaptive prediction pathways (12-min refresh) ─────
  const loadForecast = useCallback(
    async (force = false) => {
      setForecastBusy(true);
      try {
        const data = await api.get(
          `/trading/telemetry/forecast/${selectedSymbol}?interval=${timeframe}&refresh=${force ? "true" : "false"}`
        );
        setForecast(data?.available ? data : null);
      } catch {
        setForecast(null);
      } finally {
        setForecastBusy(false);
      }
    },
    [selectedSymbol, timeframe]
  );

  useEffect(() => {
    loadForecast(false);
    const t = setInterval(() => loadForecast(true), FORECAST_REFRESH_MS);
    return () => clearInterval(t);
  }, [loadForecast]);

  // ── Fetch per-symbol order flow (1m Volume Delta bars, OBI, CVD, sweeps) ─
  useEffect(() => {
    let alive = true;
    const loadOrderflow = async () => {
      try {
        const data = await api.get(
          `/trading/telemetry/orderflow/${selectedSymbol}?bars=240`
        );
        if (alive && data) setOrderflow(data);
      } catch {
        // keep last snapshot on transient error
      }
    };
    loadOrderflow();
    const t = setInterval(loadOrderflow, 5000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [selectedSymbol]);

  // ── Create the chart once (lightweight-charts is client-only) ───────────
  useEffect(() => {
    let disposed = false;
    let observer = null;

    (async () => {
      try {
        const lw = await import("lightweight-charts");
        if (disposed || !containerRef.current) return;
        lwRef.current = lw;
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
          timeScale: {
            borderColor: "rgba(173,0,33,0.2)",
            timeVisible: true,
            secondsVisible: false,
            rightOffset: 16,
            fixLeftEdge: false,
            fixRightEdge: false,
          },
          handleScroll: {
            mouseWheel: true,
            pressedMouseMove: true,
            horzTouchDrag: true,
            vertTouchDrag: true,
          },
          handleScale: {
            mouseWheel: true,
            pinch: true,
            axisPressedMouseMove: true,
          },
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
        const deltaHist = chart.addSeries(HistogramSeries, {
          priceFormat: { type: "volume" },
          priceLineVisible: false,
          lastValueVisible: true,
        }, 3);

        chartRef.current = chart;
        seriesRef.current = {
          candles: candleSeries, volume, sma20, sma50, sma200, ema21, bbUpper, bbLower,
          rsi: rsiSeries, macdLine, macdSignal, macdHist, deltaHist,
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
      pathwaySeriesRef.current = [];
      priceLinesRef.current = [];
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

    // Only auto-fit once per (symbol, timeframe) load so personal zoom/pan sticks
    const fitKey = `${selectedSymbol}:${timeframe}`;
    if (autoFittedKeyRef.current !== fitKey) {
      chartRef.current?.timeScale().setVisibleLogicalRange({
        from: Math.max(0, candles.length - 85),
        to: candles.length + 12,
      });
      autoFittedKeyRef.current = fitKey;
    }

    const last = {
      rsi: rsi(closes, 14).slice(-1)[0],
      macd: m.hist.slice(-1)[0],
    };
    lastLegendRef.current = last;
  }, [candles, ready, selectedSymbol, timeframe]);

  // ── Subscribe to pan/zoom so left-edge scrolling backfills continuously ─
  useEffect(() => {
    const chart = chartRef.current;
    if (!ready || !chart) return;
    const ts = chart.timeScale();
    const onRange = (lr) => {
      if (lr && lr.from < 30) {
        loadOlderCandles();
      }
    };
    ts.subscribeVisibleLogicalRangeChange(onRange);
    return () => {
      ts.unsubscribeVisibleLogicalRangeChange(onRange);
    };
  }, [ready, loadOlderCandles]);

  // ── Shared helper to update forming candle from any live tick ───────────
  const applyLivePrice = useCallback(
    (price, tsSec) => {
      const s = seriesRef.current;
      if (!ready || !s.candles || !price || price <= 0) return;
      const map = candleMapRef.current;
      if (map.size === 0) return;

      const sec = INTERVAL_SEC[timeframe] || 60;
      const nowSec = Math.floor(tsSec || Date.now() / 1000);
      const bucket = Math.floor(nowSec / sec) * sec;
      const prev = map.get(bucket);
      const lastBar = prev || Array.from(map.values()).slice(-1)[0];
      if (!lastBar) return;

      const updated = prev
        ? {
            time: bucket,
            open: prev.open,
            high: Math.max(prev.high, price),
            low: Math.min(prev.low, price),
            close: price,
            volume: prev.volume || 0,
          }
        : {
            time: bucket,
            open: lastBar.close,
            high: Math.max(lastBar.close, price),
            low: Math.min(lastBar.close, price),
            close: price,
            volume: 0,
          };
      map.set(bucket, updated);
      s.candles.update({
        time: updated.time,
        open: updated.open,
        high: updated.high,
        low: updated.low,
        close: updated.close,
      });
    },
    [ready, timeframe]
  );

  // ── Fast ~150ms SSE tick stream from data-service/Kafka ─────────────────
  useEffect(() => {
    if (!ready || typeof window === "undefined") return undefined;
    const token = localStorage.getItem("access_token");
    const url = `${API_BASE_URL}/trading/stream/ticks${token ? `?token=${token}` : ""}`;
    let source = null;
    try {
      source = new EventSource(url);
      source.onmessage = (event) => {
        try {
          const payload = JSON.parse(event.data);
          const px = payload?.prices?.[selectedSymbol];
          if (px && px > 0) {
            applyLivePrice(px, payload.ts);
          }
        } catch {
          // ignore malformed frames
        }
      };
    } catch {
      // fallback to 1s telemetry stream below
    }
    return () => {
      if (source) source.close();
    };
  }, [ready, selectedSymbol, applyLivePrice]);

  // ── Fallback 1s SSE telemetry update on the forming candle ──────────────
  const livePrice = telemetry?.incoming_data?.latest_prices?.[selectedSymbol];
  const liveOrderflow = telemetry?.incoming_data?.orderflow?.[selectedSymbol] || orderflow;
  useEffect(() => {
    applyLivePrice(livePrice, telemetry?.timestamp);
  }, [livePrice, telemetry?.timestamp, applyLivePrice]);

  // ── Sync Volume Delta histogram pane with orderflow bars + live cvd_1m ──
  useEffect(() => {
    const s = seriesRef.current;
    if (!ready || !s.deltaHist) return;
    s.deltaHist.applyOptions({ visible: showDelta });
    if (!showDelta) return;

    const bars = orderflow?.bars || [];
    if (bars.length > 0) {
      s.deltaHist.setData(
        bars.map((b) => ({
          time: b.time,
          value: b.delta,
          color: b.delta >= 0 ? "rgba(52,211,153,0.8)" : "rgba(248,113,113,0.8)",
        }))
      );
    }
    if (liveOrderflow && typeof liveOrderflow.cvd_1m === "number") {
      const nowBucket = Math.floor((telemetry?.timestamp || Date.now() / 1000) / 60) * 60;
      const lastBarTime = bars.length ? bars[bars.length - 1].time : 0;
      if (nowBucket >= lastBarTime) {
        s.deltaHist.update({
          time: nowBucket,
          value: liveOrderflow.cvd_1m,
          color: liveOrderflow.cvd_1m >= 0 ? "rgba(52,211,153,0.85)" : "rgba(248,113,113,0.85)",
        });
      }
    }
  }, [ready, showDelta, orderflow, liveOrderflow, telemetry?.timestamp]);

  // ── Auto-roll forecast when bars advance (>=4) or price breaks out ──────
  const lastCandle = candles.length ? candles[candles.length - 1] : null;
  const activeClose = (livePrice && livePrice > 0) ? livePrice : lastCandle?.close;
  useEffect(() => {
    if (!forecast || !lastCandle || forecastBusy) return;
    const originTime = forecast.pathways?.[0]?.points?.[0]?.time;
    const sec = INTERVAL_SEC[timeframe] || 60;
    const barsElapsed = originTime ? Math.floor((lastCandle.time - originTime) / sec) : 0;
    const ntHi = forecast.no_trade_zone?.high;
    const ntLo = forecast.no_trade_zone?.low;
    let brokeOut = false;
    if (activeClose != null) {
      if (forecast.direction === "LONG") {
        brokeOut =
          (forecast.stop_loss != null && activeClose <= forecast.stop_loss) ||
          (forecast.take_profit != null && activeClose >= forecast.take_profit);
      } else if (forecast.direction === "SHORT") {
        brokeOut =
          (forecast.stop_loss != null && activeClose >= forecast.stop_loss) ||
          (forecast.take_profit != null && activeClose <= forecast.take_profit);
      } else {
        brokeOut =
          (ntHi != null && activeClose > ntHi * 1.0015) ||
          (ntLo != null && activeClose < ntLo * 0.9985);
      }
    }

    if (barsElapsed >= 4 || brokeOut) {
      loadForecast(false);
    }
  }, [lastCandle?.time, activeClose, forecast, forecastBusy, timeframe, loadForecast]);

  // Determine which scenario (UP / SIDEWAYS / DOWN) is tracking live price in real time
  const activeScenario = (() => {
    if (!forecast || activeClose == null || !forecast.current_price) return null;
    const delta = activeClose - forecast.current_price;
    const threshold = (forecast.atr || forecast.current_price * 0.002) * 0.25;
    if (delta > threshold) return "UP";
    if (delta < -threshold) return "DOWN";
    return "SIDEWAYS";
  })();

  // ── Render volume-adaptive pathways + Trade/No-Trade/SL zones ───────────
  useEffect(() => {
    const chart = chartRef.current;
    const candleSeries = seriesRef.current?.candles;
    const lw = lwRef.current;
    if (!ready || !chart || !candleSeries || !lw) return;

    // Clear previous pathway line series
    for (const ps of pathwaySeriesRef.current) {
      try {
        chart.removeSeries(ps);
      } catch {
        // ignore if already removed
      }
    }
    pathwaySeriesRef.current = [];

    // Clear previous zone / stop-loss price lines
    for (const pl of priceLinesRef.current) {
      try {
        candleSeries.removePriceLine(pl);
      } catch {
        // ignore
      }
    }
    priceLinesRef.current = [];

    if (!showForecast || !forecast || !forecast.pathways?.length) return;

    const { LineSeries, LineStyle } = lw;
    const SCENARIO_RGB = {
      UP: "52,211,153",
      SIDEWAYS: "251,191,36",
      DOWN: "248,113,113",
    };

    // Pick the median-ending path inside the real-time activeScenario to highlight
    const targetScenario = activeScenario || (forecast.direction === "LONG" ? "UP" : forecast.direction === "SHORT" ? "DOWN" : "SIDEWAYS");
    const matching = forecast.pathways.filter((p) => p.scenario === targetScenario);
    const sortedMatching = [...matching].sort(
      (a, b) => (a.points?.[a.points.length - 1]?.value || 0) - (b.points?.[b.points.length - 1]?.value || 0)
    );
    const highlightedId = sortedMatching.length ? sortedMatching[Math.floor(sortedMatching.length / 2)].id : null;

    for (const path of forecast.pathways) {
      const isHighlighted = highlightedId != null ? path.id === highlightedId : path.is_primary;
      const inActiveCone = path.scenario === targetScenario;
      const rgb =
        SCENARIO_RGB[path.scenario] ||
        (forecast.direction === "LONG"
          ? "52,211,153"
          : forecast.direction === "SHORT"
          ? "248,113,113"
          : "251,191,36");
      const alpha = isHighlighted
        ? 1.0
        : inActiveCone
        ? Math.min(0.6, 0.28 + (path.weight || 0.25) * 0.45)
        : 0.16;
      const ps = chart.addSeries(
        LineSeries,
        {
          color: `rgba(${rgb},${alpha.toFixed(2)})`,
          lineWidth: isHighlighted ? 2 : 1,
          lineStyle: LineStyle.Solid,
          priceLineVisible: false,
          lastValueVisible: isHighlighted,
          crosshairMarkerVisible: isHighlighted,
        },
        0
      );
      ps.setData(path.points);
      pathwaySeriesRef.current.push(ps);
    }

    const addLine = (price, color, title, lineStyle = LineStyle.Dashed, lineWidth = 1) => {
      if (price == null || !Number.isFinite(Number(price))) return;
      const pl = candleSeries.createPriceLine({
        price: Number(price),
        color,
        lineWidth,
        lineStyle,
        axisLabelVisible: true,
        title,
      });
      priceLinesRef.current.push(pl);
    };

    // Stop Loss (always rendered clearly)
    addLine(forecast.stop_loss, "#f87171", "SL", LineStyle.Dashed, 2);

    // Take Profit
    if (forecast.take_profit != null) {
      addLine(forecast.take_profit, "#34d399", "TP", LineStyle.Dashed, 1);
    }

    // Trade Zone boundaries
    if (forecast.trade_zone) {
      addLine(forecast.trade_zone.high, "rgba(52,211,153,0.7)", "TRADE HI", LineStyle.Dotted, 1);
      addLine(forecast.trade_zone.low, "rgba(52,211,153,0.7)", "TRADE LO", LineStyle.Dotted, 1);
    }

    // No-Trade Zone boundaries
    if (forecast.no_trade_zone) {
      addLine(forecast.no_trade_zone.high, "rgba(251,191,36,0.65)", "NO-TRADE HI", LineStyle.SparseDotted, 1);
      addLine(forecast.no_trade_zone.low, "rgba(251,191,36,0.65)", "NO-TRADE LO", LineStyle.SparseDotted, 1);
    }
  }, [forecast, showForecast, ready, activeScenario]);

  const lastRsi = lastLegendRef.current?.rsi;
  const lastMacd = lastLegendRef.current?.macd;
  const obiVal = liveOrderflow?.obi;
  const cvd5mSlope = liveOrderflow?.cvd_5m_slope;
  const activeDivergence = liveOrderflow?.divergence;
  const latestSweep = liveOrderflow?.recent_sweeps?.length
    ? liveOrderflow.recent_sweeps[liveOrderflow.recent_sweeps.length - 1]
    : null;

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
          <button
            type="button"
            className={`${styles.tfBtn} ${showForecast ? styles.tfBtnActive : ""}`}
            onClick={() => setShowForecast((v) => !v)}
            title="Toggle volume-adaptive live prediction pathways and Trade/No-Trade/SL zones"
          >
            <Compass size={11} style={{ display: "inline", marginRight: 3, verticalAlign: "-1px" }} />
            PREDICT
          </button>
          <button
            type="button"
            className={`${styles.tfBtn} ${showDelta ? styles.tfBtnActive : ""}`}
            onClick={() => setShowDelta((v) => !v)}
            title="Toggle per-candle Volume Delta (buy - sell) sub-pane"
          >
            DELTA
          </button>
          <button
            type="button"
            className={styles.tfBtn}
            disabled={forecastBusy}
            onClick={() => loadForecast(true)}
            title="Refresh live pathways now (auto-refreshes every 12 min)"
          >
            <RefreshCw size={11} style={{ display: "inline", verticalAlign: "-1px" }} />
          </button>
          <button
            type="button"
            className={styles.tfBtn}
            onClick={resetToOgView}
            title="Reset to OG View (fit all loaded candles and forecast)"
          >
            <Maximize2 size={11} style={{ display: "inline", marginRight: 3, verticalAlign: "-1px" }} />
            OG VIEW
          </button>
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

        {showForecast && forecast ? (
          <div className={styles.legendRow} style={{ gap: 10, paddingBottom: 4 }}>
            <span
              className={`${styles.pill} ${
                forecast.direction === "LONG"
                  ? styles.pillGreen
                  : forecast.direction === "SHORT"
                  ? styles.pillRed
                  : styles.pillMuted
              }`}
            >
              {forecast.direction} · {forecast.pathway_count} PATHS · {forecast.horizon_bars || 8}B (RVOL {fmtNum(forecast.rvol, 2)}x)
            </span>
            {forecast.scenario_probs ? (
              <span className={`${styles.note} ${styles.muted}`}>
                <span className={styles.up}>↑{Math.round((forecast.scenario_probs.up || 0) * 100)}%</span>{" "}
                <span className={styles.amber}>→{Math.round((forecast.scenario_probs.sideways || 0) * 100)}%</span>{" "}
                <span className={styles.down}>↓{Math.round((forecast.scenario_probs.down || 0) * 100)}%</span>
                {activeScenario ? (
                  <>
                    {" · "}
                    <strong
                      className={
                        activeScenario === "UP" ? styles.up : activeScenario === "DOWN" ? styles.down : styles.amber
                      }
                    >
                      TRACKING {activeScenario}
                    </strong>
                  </>
                ) : null}
              </span>
            ) : null}
            {forecast.trade_zone ? (
              <span className={`${styles.note} ${styles.up}`}>
                Trade: ${fmtNum(forecast.trade_zone.low, 2)}–${fmtNum(forecast.trade_zone.high, 2)}
              </span>
            ) : (
              <span className={`${styles.note} ${styles.amber}`}>No-Trade Regime</span>
            )}
            <span className={`${styles.note} ${styles.amber}`}>
              No-Trade: ${fmtNum(forecast.no_trade_zone?.low, 2)}–${fmtNum(forecast.no_trade_zone?.high, 2)}
            </span>
            <span className={`${styles.note} ${styles.down}`}>SL: ${fmtNum(forecast.stop_loss, 2)}</span>
            {forecast.take_profit != null ? (
              <span className={`${styles.note} ${styles.up}`}>
                TP: ${fmtNum(forecast.take_profit, 2)}
                {forecast.risk_reward ? ` (${fmtNum(forecast.risk_reward, 2)}R)` : ""}
              </span>
            ) : null}
            <span className={`${styles.note} ${styles.muted}`} style={{ marginLeft: "auto" }}>
              12m refresh
            </span>
          </div>
        ) : null}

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
          {showDelta ? (
            <span className={styles.legendItem}>
              <span className={styles.legendSwatch} style={{ background: "#34d399" }} />
              VOL DELTA
            </span>
          ) : null}
          {typeof obiVal === "number" ? (
            <span
              className={`${styles.pill} ${
                obiVal > 0.05 ? styles.pillGreen : obiVal < -0.05 ? styles.pillRed : styles.pillMuted
              }`}
              title="L2 Order Book Imbalance (top 5 levels)"
            >
              OBI {obiVal >= 0 ? "+" : ""}{fmtNum(obiVal, 2)}
            </span>
          ) : null}
          {typeof cvd5mSlope === "number" ? (
            <span
              className={`${styles.pill} ${
                cvd5mSlope > 0.05 ? styles.pillGreen : cvd5mSlope < -0.05 ? styles.pillRed : styles.pillMuted
              }`}
              title="Rolling 5m Cumulative Volume Delta slope"
            >
              CVD 5m {cvd5mSlope >= 0 ? "+" : ""}{fmtNum(cvd5mSlope, 2)}
            </span>
          ) : null}
          {activeDivergence ? (
            <span
              className={`${styles.pill} ${
                activeDivergence === "BULLISH_ABSORPTION" ? styles.pillGreen : styles.pillRed
              }`}
            >
              {activeDivergence.replace("_", " ")}
            </span>
          ) : null}
          {latestSweep ? (
            <span
              className={`${styles.pill} ${
                latestSweep.side === "BULLISH_SWEEP" ? styles.pillGreen : styles.pillRed
              }`}
              title={`Aggressive ${latestSweep.ratio}x sweep (${latestSweep.count} prints)`}
            >
              {latestSweep.side.replace("_", " ")}
            </span>
          ) : null}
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
