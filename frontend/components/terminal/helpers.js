/** Shared formatting/selector helpers for the terminal widgets. */

export const fmtUsd = (n, digits = 2) =>
  n == null || Number.isNaN(Number(n))
    ? "—"
    : `$${Number(n).toLocaleString("en-US", {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
      })}`;

export const fmtNum = (n, digits = 2) =>
  n == null || Number.isNaN(Number(n)) ? "—" : Number(n).toFixed(digits);

export const fmtInt = (n) =>
  n == null || Number.isNaN(Number(n)) ? "—" : Number(n).toLocaleString("en-US");

export const fmtCompact = (n) =>
  n == null || Number.isNaN(Number(n)) ? "—" : Number(n).toLocaleString("en-US", { notation: "compact", maximumFractionDigits: 1 });

export const fmtUsdCompact = (n) =>
  n == null || Number.isNaN(Number(n)) ? "—" : `$${Number(n).toLocaleString("en-US", { notation: "compact", maximumFractionDigits: 1 })}`;

export const signed = (n, digits = 2, suffix = "") =>
  n == null || Number.isNaN(Number(n)) ? "—" : `${n >= 0 ? "+" : ""}${Number(n).toFixed(digits)}${suffix}`;

export function priceOf(telemetry, symbol) {
  const latest = telemetry?.incoming_data?.latest_prices?.[symbol];
  if (latest != null) return latest;
  const tick = (telemetry?.incoming_data?.recent_ticks || []).find((t) => t.symbol === symbol);
  return tick ? tick.price : null;
}

export function ticksFor(telemetry, symbol) {
  return (telemetry?.incoming_data?.recent_ticks || []).filter((t) => t.symbol === symbol);
}

/** Live 24h market stats (mark / change24h / funding / OI / day volume) for a symbol. */
export function marketOf(markets, symbol) {
  return markets?.[symbol] || null;
}

/** Change % from the oldest buffered tick to the newest for a symbol. */
export function changePct(telemetry, symbol) {
  const ticks = ticksFor(telemetry, symbol);
  if (ticks.length < 2) return null;
  const first = ticks[0]?.price;
  const last = ticks[ticks.length - 1]?.price;
  if (!first) return null;
  return ((last - first) / first) * 100;
}

export function bestBidAsk(telemetry, symbol) {
  const book = telemetry?.incoming_data?.order_books?.[symbol];
  if (book?.bids?.length && book?.asks?.length) {
    return { bid: book.bids[0]?.price, ask: book.asks[0]?.price };
  }
  const ob = telemetry?.incoming_data?.order_book_bbo?.[symbol];
  if (ob?.best_bid && ob?.best_ask) return { bid: ob.best_bid, ask: ob.best_ask };
  return { bid: null, ask: null };
}

export function ago(seconds) {
  if (seconds == null) return "—";
  if (seconds < 60) return `${Math.round(seconds)}s`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`;
  return `${(seconds / 3600).toFixed(1)}h`;
}

export function fmtPublished(published) {
  if (!published) return "";
  const d = new Date(published);
  if (Number.isNaN(d.getTime())) return String(published).slice(0, 22);
  return d.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

/** Cached sentiment object for a symbol from the news payload (by_symbol). */
export function newsSentiment(news, symbol) {
  return news?.by_symbol?.[symbol] || null;
}

/** Cached sentiment payload for a symbol from the sentiment endpoint. */
export function readerSentiment(sentimentBySymbol, symbol) {
  return sentimentBySymbol?.[symbol]?.sentiment || null;
}

/**
 * Unify the two sentiment shapes (news `by_symbol` entries vs the raw cached
 * payload) into a single view object the widgets can rely on.
 */
export function normalizeSentiment(raw) {
  if (!raw) return null;
  const cachedAt = raw._cached_at;
  const ageSeconds =
    raw.age_seconds != null ? raw.age_seconds : cachedAt ? Date.now() / 1000 - cachedAt : null;
  const stale = raw.stale != null ? raw.stale : ageSeconds != null ? ageSeconds > 8 * 3600 : false;
  return {
    available: raw.available !== false,
    score: raw.score ?? 0,
    confidence: raw.confidence ?? 0,
    summary: raw.summary || "",
    factors: raw.factors || {},
    catalysts: raw.catalysts || [],
    risks: raw.risks || [],
    time_horizons: raw.time_horizons || {},
    stale,
    ageSeconds,
  };
}
