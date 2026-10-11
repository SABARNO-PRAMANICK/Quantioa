"use client";

import React, { useState, useEffect } from 'react';
import { AreaChart, Area, BarChart, Bar, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, ComposedChart } from 'recharts';
import { api } from '../../app/lib/api';

// Fallback data when API returns empty (first-time or no snapshots yet)
const fallbackData = [
  { date: '2024-01', equity: 100000, vaultFloor: 85000, cushion: 15000, drawdown: 0 },
  { date: '2024-02', equity: 105000, vaultFloor: 87000, cushion: 18000, drawdown: 0 },
  { date: '2024-03', equity: 102000, vaultFloor: 87000, cushion: 15000, drawdown: -2.8 },
  { date: '2024-04', equity: 108000, vaultFloor: 89400, cushion: 18600, drawdown: 0 },
  { date: '2024-05', equity: 104000, vaultFloor: 89400, cushion: 14600, drawdown: -3.7 },
  { date: '2024-06', equity: 112000, vaultFloor: 92600, cushion: 19400, drawdown: 0 },
  { date: '2024-07', equity: 115000, vaultFloor: 93800, cushion: 21200, drawdown: 0 },
  { date: '2024-08', equity: 111000, vaultFloor: 93800, cushion: 17200, drawdown: -3.4 },
  { date: '2024-09', equity: 118000, vaultFloor: 95000, cushion: 23000, drawdown: 0 },
  { date: '2024-10', equity: 122000, vaultFloor: 96600, cushion: 25400, drawdown: 0 },
  { date: '2024-11', equity: 120000, vaultFloor: 96600, cushion: 23400, drawdown: -1.6 },
  { date: '2024-12', equity: 126000, vaultFloor: 98200, cushion: 27800, drawdown: 0 },
];

export default function EquityCurve() {
  const [data, setData] = useState(fallbackData);
  const [vaultSummary, setVaultSummary] = useState({ floor: 98200, cushion: 27800 });

  useEffect(() => {
    // 1. Fetch historical equity snapshots
    api.get('/risk/equity-curve')
      .then((d) => {
        if (Array.isArray(d) && d.length > 0) setData(d);
      })
      .catch((err) => console.error('Failed to fetch equity curve', err));

    // 2. Fetch live telemetry for Two-Tier Vault Engine
    api.get('/telemetry/overview')
      .then((t) => {
        if (t?.vault) {
          setVaultSummary({
            floor: t.vault.vault_floor,
            cushion: t.vault.cushion,
          });
        }
      })
      .catch(() => {});
  }, []);

  return (
    <div className="flex flex-col h-full w-full justify-between">
      <div className="flex justify-between items-center mb-4">
        <div>
          <span className="text-emerald-400 font-bold text-xl mr-2">Two-Tier Equity Curve</span>
          <span className="text-slate-400 text-sm">Protected Vault Floor & Active Cushion</span>
        </div>
        <div className="flex items-center gap-3 text-xs font-mono">
          <span className="flex items-center gap-1 text-amber-400">
            <span className="w-2.5 h-0.5 bg-amber-400 inline-block border-b border-dashed" />
            Floor: ${vaultSummary.floor.toLocaleString()}
          </span>
          <span className="flex items-center gap-1 text-emerald-400">
            <span className="w-2.5 h-2.5 rounded-sm bg-emerald-500/20 border border-emerald-400 inline-block" />
            Cushion: ${vaultSummary.cushion.toLocaleString()}
          </span>
        </div>
      </div>
      
      <div className="flex-grow w-full h-full relative">
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={data} margin={{ top: 10, right: 0, left: -20, bottom: 0 }}>
            <defs>
              <linearGradient id="colorEquity" x1="0" y1="0" x2="0" y2="1">
                <stop offset="5%" stopColor="#34d399" stopOpacity={0.3}/>
                <stop offset="95%" stopColor="#34d399" stopOpacity={0}/>
              </linearGradient>
            </defs>
            <CartesianGrid strokeDasharray="3 3" stroke="#334155" opacity={0.5} vertical={false} />
            <XAxis dataKey="date" stroke="#94a3b8" fontSize={12} tickLine={false} axisLine={false} />
            <YAxis yAxisId="left" stroke="#94a3b8" fontSize={12} tickLine={false} axisLine={false} tickFormatter={(value) => `$${(value/1000).toFixed(0)}k`} />
            <YAxis yAxisId="right" orientation="right" stroke="#f87171" fontSize={12} tickLine={false} axisLine={false} tickFormatter={(value) => `${value}%`} />
            <Tooltip 
              contentStyle={{ backgroundColor: '#1e293b', borderColor: '#334155', borderRadius: '0.5rem' }}
              itemStyle={{ color: '#e2e8f0' }}
            />
            <Area yAxisId="left" type="monotone" dataKey="equity" stroke="#34d399" strokeWidth={2} fillOpacity={1} fill="url(#colorEquity)" name="Active Equity" />
            <Line yAxisId="left" type="monotone" dataKey="vaultFloor" stroke="#f59e0b" strokeWidth={2} strokeDasharray="5 5" dot={false} name="Vault Floor F_V" />
            <Bar yAxisId="right" dataKey="drawdown" fill="#f87171" opacity={0.5} barSize={20} name="Drawdown %" />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}
