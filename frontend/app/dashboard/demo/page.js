"use client";

import { useEffect, useState, useRef } from "react";
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip as RechartsTooltip, ResponsiveContainer } from "recharts";
import styles from "./page.module.css";
import { getToken } from "../../lib/auth";

export default function LiveDemoPage() {
  const [status, setStatus] = useState("Idle");
  const [dataPoints, setDataPoints] = useState([]);
  const [aiLogs, setAiLogs] = useState([]);
  const [trades, setTrades] = useState([]);
  const [metrics, setMetrics] = useState({ return: 0, maxDD: 0, trades: 0 });
  const [capitalInput, setCapitalInput] = useState(10000000);
  const [activeCapital, setActiveCapital] = useState(10000000); // Set when stream starts
  const [timeframe, setTimeframe] = useState("3m");
  const [duration, setDuration] = useState("1M");
  const currentPeakRef = useRef(10000000);
  
  const eventSourceRef = useRef(null);
  const logsEndRef = useRef(null);

  // Auto-scroll the terminal logs
  useEffect(() => {
    logsEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [aiLogs]);

  const startSimulation = () => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
    }
    
    setDataPoints([]);
    setAiLogs([{ time: new Date().toLocaleTimeString(), level: "info", msg: "Initializing Live Streaming Backtest connection..." }]);
    setTrades([]);
    setStatus("Running");

    let startDate = "2024-01-01";
    let endDate = "2024-12-31";
    if (duration === "1M") endDate = "2024-01-31";
    if (duration === "3M") endDate = "2024-03-31";
    if (duration === "6M") endDate = "2024-06-30";

    const token = getToken();
    const url = `http://localhost:8000/api/v1/backtest/stream?token=${token}&timeframe=${timeframe}&capital=${capitalInput}&start_date=${startDate}&end_date=${endDate}`;
    
    const es = new EventSource(url);
    eventSourceRef.current = es;

    es.addEventListener("status", (e) => {
      const parsed = JSON.parse(e.data);
      if (parsed.message === "Backtest Complete") {
        setStatus("Complete");
        es.close();
        setAiLogs(prev => [...prev, { time: new Date().toLocaleTimeString(), level: "info", msg: "✅ DEMO COMPLETE. See Investor Scorecard." }]);
      } else {
        setAiLogs(prev => [...prev, { time: new Date().toLocaleTimeString(), level: "info", msg: parsed.message }]);
      }
    });

    es.addEventListener("config", (e) => {
      const parsed = JSON.parse(e.data);
      setActiveCapital(parsed.capital);
      currentPeakRef.current = parsed.capital;
      setAiLogs(prev => [...prev, { time: new Date().toLocaleTimeString(), level: "info", msg: `Loaded configuration for ${parsed.symbol} with Capital ₹${parsed.capital.toLocaleString()}` }]);
    });

    es.addEventListener("tick", (e) => {
      const parsed = JSON.parse(e.data);
      const timeStr = new Date(parsed.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
      setDataPoints(prev => [...prev, { time: timeStr, equity: parsed.equity }]);
      
      // Update basic scorecard live
      setMetrics(prev => {
        const ret = ((parsed.equity - activeCapital) / activeCapital) * 100;
        
        // Proper Peak-to-Trough Drawdown
        if (parsed.equity > currentPeakRef.current) {
          currentPeakRef.current = parsed.equity;
        }
        const currentDD = ((currentPeakRef.current - parsed.equity) / currentPeakRef.current) * 100;
        
        return {
          ...prev,
          return: ret,
          maxDD: Math.max(prev.maxDD, currentDD)
        };
      });
    });

    es.addEventListener("log", (e) => {
      const parsed = JSON.parse(e.data);
      setAiLogs(prev => [...prev, { time: new Date().toLocaleTimeString(), level: parsed.level, msg: parsed.message }]);
    });

    es.addEventListener("trade", (e) => {
      const parsed = JSON.parse(e.data);
      setTrades(prev => [parsed, ...prev]);
      setMetrics(prev => ({ ...prev, trades: prev.trades + 1 }));
    });

    es.onerror = (e) => {
      console.error("SSE Error:", e);
      setStatus("Error");
      setAiLogs(prev => [...prev, { time: new Date().toLocaleTimeString(), level: "warn", msg: "Connection to simulation engine lost." }]);
      es.close();
    };
  };

  const stopSimulation = () => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      setStatus("Stopped");
      setAiLogs(prev => [...prev, { time: new Date().toLocaleTimeString(), level: "warn", msg: "🛑 Simulation halted manually." }]);
    }
  };

  return (
    <div className={styles.container}>
      <header className={styles.header}>
        <div>
          <h1 className={styles.title}>AI Portfolio Manager: Live Demo</h1>
          <p className={styles.subtitle}>Streaming LangGraph Intelligence & Trade Execution via Server-Sent Events</p>
        </div>
        <div className={styles.controls}>
          <div className={styles.inputGroup}>
            <label className={styles.inputLabel}>Capital (₹)</label>
            <input 
              type="number" 
              className={styles.inputField} 
              value={capitalInput} 
              onChange={(e) => setCapitalInput(e.target.value ? Number(e.target.value) : "")}
              disabled={status === "Running"}
            />
          </div>
          <div className={styles.inputGroup}>
            <label className={styles.inputLabel}>Interval</label>
            <select 
              className={styles.select} 
              value={timeframe} 
              onChange={(e) => setTimeframe(e.target.value)}
              disabled={status === "Running"}
            >
              <option value="1m">1-Minute</option>
              <option value="3m">3-Minute</option>
            </select>
          </div>
          <div className={styles.inputGroup}>
            <label className={styles.inputLabel}>Duration</label>
            <select 
              className={styles.select} 
              value={duration} 
              onChange={(e) => setDuration(e.target.value)}
              disabled={status === "Running"}
            >
              <option value="1M">1 Month (Fast Demo)</option>
              <option value="3M">3 Months (Quarterly)</option>
              <option value="6M">6 Months (Half-Year)</option>
              <option value="12M">12 Months (Full Year)</option>
            </select>
          </div>
          {status === "Running" ? (
            <button className={`${styles.btn} ${styles.btnDanger}`} onClick={stopSimulation}>Halt Simulation</button>
          ) : (
            <button className={`${styles.btn} ${styles.btnPrimary}`} onClick={startSimulation}>
              {status === "Idle" ? "▶ Start Live AI Simulation" : "🔄 Rerun Simulation"}
            </button>
          )}
          <span className={`${styles.badge} ${styles['status' + status]}`}>{status}</span>
        </div>
      </header>

      <div className={styles.grid}>
        {/* TOP ROW: Metric Cards */}
        <div className={styles.card}>
          <div className={styles.cardHeader}>Total Return</div>
          <div className={`${styles.cardValue} ${metrics.return >= 0 ? styles.textGreen : styles.textRed}`}>
            {metrics.return.toFixed(2)}%
          </div>
        </div>
        <div className={styles.card}>
          <div className={styles.cardHeader}>Live Capital</div>
          <div className={styles.cardValue}>₹{(activeCapital * (1 + metrics.return / 100)).toLocaleString(undefined, { maximumFractionDigits: 0 })}</div>
        </div>
         <div className={styles.card}>
          <div className={styles.cardHeader}>Max Drawdown (Capital Preservation)</div>
          <div className={styles.cardValue}>{metrics.maxDD.toFixed(2)}%</div>
        </div>
        <div className={styles.card}>
          <div className={styles.cardHeader}>Total Executions</div>
          <div className={styles.cardValue}>{metrics.trades}</div>
        </div>

        {/* MID LEFT: Live Equity Curve */}
        <div className={`${styles.panel} ${styles.chartPanel}`}>
          <h2>Real-Time Equity Curve</h2>
          <div className={styles.chartWrapper}>
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={dataPoints}>
                <CartesianGrid strokeDasharray="3 3" stroke="#333" vertical={false} />
                <XAxis dataKey="time" stroke="#888" tick={{ fill: '#888' }} minTickGap={30} />
                <YAxis domain={['auto', 'auto']} stroke="#888" tickFormatter={(v) => `₹${(v/1000).toFixed(0)}k`} />
                <RechartsTooltip 
                  contentStyle={{ backgroundColor: '#1a1a1a', border: '1px solid #333' }}
                  itemStyle={{ color: '#00f2fe' }}
                />
                <Line 
                  type="monotone" 
                  dataKey="equity" 
                  stroke="#00f2fe" 
                  strokeWidth={2}
                  dot={false}
                  activeDot={{ r: 6, fill: '#4facfe' }}
                  isAnimationActive={false} // Disable animation for pure live streaming performance
                />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* MID RIGHT: Live AI Terminal */}
        <div className={`${styles.panel} ${styles.terminalPanel}`}>
          <div className={styles.terminalHeader}>
            <span>🧠 LangGraph Portfolio Manager Console</span>
          </div>
          <div className={styles.terminalBody}>
            {aiLogs.map((log, idx) => (
              <div key={idx} className={`${styles.logRow} ${styles['log' + log.level]}`}>
                <span className={styles.logTime}>[{log.time}]</span>
                <span className={styles.logMsg}>{log.msg}</span>
              </div>
            ))}
            <div ref={logsEndRef} />
          </div>
        </div>
      </div>
    </div>
  );
}
