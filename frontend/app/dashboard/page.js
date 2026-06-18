"use client";

import React, { useState, useEffect, useRef, useCallback } from 'react';
import GridLayout from 'react-grid-layout';
import 'react-grid-layout/css/styles.css';
import 'react-resizable/css/styles.css';

import { api } from '../lib/api';
import { getToken } from '../lib/auth';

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
        <div className="flex items-center justify-center h-full w-full text-slate-500 text-sm font-mono">
          <div className="text-center">
            <div className="text-2xl mb-2">!</div>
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
  loading: () => <div className="animate-pulse bg-slate-700/30 rounded h-full w-full" />,
});
const BarReplay = dynamic(() => import('../../components/dashboard/BarReplay'), {
  ssr: false,
  loading: () => <div className="animate-pulse bg-slate-700/30 rounded h-full w-full" />,
});
const WhatIfSimulator = dynamic(() => import('../../components/dashboard/WhatIfSimulator'), {
  ssr: false,
  loading: () => <div className="animate-pulse bg-slate-700/30 rounded h-full w-full" />,
});
const RiskSurface3D = dynamic(() => import('../../components/dashboard/RiskSurface3D'), {
  ssr: false,
  loading: () => <div className="animate-pulse bg-slate-700/30 rounded h-full w-full" />,
});

// KPI Card Component
const KPICard = ({ title, value, change, isPositive }) => (
  <div className="bg-slate-800 p-6 rounded-xl border border-slate-700 h-full flex flex-col justify-between">
    <h3 className="text-slate-400 text-sm font-medium">{title}</h3>
    <div className="flex items-end justify-between">
      <div className="text-3xl font-bold text-white">{value}</div>
      {change !== undefined && (
        <div className={`text-sm font-semibold flex items-center ${isPositive ? 'text-emerald-400' : 'text-rose-400'}`}>
          {isPositive ? '↑' : '↓'} {change}
        </div>
      )}
    </div>
  </div>
);

export default function DashboardPage() {
  const [mounted, setMounted] = useState(false);
  const [metrics, setMetrics] = useState(null);
  const [containerWidth, setContainerWidth] = useState(0);
  const containerRef = useRef(null);

  // Measure container width dynamically to prevent GridLayout -1 dimension crash
  const measureWidth = useCallback(() => {
    if (containerRef.current) {
      const w = containerRef.current.offsetWidth;
      if (w > 0) setContainerWidth(w);
    }
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => {
      setMounted(true);
      // Measure after mount + a frame so layout has settled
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
          // You can use data.prices and data.activeSymbols to update live charts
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

  if (!mounted) return <div className="min-h-screen bg-[#050B14]" />;

  // Derive KPI display values from API response (fallback to '—')
  const sharpe = metrics?.sharpeRatio != null ? metrics.sharpeRatio.toFixed(2) : '—';
  const sortino = metrics?.sortinoRatio != null ? metrics.sortinoRatio.toFixed(2) : '—';
  const mdd = metrics?.maxDrawdown != null ? `${metrics.maxDrawdown.toFixed(1)}%` : '—';
  const pf = metrics?.profitFactor != null ? metrics.profitFactor.toFixed(2) : '—';

  return (
    <div className="min-h-screen bg-[#050B14] p-8 text-white font-sans">
      <div className="flex justify-between items-center mb-8">
        <div>
          <h1 className="text-3xl font-bold bg-clip-text text-transparent bg-gradient-to-r from-blue-400 to-emerald-400">
            Institutional Dashboard
          </h1>
          <p className="text-slate-400 mt-1">Crypto Volatility Arbitrage v2</p>
        </div>
        <div className="flex gap-4">
          <button className="px-4 py-2 bg-slate-800 hover:bg-slate-700 border border-slate-700 rounded-lg text-sm font-medium transition-colors">
            Reset Layout
          </button>
          <button className="px-4 py-2 bg-blue-600 hover:bg-blue-500 rounded-lg text-sm font-medium transition-colors shadow-[0_0_15px_rgba(37,99,235,0.3)]">
            Export Tearsheet
          </button>
        </div>
      </div>

      <div className="layout-container" ref={containerRef}>
        {containerWidth > 0 ? (
          <GridLayout
            className="layout"
            layout={layout}
            cols={12}
            rowHeight={80}
            width={containerWidth}
            draggableHandle=".drag-handle"
            margin={[24, 24]}
          >
            {/* KPI Row */}
            <div key="kpi-sharpe" className="rounded-xl overflow-hidden cursor-move drag-handle">
              <KPICard title="Sharpe Ratio" value={sharpe} change={metrics ? undefined : undefined} isPositive={metrics?.sharpeRatio > 0} />
            </div>
            <div key="kpi-sortino" className="rounded-xl overflow-hidden cursor-move drag-handle">
              <KPICard title="Sortino Ratio" value={sortino} isPositive={metrics?.sortinoRatio > 0} />
            </div>
            <div key="kpi-mdd" className="rounded-xl overflow-hidden cursor-move drag-handle">
              <KPICard title="Max Drawdown" value={mdd} isPositive={false} />
            </div>
            <div key="kpi-profit" className="rounded-xl overflow-hidden cursor-move drag-handle">
              <KPICard title="Profit Factor" value={pf} isPositive={metrics?.profitFactor > 1} />
            </div>

            {/* Main Visualizations */}
            <div key="chart-equity-curve" className="bg-slate-800 rounded-xl border border-slate-700 p-6 drag-handle cursor-move">
              <WidgetErrorBoundary fallbackLabel="Equity Curve unavailable">
                <EquityCurve />
              </WidgetErrorBoundary>
            </div>

            <div key="chart-bar-replay" className="bg-slate-800 rounded-xl border border-slate-700 p-6 drag-handle cursor-move">
              <h3 className="text-slate-400 text-sm font-medium mb-4">Historical Replay & Traversal</h3>
              <div className="h-[calc(100%-2rem)] w-full">
                <WidgetErrorBoundary fallbackLabel="Bar Replay unavailable">
                  <BarReplay symbol="BTC/USDT" />
                </WidgetErrorBoundary>
              </div>
            </div>

            <div key="tools-whatif" className="bg-slate-800 rounded-xl border border-slate-700 p-6 drag-handle cursor-move">
              <h3 className="text-slate-400 text-sm font-medium mb-4">What-If Scenario Simulator</h3>
              <div className="h-[calc(100%-2rem)] w-full">
                <WidgetErrorBoundary fallbackLabel="What-If Simulator unavailable">
                  <WhatIfSimulator baseSharpe={2.45} baseReturn={18.5} baseDD={4.2} />
                </WidgetErrorBoundary>
              </div>
            </div>

            <div key="tools-3drisk" className="bg-slate-800 rounded-xl border border-slate-700 p-6 drag-handle cursor-move flex flex-col">
              <div className="flex-grow w-full relative">
                <WidgetErrorBoundary fallbackLabel="3D Risk Surface unavailable">
                  <RiskSurface3D />
                </WidgetErrorBoundary>
              </div>
            </div>
          </GridLayout>
        ) : (
          <div className="animate-pulse text-slate-500 text-center py-20">Loading dashboard layout…</div>
        )}
      </div>
    </div>
  );
}
