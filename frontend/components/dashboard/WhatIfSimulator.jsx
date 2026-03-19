"use client";

import React, { useState } from 'react';

export default function WhatIfSimulator({ baseSharpe = 2.45, baseReturn = 18.5, baseDD = 4.2 }) {
  const [slippageMultiplier, setSlippageMultiplier] = useState(1.0);
  const [commissionRate, setCommissionRate] = useState(0.005);
  const [latencyMs, setLatencyMs] = useState(5.0);

  // Extremely basic heuristic recalculation for UI demo purposes
  const simSharpe = Math.max(0, baseSharpe - (slippageMultiplier - 1.0) * 0.5 - (latencyMs > 5 ? (latencyMs-5)*0.1 : 0));
  const simReturn = Math.max(0, baseReturn - (slippageMultiplier - 1.0) * 2.0 - (commissionRate - 0.005) * 1000);
  const simDD = baseDD + (slippageMultiplier - 1.0) * 1.5;

  return (
    <div className="flex flex-col h-full w-full gap-6">
      <div className="grid grid-cols-2 gap-4">
        <div>
          <label className="text-xs text-slate-400 block mb-2">Slippage Shock Mutliplier: {slippageMultiplier}x</label>
          <input 
            type="range" 
            min="1.0" max="5.0" step="0.5" 
            value={slippageMultiplier} 
            onChange={(e) => setSlippageMultiplier(parseFloat(e.target.value))}
            className="w-full accent-blue-500"
          />
        </div>
        <div>
          <label className="text-xs text-slate-400 block mb-2">Latency Penalty: {latencyMs}ms</label>
          <input 
            type="range" 
            min="1.0" max="50.0" step="1.0" 
            value={latencyMs} 
            onChange={(e) => setLatencyMs(parseFloat(e.target.value))}
            className="w-full accent-rose-500"
          />
        </div>
        <div className="col-span-2">
          <label className="text-xs text-slate-400 block mb-2">Commission Rate: {(commissionRate*100).toFixed(3)}%</label>
          <input 
            type="range" 
            min="0.000" max="0.05" step="0.001" 
            value={commissionRate} 
            onChange={(e) => setCommissionRate(parseFloat(e.target.value))}
            className="w-full accent-emerald-500"
          />
        </div>
      </div>

      <div className="flex-grow flex flex-col justify-end">
        <div className="bg-slate-900 border border-slate-700/50 rounded-lg p-4 grid grid-cols-3 gap-2 text-center">
          <div>
            <div className="text-xs text-slate-500">Sim. Sharpe</div>
            <div className={`text-xl font-bold ${simSharpe < 1.0 ? 'text-rose-400' : 'text-emerald-400'}`}>
              {simSharpe.toFixed(2)}
            </div>
          </div>
          <div className="border-l border-r border-slate-700/50">
            <div className="text-xs text-slate-500">Sim. CAGR</div>
            <div className={`text-xl font-bold ${simReturn < 10.0 ? 'text-amber-400' : 'text-emerald-400'}`}>
              {simReturn.toFixed(1)}%
            </div>
          </div>
          <div>
            <div className="text-xs text-slate-500">Sim. DD</div>
            <div className={`text-xl font-bold ${simDD > 10.0 ? 'text-rose-400' : 'text-white'}`}>
              -{simDD.toFixed(1)}%
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
