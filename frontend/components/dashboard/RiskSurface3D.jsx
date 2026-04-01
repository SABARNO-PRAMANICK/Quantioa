"use client";

import React, { useMemo } from 'react';
import dynamic from 'next/dynamic';

const Plot = dynamic(() => import('react-plotly.js'), { ssr: false, loading: () => (
  <div className="absolute inset-0 flex flex-col items-center justify-center bg-slate-900 rounded-lg animate-pulse z-10 border border-slate-700/50">
    <div className="w-12 h-12 border-4 border-emerald-500/30 border-t-emerald-500 rounded-full animate-spin mb-4"></div>
    <span className="text-sm font-mono text-emerald-400 tracking-wider">INITIALIZING PLOTLY...</span>
  </div>
) });

export default function RiskSurface3D() {
  const data = useMemo(() => {
    // Generate Sample 20x20 Grid: (FastMA, SlowMA) -> Sharpe
    const z = [];
    const _color = []; // Map to Drawdown
    for (let i = 0; i < 20; i++) {
        let zRow = [];
        let cRow = [];
        for (let j = 0; j < 20; j++) {
            const fast = i * 2 + 5;
            const slow = j * 5 + 20;
            
            // Fake sharp function that peaks around fast=15, slow=60
            const dist = Math.sqrt(Math.pow(fast - 15, 2) + Math.pow(slow - 60, 2));
            const sharpe = Math.max(0, 3 - dist * 0.05);
            zRow.push(sharpe);
            
            // Fake drawdown function that increases as parameters get too extreme
            const dd = Math.min(20, Math.max(2, dist * 0.3));
            cRow.push(dd); // Higher DD = Red, Lower DD = Green
        }
        z.push(zRow);
        _color.push(cRow);
    }
    return [{
        z: z,
        surfacecolor: _color,
        type: 'surface',
        colorscale: [
            [0, '#34d399'], // Green for low DD
            [0.5, '#f59e0b'], // Amber for mid DD
            [1, '#e11d48']  // Red for high DD
        ],
        colorbar: {
            title: 'Max Drawdown (%)',
            titleside: 'right',
            titlefont: { color: '#94a3b8' },
            tickfont: { color: '#94a3b8' }
        }
    }];
  }, []);

  return (
    <div className="h-full w-full flex flex-col relative">
      <div className="absolute top-0 left-0 p-4 z-10 pointer-events-none">
        <h4 className="text-emerald-400 font-bold tracking-widest text-lg shadow-black drop-shadow-md">PARAMETER OPTIMIZATION TRACT</h4>
        <p className="text-slate-400 text-xs max-w-xs mt-2 leading-relaxed shadow-black drop-shadow-md">
          Interactive Plotly.js environment plotting [Sharpe Ratio] bounded by [Max Drawdown] across parameter domains.
        </p>
      </div>
      
      <div className="flex-grow w-full h-full bg-slate-900 rounded-lg border border-slate-700/50 overflow-hidden relative">
        <Plot
          data={data}
          layout={{
            autosize: true,
            margin: { l: 0, r: 0, b: 0, t: 0 },
            paper_bgcolor: 'rgba(0,0,0,0)',
            plot_bgcolor: 'rgba(0,0,0,0)',
            scene: {
              xaxis: { 
                 title: 'Fast MA', 
                 color: '#94a3b8', 
                 gridcolor: '#334155',
                 backgroundcolor: '#0f172a',
                 showbackground: true
              },
              yaxis: { 
                 title: 'Slow MA', 
                 color: '#94a3b8', 
                 gridcolor: '#334155',
                 backgroundcolor: '#0f172a',
                 showbackground: true
              },
              zaxis: { 
                 title: 'Sharpe Ratio', 
                 color: '#94a3b8', 
                 gridcolor: '#334155',
                 backgroundcolor: '#0f172a',
                 showbackground: true
              },
              camera: {
                eye: { x: 1.5, y: 1.5, z: 1.2 }
              }
            }
          }}
          useResizeHandler={true}
          style={{ width: "100%", height: "100%" }}
          config={{ displayModeBar: false }}
        />
      </div>
    </div>
  );
}
