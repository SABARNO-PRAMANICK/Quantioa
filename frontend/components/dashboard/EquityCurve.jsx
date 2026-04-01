"use client";

import React, { useState, useEffect } from 'react';
import { AreaChart, Area, BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, ComposedChart } from 'recharts';
import { api } from '../../app/lib/api';

// Fallback data when API returns empty (first-time or no snapshots yet)
const fallbackData = [
  { date: '2024-01', equity: 100000, drawdown: 0 },
  { date: '2024-02', equity: 105000, drawdown: 0 },
  { date: '2024-03', equity: 102000, drawdown: -2.8 },
  { date: '2024-04', equity: 108000, drawdown: 0 },
  { date: '2024-05', equity: 104000, drawdown: -3.7 },
  { date: '2024-06', equity: 112000, drawdown: 0 },
  { date: '2024-07', equity: 115000, drawdown: 0 },
  { date: '2024-08', equity: 111000, drawdown: -3.4 },
  { date: '2024-09', equity: 118000, drawdown: 0 },
  { date: '2024-10', equity: 122000, drawdown: 0 },
  { date: '2024-11', equity: 120000, drawdown: -1.6 },
  { date: '2024-12', equity: 126000, drawdown: 0 },
];

export default function EquityCurve() {
  const [data, setData] = useState(fallbackData);

  useEffect(() => {
    api.get('/risk/equity-curve')
      .then((d) => {
        if (Array.isArray(d) && d.length > 0) setData(d);
      })
      .catch((err) => console.error('Failed to fetch equity curve', err));
  }, []);

  return (
    <div className="flex flex-col h-full w-full justify-between">
      <div className="flex justify-between items-center mb-4">
        <div>
          <span className="text-emerald-400 font-bold text-xl mr-2">Equity Curve</span>
          <span className="text-slate-400 text-sm">Cumulative P&L & Drawdown</span>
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
            <YAxis yAxisId="left" stroke="#94a3b8" fontSize={12} tickLine={false} axisLine={false} tickFormatter={(value) => `₹${(value/1000).toFixed(0)}k`} />
            <YAxis yAxisId="right" orientation="right" stroke="#f87171" fontSize={12} tickLine={false} axisLine={false} tickFormatter={(value) => `${value}%`} />
            <Tooltip 
              contentStyle={{ backgroundColor: '#1e293b', borderColor: '#334155', borderRadius: '0.5rem' }}
              itemStyle={{ color: '#e2e8f0' }}
            />
            <Area yAxisId="left" type="monotone" dataKey="equity" stroke="#34d399" strokeWidth={2} fillOpacity={1} fill="url(#colorEquity)" />
            <Bar yAxisId="right" dataKey="drawdown" fill="#f87171" opacity={0.5} barSize={20} />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}
