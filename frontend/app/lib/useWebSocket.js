"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import { API_BASE_URL } from "./api"; // Relying on the base URL configured for the fetch API

/**
 * Converts the HTTP API Base URL into a WS base URL.
 * e.g., http://localhost:8000/api/v1 -> ws://localhost:8000
 */
const getWsBaseUrl = () => {
  const httpUrl = new URL(API_BASE_URL);
  const protocol = httpUrl.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${httpUrl.host}`;
};

/**
 * A robust WebSocket hook that handles connection drops, automatic reconnects,
 * and authenticated sessions by injecting the JWT access_token.
 * 
 * @param {string} endpoint - The websocket endpoint (e.g., "/ws/market/quotes")
 * @param {object} options - Options object: { shouldConnect, onMessage }
 */
export function useWebSocket(endpoint, options = {}) {
  const { shouldConnect = true, onMessage } = options;
  const [data, setData] = useState(null);
  const [isConnected, setIsConnected] = useState(false);
  const [error, setError] = useState(null);
  const wsRef = useRef(null);
  const reconnectTimeoutRef = useRef(null);
  const reconnectAttemptsRef = useRef(0);
  const onMessageRef = useRef(onMessage);

  // Keep the callback ref up to date to avoid stale closures
  // without triggering a re-render or re-connection
  useEffect(() => {
    onMessageRef.current = onMessage;
  }, [onMessage]);

  useEffect(() => {
    let ws = null;

    const connect = () => {
      if (!shouldConnect) return;

      const token = localStorage.getItem("access_token");
      if (!token) return;

      const wsUrl = `${getWsBaseUrl()}${endpoint}?token=${token}`;

      try {
        ws = new WebSocket(wsUrl);

        ws.onopen = () => {
          setIsConnected(true);
          setError(null);
          reconnectAttemptsRef.current = 0;
          console.log(`[WebSocket] Connected to ${endpoint}`);
          if (reconnectTimeoutRef.current) {
            clearTimeout(reconnectTimeoutRef.current);
            reconnectTimeoutRef.current = null;
          }
        };

        ws.onmessage = (event) => {
          try {
            const parsedData = JSON.parse(event.data);
            if (onMessageRef.current) {
              onMessageRef.current(parsedData);
            }
            setData(parsedData);
          } catch (err) {
            console.error(`[WebSocket] Error parsing message from ${endpoint}:`, err);
          }
        };

        ws.onclose = (event) => {
          setIsConnected(false);
          console.log(`[WebSocket] Disconnected from ${endpoint}. Code: ${event.code}`);
          
          if (event.code !== 1000 && shouldConnect) {
            const attempt = reconnectAttemptsRef.current || 0;
            const delay = Math.min(1000 * Math.pow(2, attempt), 30000); // Max 30s
            reconnectAttemptsRef.current = attempt + 1;

            reconnectTimeoutRef.current = setTimeout(() => {
              console.log(`[WebSocket] Attempting to reconnect to ${endpoint} (Attempt ${attempt + 1})...`);
              connect();
            }, delay);
          }
        };

        ws.onerror = (err) => {
          setError(err);
          console.error(`[WebSocket] Error on ${endpoint}:`, err);
          ws.close(); 
        };

        wsRef.current = ws;
      } catch (err) {
        setError(err);
        console.error(`[WebSocket] Connection failed for ${endpoint}:`, err);
      }
    };

    connect();

    return () => {
      if (wsRef.current) {
        wsRef.current.close(1000, "Component unmounted"); 
      }
      if (reconnectTimeoutRef.current) {
        clearTimeout(reconnectTimeoutRef.current);
      }
    };
  }, [endpoint, shouldConnect]);

  // Method to send messages up stream
  const sendMessage = useCallback((message) => {
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(message));
    } else {
      console.warn(`[WebSocket] Cannot send message to ${endpoint}, socket is not open`);
    }
  }, [endpoint]);

  return { data, isConnected, error, sendMessage };
}
