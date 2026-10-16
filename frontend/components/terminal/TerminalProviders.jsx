"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../app/lib/api";
import { useTelemetryStream } from "./useTelemetryStream";

export const SYMBOLS = ["BTC/USDC:USDC", "ETH/USDC:USDC", "SOL/USDC:USDC"];

export const baseAsset = (symbol) => (symbol ? symbol.split(":")[0].split("/")[0] : "");

// No synthetic fallbacks: every widget renders honest empty states until the live feed arrives.

const TerminalContext = createContext(null);

export function useTerminal() {
  const ctx = useContext(TerminalContext);
  if (!ctx) throw new Error("useTerminal must be used within TerminalProvider");
  return ctx;
}

export function TerminalProvider({ children }) {
  const { telemetry: streamed, connected, transport } = useTelemetryStream();
  const [selectedSymbol, setSelectedSymbol] = useState(SYMBOLS[0]);
  const [sentimentBySymbol, setSentimentBySymbol] = useState({});
  const [news, setNews] = useState(null);
  const [markets, setMarkets] = useState(null);
  const [message, setMessage] = useState(null);
  const messageTimer = useRef(null);

  const telemetry = streamed;

  const notify = useCallback((type, text) => {
    setMessage({ type, text });
    if (messageTimer.current) clearTimeout(messageTimer.current);
    messageTimer.current = setTimeout(() => setMessage(null), 6000);
  }, []);

  useEffect(() => () => {
    if (messageTimer.current) clearTimeout(messageTimer.current);
  }, []);

  // ── Per-symbol sentiment (low cadence) ──────────────────────────────────
  const loadSentiment = useCallback(async () => {
    const entries = await Promise.all(
      SYMBOLS.map(async (sym) => {
        try {
          const data = await api.get(`/trading/telemetry/sentiment/${sym}`);
          return [sym, data];
        } catch {
          return [sym, null];
        }
      })
    );
    setSentimentBySymbol(Object.fromEntries(entries));
  }, []);

  // ── Aggregated news feed (low cadence) ──────────────────────────────────
  const loadNews = useCallback(async () => {
    try {
      setNews(await api.get("/trading/telemetry/news?limit=40"));
    } catch {
      setNews(null);
    }
  }, []);

  // ── Live 24h market stats (change / funding / OI) ───────────────────────
  const loadMarkets = useCallback(async () => {
    try {
      const data = await api.get("/trading/telemetry/markets");
      setMarkets(data?.markets || null);
    } catch {
      setMarkets(null);
    }
  }, []);

  useEffect(() => {
    const kick = setTimeout(() => {
      loadSentiment();
      loadNews();
      loadMarkets();
    }, 0);
    const s = setInterval(loadSentiment, 30000);
    const n = setInterval(loadNews, 60000);
    const m = setInterval(loadMarkets, 10000);
    return () => {
      clearTimeout(kick);
      clearInterval(s);
      clearInterval(n);
      clearInterval(m);
    };
  }, [loadSentiment, loadNews, loadMarkets]);

  // ── Actions ─────────────────────────────────────────────────────────────
  const actions = useMemo(() => ({
    refresh: () => Promise.all([loadSentiment(), loadNews(), loadMarkets()]),

    startSession: async () => {
      try {
        const res = await api.post("/trading/telemetry/session/start", {
          scenario_name: "live_paper",
        });
        notify("success", `Paper session started — run ${res?.session?.session_id || "live_paper"}`);
      } catch (err) {
        notify("error", `Failed to start session: ${err.message}`);
      }
    },

    stopSession: async () => {
      try {
        const res = await api.post("/trading/telemetry/session/stop", {});
        const path = res?.summary?.parquet_path || "datasets/live_paper/";
        const recs = res?.summary?.total_records || 0;
        notify("success", `Session committed — ${recs} records → ${path}`);
      } catch (err) {
        notify("error", `Failed to stop session: ${err.message}`);
      }
    },

    toggleDefense: async (enable) => {
      try {
        await api.post(enable ? "/trading/emergency/defense" : "/trading/emergency/reset", {});
        notify("success", enable ? "Emergency L4 defense ARMED" : "Emergency defense RESET");
      } catch (err) {
        notify("error", `Action failed: ${err.message}`);
      }
    },

    emergencyFlatten: async () => {
      if (!window.confirm("FLATTEN all paper positions and cancel resting orders?")) return;
      try {
        const res = await api.post("/trading/emergency/flatten", {});
        const n = res?.positions_flattened?.length || 0;
        notify("success", `Emergency flatten — ${res?.orders_cancelled || 0} orders cancelled, ${n} positions closed`);
      } catch (err) {
        notify("error", `Emergency flatten failed: ${err.message}`);
      }
    },

    resetGate: async () => {
      try {
        await api.post("/trading/telemetry/inactivity-gate/reset", {});
        notify("success", "Inactivity gate reset — entries allowed");
      } catch (err) {
        notify("error", `Failed to reset gate: ${err.message}`);
      }
    },

    evaluateAI: async (symbol) => {
      try {
        const res = await api.post("/trading/telemetry/advisory/evaluate", { symbol });
        notify("success", `AI advisory re-evaluated for ${baseAsset(symbol)} (${res?.advisory?.regime || "n/a"})`);
      } catch (err) {
        notify("error", `AI inference failed: ${err.message}`);
      }
    },

    manualOrder: async ({ symbol, side, amount_usd }) => {
      try {
        const res = await api.post("/trading/telemetry/order/manual", {
          symbol,
          side,
          amount_usd: Number(amount_usd),
        });
        notify(
          "success",
          `Paper fill — ${res.side} ${baseAsset(res.symbol)} $${Number(res.amount_usd).toFixed(2)} @ $${Number(res.filled_price).toFixed(2)}`
        );
        return res;
      } catch (err) {
        notify("error", `Manual order failed: ${err.message}`);
        return null;
      }
    },

    fetchDataset: (filename) => api.get(`/trading/telemetry/datasets/${filename}`),
  }), [loadSentiment, loadNews, loadMarkets, notify]);

  const value = useMemo(() => ({
    symbols: SYMBOLS,
    telemetry,
    connected,
    transport,
    selectedSymbol,
    setSelectedSymbol,
    sentimentBySymbol,
    news,
    markets,
    actions,
    message,
    notify,
  }), [
    telemetry, connected, transport, selectedSymbol, sentimentBySymbol, news, markets, actions, message, notify,
  ]);

  return <TerminalContext.Provider value={value}>{children}</TerminalContext.Provider>;
}
