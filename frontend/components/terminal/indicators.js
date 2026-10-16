/**
 * Terminal indicator math — pure functions over close-price arrays.
 * Each function returns an array aligned with the input (null where undefined)
 * so callers can map straight to lightweight-charts series.
 */

export function sma(values, period) {
  const out = new Array(values.length).fill(null);
  let sum = 0;
  for (let i = 0; i < values.length; i++) {
    sum += values[i];
    if (i >= period) sum -= values[i - period];
    if (i >= period - 1) out[i] = sum / period;
  }
  return out;
}

export function ema(values, period) {
  const out = new Array(values.length).fill(null);
  const k = 2 / (period + 1);
  let prev = null;
  for (let i = 0; i < values.length; i++) {
    if (prev === null) {
      if (i >= period - 1) {
        let seed = 0;
        for (let j = i - period + 1; j <= i; j++) seed += values[j];
        prev = seed / period;
        out[i] = prev;
      }
    } else {
      prev = values[i] * k + prev * (1 - k);
      out[i] = prev;
    }
  }
  return out;
}

export function bollinger(values, period = 20, mult = 2) {
  const mid = sma(values, period);
  const upper = new Array(values.length).fill(null);
  const lower = new Array(values.length).fill(null);
  for (let i = period - 1; i < values.length; i++) {
    let acc = 0;
    for (let j = i - period + 1; j <= i; j++) acc += (values[j] - mid[i]) ** 2;
    const sd = Math.sqrt(acc / period);
    upper[i] = mid[i] + mult * sd;
    lower[i] = mid[i] - mult * sd;
  }
  return { mid, upper, lower };
}

export function rsi(values, period = 14) {
  const out = new Array(values.length).fill(null);
  if (values.length <= period) return out;
  let avgGain = 0;
  let avgLoss = 0;
  for (let i = 1; i <= period; i++) {
    const ch = values[i] - values[i - 1];
    avgGain += Math.max(ch, 0);
    avgLoss += Math.max(-ch, 0);
  }
  avgGain /= period;
  avgLoss /= period;
  out[period] = avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss);
  for (let i = period + 1; i < values.length; i++) {
    const ch = values[i] - values[i - 1];
    avgGain = (avgGain * (period - 1) + Math.max(ch, 0)) / period;
    avgLoss = (avgLoss * (period - 1) + Math.max(-ch, 0)) / period;
    out[i] = avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss);
  }
  return out;
}

export function macd(values, fastPeriod = 12, slowPeriod = 26, signalPeriod = 9) {
  const fast = ema(values, fastPeriod);
  const slow = ema(values, slowPeriod);
  const macdLine = values.map((_, i) =>
    fast[i] != null && slow[i] != null ? fast[i] - slow[i] : null
  );
  const signal = new Array(values.length).fill(null);
  const start = macdLine.findIndex((v) => v != null);
  if (start >= 0) {
    const k = 2 / (signalPeriod + 1);
    let prev = null;
    for (let i = start; i < values.length; i++) {
      prev = prev === null ? macdLine[i] : macdLine[i] * k + prev * (1 - k);
      signal[i] = prev;
    }
  }
  const hist = macdLine.map((v, i) =>
    v != null && signal[i] != null ? v - signal[i] : null
  );
  return { macdLine, signal, hist };
}

/** Convert an aligned value array into lightweight-charts line data (skips nulls). */
export function toLineData(candles, values) {
  const data = [];
  for (let i = 0; i < candles.length; i++) {
    if (values[i] != null) data.push({ time: candles[i].time, value: values[i] });
  }
  return data;
}

/** Convert an aligned value array into histogram data with per-bar color. */
export function toHistData(candles, values, upColor, downColor) {
  const data = [];
  for (let i = 0; i < candles.length; i++) {
    if (values[i] != null) {
      data.push({
        time: candles[i].time,
        value: values[i],
        color: values[i] >= 0 ? upColor : downColor,
      });
    }
  }
  return data;
}
