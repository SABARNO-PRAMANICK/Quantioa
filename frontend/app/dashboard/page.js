"use client";

import React, { useState, useEffect, useRef, useCallback } from 'react';
import GridLayout from 'react-grid-layout';
import 'react-grid-layout/css/styles.css';
import 'react-resizable/css/styles.css';

import { api } from '../lib/api';
import { getToken } from '../lib/auth';
import Link from 'next/link';
import { Activity, ExternalLink, ShieldCheck, Zap } from 'lucide-react';
import styles from './page.module.css';

// ── Error Boundary for individual widgets ────────────────────────────────────
class WidgetErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, error: null };
  }
  static getDerivedStateFromError(error) {
    return { hasError: true, error };
  }
  render() {
    if (this.state.hasError) {
      return (
        <div style={{ display: "flex", alignItems: "center", justifyContent: "center", height: "100%", width: "100%", color: "var(--text-muted)", fontSize: "0.85rem", fontFamily: "var(--font-mono)" }}>
          <div style={{ textAlign: "center" }}>
            <div style={{ fontSize: "1.5rem", marginBottom: "8px" }}>!</div>
            <div>{this.props.fallbackLabel || 'Widget failed to load'}</div>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

// ── Lazy-load heavy viz components so they don't crash the initial render ────
import dynamic from 'next/dynamic';

const EquityCurve = dynamic(() => import('../../components/dashboard/EquityCurve'), {
  ssr: false,
  loading: () => <div style={{ height: "100%", width: "100%", background: "rgba(255,255,255,0.02)", borderRadius: "8px" }} />,
});
const BarReplay = dynamic(() => import('../../components/dashboard/BarReplay'), {
  ssr: false,
  loading: () => <div style={{ height: "100%", width: "100%", background: "rgba(255,255,255,0.02)", borderRadius: "8px" }} />,
});
const WhatIfSimulator = dynamic(() => import('../../components/dashboard/WhatIfSimulator'), {
  ssr: false,
  loading: () => <div style={{ height: "100%", width: "100%", background: "rgba(255,255,255,0.02)", borderRadius: "8px" }} />,
});
const RiskSurface3D = dynamic(() => import('../../components/dashboard/RiskSurface3D'), {
  ssr: false,
  loading: () => <div style={{ height: "100%", width: "100%", background: "rgba(255,255,255,0.02)", borderRadius: "8px" }} />,
});

// KPI Card Component
const KPICard = ({ title, value, change, isPositive }) => (
  <div className={styles.metricCard} style={{ height: "100%" }}>
    <div className={styles.metricHeader}>
      <span className={styles.metricLabel}>{title}</span>
    </div>
    <div className={styles.metricValue}>{value}</div>
    {change !== undefined && (
      <div className={`${styles.metricMeta} ${isPositive ? styles.positive : styles.negative}`}>
        {isPositive ? "↑" : "↓"} {change}
      </div>
    )}
  </div>
);

export default function DashboardPage() {
  const [mounted, setMounted] = useState(false);
  const [metrics, setMetrics] = useState(null);
  const [containerWidth, setContainerWidth] = useState(0);
  const containerRef = useRef(null);

  // Measure container width dynamically to prevent GridLayout dimension crash
  const measureWidth = useCallback(() => {
    if (containerRef.current) {
      const w = containerRef.current.offsetWidth;
      if (w > 0) setContainerWidth(w);
    }
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => {
      setMounted(true);
      requestAnimationFrame(measureWidth);
    }, 0);
    return () => clearTimeout(timer);
  }, [measureWidth]);

  useEffect(() => {
    window.addEventListener('resize', measureWidth);
    return () => window.removeEventListener('resize', measureWidth);
  }, [measureWidth]);

  useEffect(() => {
    api.get('/risk/portfolio-metrics')
      .then(setMetrics)
      .catch((err) => console.error('Failed to fetch metrics', err));
      
    // Connect to Live Gateway
    const token = getToken();
    const ws = new WebSocket(`ws://localhost:8000/api/v1/gateway/ws/dashboard?token=${token}`);
    
    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.type === 'dashboard_update') {
          console.log("Live Dashboard Update received:", data);
        }
      } catch (err) {
        console.error("WS parse error", err);
      }
    };
    
    return () => ws.close();
  }, []);

  // Default Grid Layout
  const layout = [
    { i: 'kpi-sharpe', x: 0, y: 0, w: 3, h: 2 },
    { i: 'kpi-sortino', x: 3, y: 0, w: 3, h: 2 },
    { i: 'kpi-mdd', x: 6, y: 0, w: 3, h: 2 },
    { i: 'kpi-profit', x: 9, y: 0, w: 3, h: 2 },
    { i: 'chart-equity-curve', x: 0, y: 2, w: 4, h: 6 },
    { i: 'chart-bar-replay', x: 4, y: 2, w: 4, h: 6 },
    { i: 'tools-whatif', x: 8, y: 2, w: 4, h: 6 },
    { i: 'tools-3drisk', x: 0, y: 8, w: 12, h: 6 },
  ];

  if (!mounted) return <div style={{ minHeight: "100vh" }} />;

  // Derive KPI display values from API response (fallback to '—')
  const sharpe = metrics?.sharpeRatio != null ? metrics.sharpeRatio.toFixed(2) : '—';
  const sortino = metrics?.sortinoRatio != null ? metrics.sortinoRatio.toFixed(2) : '—';
  const mdd = metrics?.maxDrawdown != null ? `${metrics.maxDrawdown.toFixed(1)}%` : '—';
  const pf = metrics?.profitFactor != null ? metrics.profitFactor.toFixed(2) : '—';

  return (
    <div className={styles.dashboard}>
      <div className={styles.header}>
        <div>
          <h1 className={styles.title}>
            Institutional Dashboard
          </h1>
          <p className={styles.subtitle}>Crypto Volatility Arbitrage v2</p>
        </div>
        <div style={{ display: "flex", gap: "10px" }}>
          <button className={styles.btnReset}>
            Reset Layout
          </button>
          <button className={styles.btnExport}>
            Export Tearsheet
          </button>
        </div>
      </div>

      {/* ── Live Paper Trading Mission Control Hero Banner ── */}
      <div className={styles.paperHeroBanner}>
        <div className={styles.paperHeroLeft}>
          <div className={styles.paperHeroIconBox}>
            <Activity size={24} />
          </div>
          <div>
            <div className={styles.paperHeroBadgeRow}>
              <span className={styles.paperHeroBadge}>
                🟢 Live L1 Paper Trading Active
              </span>
              <span className={styles.paperHeroSub}>Hyperliquid Perpetuals • 24/7 Engine</span>
            </div>
            <h2 className={styles.paperHeroTitle}>
              Live Real-Time Market Paper Simulation &amp; Capital Protection
            </h2>
            <div className={styles.paperHeroStats}>
              <div className={styles.statItem}>
                <span className={styles.statLabel}>Vault Floor:</span>
                <span className={styles.statValue} style={{ color: "#f59e0b" }}>$42,500.00 (85% Shielded)</span>
              </div>
              <span style={{ color: "var(--text-muted)" }}>•</span>
              <div className={styles.statItem}>
                <span className={styles.statLabel}>Inactivity Gate:</span>
                <span className={styles.statValue} style={{ color: "#34d399" }}>ACTIVE (ADX &gt; 20)</span>
              </div>
              <span style={{ color: "var(--text-muted)" }}>•</span>
              <div className={styles.statItem}>
                <span className={styles.statLabel}>Latency Matcher:</span>
                <span className={styles.statValue} style={{ color: "var(--text-secondary)" }}>80ms L1 Drift + Book-Walk Slippage</span>
              </div>
            </div>
          </div>
        </div>
        <div>
          <Link href="/dashboard/paper-trading" className={styles.btnCta}>
            <span>Live Mission Control</span>
            <ExternalLink size={15} />
          </Link>
        </div>
      </div>

      <div ref={containerRef} style={{ width: "100%" }}>
        {containerWidth > 0 ? (
          <GridLayout
            className="layout"
            layout={layout}
            cols={12}
            rowHeight={80}
            width={containerWidth}
            draggableHandle=".drag-handle"
            margin={[20, 20]}
          >
            {/* KPI Row */}
            <div key="kpi-sharpe" className="drag-handle" style={{ cursor: "move" }}>
              <KPICard title="Sharpe Ratio" value={sharpe} change={metrics ? undefined : undefined} isPositive={metrics?.sharpeRatio > 0} />
            </div>
            <div key="kpi-sortino" className="drag-handle" style={{ cursor: "move" }}>
              <KPICard title="Sortino Ratio" value={sortino} isPositive={metrics?.sortinoRatio > 0} />
            </div>
            <div key="kpi-mdd" className="drag-handle" style={{ cursor: "move" }}>
              <KPICard title="Max Drawdown" value={mdd} isPositive={false} />
            </div>
            <div key="kpi-profit" className="drag-handle" style={{ cursor: "move" }}>
              <KPICard title="Profit Factor" value={pf} isPositive={metrics?.profitFactor > 1} />
            </div>

            {/* Main Visualizations */}
            <div key="chart-equity-curve" className={`${styles.gridCard} drag-handle`} style={{ cursor: "move" }}>
              <WidgetErrorBoundary fallbackLabel="Equity Curve unavailable">
                <EquityCurve />
              </WidgetErrorBoundary>
            </div>

            <div key="chart-bar-replay" className={`${styles.gridCard} drag-handle`} style={{ cursor: "move" }}>
              <div className={styles.gridCardHeader}>Historical Replay &amp; Traversal</div>
              <div style={{ flex: 1, width: "100%", minHeight: 0 }}>
                <WidgetErrorBoundary fallbackLabel="Bar Replay unavailable">
                  <BarReplay symbol="BTC/USDT" />
                </WidgetErrorBoundary>
              </div>
            </div>

            <div key="tools-whatif" className={`${styles.gridCard} drag-handle`} style={{ cursor: "move" }}>
              <div className={styles.gridCardHeader}>What-If Scenario Simulator</div>
              <div style={{ flex: 1, width: "100%", minHeight: 0 }}>
                <WidgetErrorBoundary fallbackLabel="What-If Simulator unavailable">
                  <WhatIfSimulator baseSharpe={2.45} baseReturn={18.5} baseDD={4.2} />
                </WidgetErrorBoundary>
              </div>
            </div>

            <div key="tools-3drisk" className={`${styles.gridCard} drag-handle`} style={{ cursor: "move" }}>
              <div style={{ flex: 1, width: "100%", position: "relative" }}>
                <WidgetErrorBoundary fallbackLabel="3D Risk Surface unavailable">
                  <RiskSurface3D />
                </WidgetErrorBoundary>
              </div>
            </div>
          </GridLayout>
        ) : (
          <div style={{ textAlign: "center", padding: "80px 0", color: "var(--text-muted)" }}>Loading dashboard layout…</div>
        )}
      </div>
    </div>
  );
}
