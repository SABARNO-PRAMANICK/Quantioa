"use client";

import { useEffect, useRef, useState } from "react";
import { API_BASE_URL, api } from "../../app/lib/api";

/**
 * Live telemetry transport for the terminal.
 *
 * Primary: Server-Sent Events from the trading engine (`/trading/stream/telemetry`),
 * which pushes a full telemetry snapshot every second.
 * Fallback: 1s REST polling of `/trading/telemetry/overview` if SSE errors.
 */
export function useTelemetryStream() {
  const [telemetry, setTelemetry] = useState(null);
  const [connected, setConnected] = useState(false);
  const [transport, setTransport] = useState("connecting");

  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    let source = null;
    let pollTimer = null;
    let stopped = false;

    const stopPolling = () => {
      if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    };

    const pollOnce = async () => {
      try {
        const data = await api.get("/trading/telemetry/overview");
        if (!mountedRef.current || stopped) return;
        setTelemetry(data);
        setConnected(true);
      } catch {
        if (!mountedRef.current || stopped) return;
        setConnected(false);
      }
    };

    const startPolling = () => {
      setTransport("poll");
      pollOnce();
      stopPolling();
      pollTimer = setInterval(pollOnce, 1000);
    };

    const token =
      typeof window !== "undefined" ? localStorage.getItem("access_token") : null;
    const url = `${API_BASE_URL}/trading/stream/telemetry${token ? `?token=${token}` : ""}`;

    try {
      source = new EventSource(url);
      source.onopen = () => {
        if (!mountedRef.current) return;
        setConnected(true);
        setTransport("sse");
      };
      source.onmessage = (event) => {
        if (!mountedRef.current || stopped) return;
        try {
          setTelemetry(JSON.parse(event.data));
          setConnected(true);
          setTransport("sse");
        } catch {
          /* ignore keep-alive / partial frames */
        }
      };
      source.onerror = () => {
        if (stopped) return;
        if (source) {
          source.close();
          source = null;
        }
        startPolling();
      };
    } catch {
      startPolling();
    }

    return () => {
      mountedRef.current = false;
      stopped = true;
      stopPolling();
      if (source) source.close();
    };
  }, []);

  return { telemetry, connected, transport };
}
