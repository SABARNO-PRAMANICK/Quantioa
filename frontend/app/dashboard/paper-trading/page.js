"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import GridLayout from "react-grid-layout";
import "react-grid-layout/css/styles.css";
import "react-resizable/css/styles.css";
import {
  Search,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  AlertTriangle,
  Activity,
} from "lucide-react";

import { TerminalProvider, useTerminal, SYMBOLS, baseAsset } from "../../../components/terminal/TerminalProviders";
import ControlBar from "../../../components/terminal/ControlBar";
import { WIDGETS, DEFAULT_LAYOUT, DEFAULT_ENABLED, widgetById } from "../../../components/terminal/widgetRegistry";
import styles from "../../../components/terminal/terminal.module.css";

const LAYOUT_KEY = "terminal:paper-trading:layout:v5";
const ENABLED_KEY = "terminal:paper-trading:enabled:v5";

const CITIES = [
  { code: "NY", tz: "America/New_York" },
  { code: "MIL", tz: "Europe/Rome" },
  { code: "LDN", tz: "Europe/London" },
  { code: "TYO", tz: "Asia/Tokyo" },
];

function useClock() {
  const [now, setNow] = useState(null);
  useEffect(() => {
    const raf = requestAnimationFrame(() => setNow(new Date()));
    const t = setInterval(() => setNow(new Date()), 1000);
    return () => {
      cancelAnimationFrame(raf);
      clearInterval(t);
    };
  }, []);
  return now;
}

function StatusStrip() {
  const { connected, transport, telemetry, symbols, selectedSymbol, setSelectedSymbol, actions } = useTerminal();
  const now = useClock();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);

  const defense = telemetry?.advisory?.emergency_defense_active;
  const lastTick = (telemetry?.incoming_data?.recent_ticks || []).find(
    (t) => t.symbol === selectedSymbol
  );
  const matches = (symbols || SYMBOLS).filter((s) =>
    baseAsset(s).toLowerCase().includes(query.trim().toLowerCase())
  );

  return (
    <div className={styles.strip}>
      <div className={styles.brand}>
        <span className={styles.brandDot} />
        QUANTIOA<span style={{ opacity: 0.5 }}>TERMINAL</span>
      </div>

      <div className={styles.clockGroup}>
        {CITIES.map((c) => (
          <div key={c.code} className={styles.clock}>
            <span className={styles.clockCity}>{c.code}</span>
            <span className={styles.clockTime}>
              {now
                ? now.toLocaleTimeString("en-GB", { timeZone: c.tz, hour12: false })
                : "--:--:--"}
            </span>
          </div>
        ))}
      </div>

      <div className={styles.searchBox} style={{ position: "relative" }}>
        <Search size={14} className={styles.muted} />
        <input
          className={styles.searchInput}
          placeholder="search symbol…"
          value={query}
          onFocus={() => setOpen(true)}
          onBlur={() => setTimeout(() => setOpen(false), 150)}
          onChange={(e) => {
            setQuery(e.target.value);
            setOpen(true);
          }}
        />
        {open && matches.length ? (
          <div className={styles.searchDrop}>
            {matches.map((s) => (
              <button
                key={s}
                type="button"
                className={styles.searchItem}
                onMouseDown={() => {
                  setSelectedSymbol(s);
                  setQuery("");
                  setOpen(false);
                }}
              >
                {baseAsset(s)}
              </button>
            ))}
          </div>
        ) : null}
      </div>

      <div className={styles.feedChips}>
        <span className={styles.feedChip}>
          <span className={`${styles.feedDot} ${connected ? "" : styles.feedDotOff}`} />
          HYPERLIQUID {connected ? "LIVE" : "OFFLINE"}
        </span>
        <span className={styles.feedChip}>
          <span className={`${styles.feedDot} ${transport === "sse" ? "" : styles.feedDotWarn}`} />
          {transport === "sse" ? "SSE STREAM" : transport === "poll" ? "POLLING" : "CONNECTING"}
        </span>
        <span className={styles.feedChip}>
          <Activity size={11} /> {lastTick?.latency_ms != null ? `${lastTick.latency_ms} ms` : "—"}
        </span>
      </div>

      <div className={styles.stripActions}>
        <button type="button" className={styles.stripBtn} onClick={() => actions.refresh()}>
          <RefreshCw size={13} />
        </button>
        {defense ? (
          <button type="button" className={styles.stripBtn} onClick={() => actions.toggleDefense(false)}>
            <ShieldCheck size={13} /> Reset Defense
          </button>
        ) : (
          <button type="button" className={styles.stripBtn} onClick={() => actions.toggleDefense(true)}>
            <ShieldAlert size={13} /> Arm L4
          </button>
        )}
        <button
          type="button"
          className={`${styles.stripBtn} ${styles.stripBtnDanger}`}
          onClick={actions.emergencyFlatten}
        >
          <AlertTriangle size={13} /> FLATTEN
        </button>
      </div>
    </div>
  );
}

