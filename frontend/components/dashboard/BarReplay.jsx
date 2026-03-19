"use client";

import React, { useState, useEffect } from 'react';

export default function BarReplay({ symbol = "NIFTY50" }) {
  const [isPlaying, setIsPlaying] = useState(false);
  const [progress, setProgress] = useState(0);
  const [speed, setSpeed] = useState(1);
  const [currentBar, setCurrentBar] = useState({ open: 22000, high: 22050, low: 21980, close: 22040 });

  // Simulate bar updates
  useEffect(() => {
    let interval;
    if (isPlaying) {
      interval = setInterval(() => {
        setProgress(p => {
          if (p >= 100) {
            setIsPlaying(false);
            return 100;
          }
          return p + 0.5;
        });
        
        // Random walk for generic demo
        setCurrentBar(prev => {
          const move = (Math.random() - 0.5) * 20;
          const newClose = prev.close + move;
          return {
            open: prev.close,
            close: newClose,
            high: Math.max(prev.close, newClose) + Math.abs(move/2),
            low: Math.min(prev.close, newClose) - Math.abs(move/2)
          };
        });
      }, 1000 / speed);
    }
    return () => clearInterval(interval);
  }, [isPlaying, speed]);

  return (
    <div className="flex flex-col h-full w-full justify-between">
      <div className="flex justify-between items-center mb-4">
        <div>
          <span className="text-emerald-400 font-bold text-xl mr-2">{symbol}</span>
          <span className="text-slate-400 text-sm">Historical Replay</span>
        </div>
        <div className="text-right">
          <div className={`text-lg font-mono ${currentBar.close >= currentBar.open ? 'text-emerald-400' : 'text-rose-400'}`}>
            {currentBar.close.toFixed(1)}
          </div>
        </div>
      </div>

      <div className="flex-grow flex items-center justify-center border border-slate-700/50 bg-slate-900/50 rounded-lg mb-4 relative overflow-hidden">
        {/* Placeholder for D3.js or LightweightCharts canvas */}
        <div className="text-slate-500 text-xs text-center p-4">
          <div className="mb-2">Advanced HTML5 Canvas Charting Engine here</div>
          <div className="flex justify-center gap-2">
            <span className="text-slate-400">O:</span><span className="text-white mr-2">{currentBar.open.toFixed(1)}</span>
            <span className="text-slate-400">H:</span><span className="text-white mr-2">{currentBar.high.toFixed(1)}</span>
            <span className="text-slate-400">L:</span><span className="text-white mr-2">{currentBar.low.toFixed(1)}</span>
            <span className="text-slate-400">C:</span><span className="text-white">{currentBar.close.toFixed(1)}</span>
          </div>
        </div>
      </div>

      <div className="space-y-3">
        {/* Progress Bar */}
        <div className="h-2 bg-slate-800 rounded-full overflow-hidden">
          <div 
            className="h-full bg-blue-500 transition-all duration-300 ease-linear"
            style={{ width: `${progress}%` }}
          />
        </div>

        {/* Controls */}
        <div className="flex justify-between items-center">
          <div className="flex gap-2">
            <button 
              onClick={() => { setIsPlaying(false); setProgress(0); }}
              className="p-2 bg-slate-800 hover:bg-slate-700 rounded text-slate-300"
            >
              ⏮
            </button>
            <button 
              onClick={() => setIsPlaying(!isPlaying)}
              className="px-4 py-2 bg-blue-600 hover:bg-blue-500 rounded text-white font-bold w-20"
            >
              {isPlaying ? 'PAUSE' : 'PLAY'}
            </button>
            <button className="p-2 bg-slate-800 hover:bg-slate-700 rounded text-slate-300">
              ⏭
            </button>
          </div>
          
          <div className="flex items-center gap-2">
            <span className="text-xs text-slate-400">Speed:</span>
            {[1, 5, 10, 50].map(s => (
              <button 
                key={s}
                onClick={() => setSpeed(s)}
                className={`px-2 py-1 rounded text-xs font-mono transition-colors ${speed === s ? 'bg-emerald-500/20 text-emerald-400 border border-emerald-500/50' : 'bg-slate-800 text-slate-400 border border-transparent'}`}
              >
                {s}x
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
