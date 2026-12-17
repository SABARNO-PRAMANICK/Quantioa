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
  const [topMarkets, setTopMarkets] = useState([]);
  const [message, setMessage] = useState(null);
  const messageTimer = useRef(null);

  // Sync selectedSymbol from ?symbol= on client hydration & URL changes
  useEffect(() => {
    if (typeof window === "undefined") return;
    const syncFromUrl = () => {
      const q = new URLSearchParams(window.location.search).get("symbol");
      if (q) setSelectedSymbol(q);
    };
    syncFromUrl();
    window.addEventListener("popstate", syncFromUrl);
    return () => window.removeEventListener("popstate", syncFromUrl);
  }, []);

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

  // ── Live 24h market stats (change / funding / OI + Top 10 by volume) ────
  const loadMarkets = useCallback(async () => {
    try {
      const data = await api.get("/trading/telemetry/markets");
      setMarkets(data?.markets || null);
      if (Array.isArray(data?.top_10)) setTopMarkets(data.top_10);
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
    const m = setInterval(loadMarkets, 3000);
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
        await api.post("/trading/telemetry/session/stop", {});
        notify("success", "Live paper trading session ended.");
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

    setAdvisorMode: async (mode) => {
      try {
        const res = await api.post("/trading/telemetry/advisor/mode", { mode });
        notify(
          "success",
          res?.mode === "ADVISOR"
            ? "AI Advisor Mode ON — no trades placed until you confirm YES"
            : "Auto Execution Mode ON — strategy signals execute automatically"
        );
        return res;
      } catch (err) {
        notify("error", `Failed to switch mode: ${err.message}`);
        return null;
      }
    },

    requestAdvisorProposal: async (symbol, interval = "1m", notional_usd = 2500) => {
      try {
        const res = await api.post("/trading/telemetry/advisor/propose", {
          symbol,
          interval,
          notional_usd: Number(notional_usd),
        });
        notify("success", `AI Advisor prepared ${res?.proposal?.direction || ""} trade plan for ${baseAsset(symbol)} — awaiting your YES`);
        return res;
      } catch (err) {
        notify("error", `Advisor proposal failed: ${err.message}`);
        return null;
      }
    },

    confirmAdvisorProposal: async (proposal_id, approved) => {
      try {
        const res = await api.post("/trading/telemetry/advisor/confirm", {
          proposal_id,
          approved: Boolean(approved),
        });
        if (approved) {
          notify(
            "success",
            `Confirmed & executed ${res?.proposal?.side} ${baseAsset(res?.proposal?.symbol)} @ $${Number(res?.filled_price || 0).toFixed(2)}`
          );
        } else {
          notify("success", "Advisor proposal dismissed — no trade placed.");
        }
        return res;
      } catch (err) {
        notify("error", `Confirmation failed: ${err.message}`);
        return null;
      }
    },
  }), [loadSentiment, loadNews, loadMarkets, notify]);

  const availableSymbols = useMemo(() => {
    const set = new Set([...SYMBOLS, "PAXG/USDC:USDC"]);
    if (selectedSymbol) set.add(selectedSymbol);
    for (const m of topMarkets) {
      if (m?.symbol) set.add(m.symbol);
    }
    return Array.from(set);
  }, [selectedSymbol, topMarkets]);

  const value = useMemo(() => ({
    symbols: availableSymbols,
    telemetry,
    connected,
    transport,
    selectedSymbol,
    setSelectedSymbol,
    sentimentBySymbol,
    news,
    markets,
    topMarkets,
    actions,
    message,
    notify,
  }), [
    availableSymbols, telemetry, connected, transport, selectedSymbol, sentimentBySymbol, news, markets, topMarkets, actions, message, notify,
  ]);

  return <TerminalContext.Provider value={value}>{children}</TerminalContext.Provider>;
}