function WidgetRail({ enabled, toggle, onReset }) {
  return (
    <div className={styles.rail}>
      <div className={styles.railTitle}>Add Widget</div>
      {WIDGETS.map((w, i) => {
        const isOn = enabled.includes(w.id);
        return (
          <button
            key={w.id}
            type="button"
            className={`${styles.railItem} ${isOn ? styles.railItemActive : ""}`}
            onClick={() => toggle(w.id)}
            title={isOn ? "Remove from workspace" : "Add to workspace"}
          >
            <span className={styles.railKey}>{i + 1}</span>
            <w.icon size={13} />
            <span className={styles.railLabel}>{w.label}</span>
          </button>
        );
      })}
      <button type="button" className={styles.railReset} onClick={onReset}>
        <RotateCcw size={12} /> RESET LAYOUT
      </button>
    </div>
  );
}

function TerminalShell() {
  const { message } = useTerminal();
  const [mounted, setMounted] = useState(false);
  const [width, setWidth] = useState(0);
  const containerRef = useRef(null);

  const [enabled, setEnabled] = useState(DEFAULT_ENABLED);
  const [layoutMap, setLayoutMap] = useState(() =>
    Object.fromEntries(DEFAULT_LAYOUT.map((l) => [l.i, { ...l }]))
  );

  // Restore persisted layout / enabled set.
  useEffect(() => {
    const restore = setTimeout(() => {
      try {
        const rawLayout = localStorage.getItem(LAYOUT_KEY);
        if (rawLayout) {
          const parsed = JSON.parse(rawLayout);
          const map = Object.fromEntries(DEFAULT_LAYOUT.map((l) => [l.i, { ...l }]));
          parsed.forEach((l) => {
            if (map[l.i]) map[l.i] = { ...map[l.i], x: l.x, y: l.y, w: l.w, h: l.h };
          });
          setLayoutMap(map);
        }
        const rawEnabled = localStorage.getItem(ENABLED_KEY);
        if (rawEnabled) {
          const ids = JSON.parse(rawEnabled).filter((id) => widgetById(id));
          if (ids.length) setEnabled(ids);
        }
      } catch {
        /* ignore corrupt storage */
      }
    }, 0);
    return () => clearTimeout(restore);
  }, []);

  const persistLayout = useCallback((map) => {
    try {
      localStorage.setItem(
        LAYOUT_KEY,
        JSON.stringify(Object.entries(map).map(([i, v]) => ({ i, ...v })))
      );
    } catch {
      /* ignore */
    }
  }, []);

  const persistEnabled = useCallback((ids) => {
    try {
      localStorage.setItem(ENABLED_KEY, JSON.stringify(ids));
    } catch {
      /* ignore */
    }
  }, []);

  const measure = useCallback(() => {
    if (containerRef.current) {
      const w = containerRef.current.offsetWidth;
      if (w > 0) setWidth(w);
    }
  }, []);

  useEffect(() => {
    const t = setTimeout(() => {
      setMounted(true);
      requestAnimationFrame(measure);
    }, 0);
    window.addEventListener("resize", measure);
    return () => {
      clearTimeout(t);
      window.removeEventListener("resize", measure);
    };
  }, [measure]);

  const toggle = useCallback(
    (id) => {
      setEnabled((prev) => {
        const next = prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id];
        persistEnabled(next);
        return next;
      });
    },
    [persistEnabled]
  );

  const reset = useCallback(() => {
    const map = Object.fromEntries(DEFAULT_LAYOUT.map((l) => [l.i, { ...l }]));
    setLayoutMap(map);
    setEnabled(DEFAULT_ENABLED);
    persistLayout(map);
    persistEnabled(DEFAULT_ENABLED);
  }, [persistLayout, persistEnabled]);

  const gridLayout = useMemo(
    () =>
      enabled.map((id) => {
        const w = widgetById(id);
        const pos = layoutMap[id] || w.layout;
        return { i: id, x: pos.x, y: pos.y, w: pos.w, h: pos.h, minW: w.layout.minW, minH: w.layout.minH };
      }),
    [enabled, layoutMap]
  );

  const onLayoutChange = useCallback(
    (newLayout) => {
      setLayoutMap((prev) => {
        const merged = { ...prev };
        newLayout.forEach((l) => {
          merged[l.i] = { x: l.x, y: l.y, w: l.w, h: l.h };
        });
        persistLayout(merged);
        return merged;
      });
    },
    [persistLayout]
  );

  return (
    <div className={styles.terminal}>
      <StatusStrip />
      <ControlBar />

      {message ? (
        <div className={`${styles.toast} ${message.type === "success" ? styles.toastOk : styles.toastErr}`}>
          {message.text}
        </div>
      ) : null}

      <div className={styles.workspace}>
        <WidgetRail enabled={enabled} toggle={toggle} onReset={reset} />

        <div className={styles.gridArea} ref={containerRef}>
          {mounted && width > 0 ? (
            <GridLayout
              className="terminal-layout"
              layout={gridLayout}
              cols={12}
              rowHeight={36}
              width={width}
              margin={[8, 6]}
              draggableHandle=".widgetDragHandle"
              onLayoutChange={onLayoutChange}
            >
              {enabled.map((id) => {
                const w = widgetById(id);
                const Widget = w.component;
                return (
                  <div key={id}>
                    <Widget onClose={() => toggle(id)} />
                  </div>
                );
              })}
            </GridLayout>
          ) : (
            <div className={styles.empty}>Loading terminal layout…</div>
          )}
        </div>
      </div>
    </div>
  );
}

export default function PaperTradingTerminalPage() {
  return (
    <TerminalProvider>
      <TerminalShell />
    </TerminalProvider>
  );
}
