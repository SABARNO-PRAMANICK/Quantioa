"use client";

import React, { useState, useEffect, useRef } from 'react';
import { createChart } from 'lightweight-charts';

// Sample OHLCV Data
const sampleData = [
  { time: '2023-12-01', open: 21980, high: 22050, low: 21950, close: 22010 },
  { time: '2023-12-02', open: 22010, high: 22100, low: 22000, close: 22080 },
  { time: '2023-12-03', open: 22080, high: 22150, low: 22050, close: 22120 },
  { time: '2023-12-04', open: 22120, high: 22180, low: 22100, close: 22160 },
  { time: '2023-12-05', open: 22160, high: 22200, low: 22100, close: 22110 },
  { time: '2023-12-06', open: 22110, high: 22150, low: 22050, close: 22080 },
  { time: '2023-12-07', open: 22080, high: 22120, low: 22000, close: 22050 },
  { time: '2023-12-08', open: 22050, high: 22100, low: 21980, close: 22090 },
  { time: '2023-12-09', open: 22090, high: 22150, low: 22050, close: 22110 },
  { time: '2023-12-10', open: 22110, high: 22250, low: 22100, close: 22220 },
  { time: '2023-12-11', open: 22220, high: 22280, low: 22150, close: 22180 },
  { time: '2023-12-12', open: 22180, high: 22250, low: 22120, close: 22240 },
  { time: '2023-12-13', open: 22240, high: 22300, low: 22200, close: 22280 },
  { time: '2023-12-14', open: 22280, high: 22350, low: 22250, close: 22320 },
  { time: '2023-12-15', open: 22320, high: 22380, low: 22280, close: 22350 },
];

export default function BarReplay({ symbol = "BTC/USDT" }) {
  const [isPlaying, setIsPlaying] = useState(false);
  const [progress, setProgress] = useState(0);
  const [speed, setSpeed] = useState(1);
  const [currentBar, setCurrentBar] = useState(sampleData[0]);
  
  const chartContainerRef = useRef();
  const chartRef = useRef(null);
  const seriesRef = useRef(null);
  const currentIndexRef = useRef(0);

  useEffect(() => {
    if (!chartContainerRef.current) return;

    const chart = createChart(chartContainerRef.current, {
      layout: {
        background: { type: 'solid', color: 'transparent' },
        textColor: '#94a3b8',
      },
      grid: {
        vertLines: { color: 'rgba(51, 65, 85, 0.5)' },
        horzLines: { color: 'rgba(51, 65, 85, 0.5)' },
      },
      timeScale: {
        timeVisible: true,
        secondsVisible: false,
      },
      rightPriceScale: {
        borderVisible: false,
      },
    });

    const candlestickSeries = chart.addCandlestickSeries({
      upColor: '#34d399',
      downColor: '#f87171',
      borderVisible: false,
      wickUpColor: '#34d399',
      wickDownColor: '#f87171',
    });

    candlestickSeries.setData([sampleData[0]]);
    
    chartRef.current = chart;
    seriesRef.current = candlestickSeries;

    const handleResize = () => {
      chart.applyOptions({ width: chartContainerRef.current.clientWidth, height: chartContainerRef.current.clientHeight });
    };

    window.addEventListener('resize', handleResize);

    return () => {
      window.removeEventListener('resize', handleResize);
      chart.remove();
    };
  }, []);

  // Playback logic
  useEffect(() => {
    let interval;
    if (isPlaying) {
      interval = setInterval(() => {
        const nextIndex = currentIndexRef.current + 1;
        
        if (nextIndex >= sampleData.length) {
          setIsPlaying(false);
          setProgress(100);
          return;
        }

        currentIndexRef.current = nextIndex;
        const nextBar = sampleData[nextIndex];
        
        if (seriesRef.current) {
          seriesRef.current.update(nextBar);
        }
        
        setCurrentBar(nextBar);
        setProgress((nextIndex / (sampleData.length - 1)) * 100);
        
      }, 1000 / speed);
    }
    return () => clearInterval(interval);
  }, [isPlaying, speed]);

  const handleReset = () => {
    setIsPlaying(false);
    setProgress(0);
    currentIndexRef.current = 0;
    setCurrentBar(sampleData[0]);
    if (seriesRef.current) {
      seriesRef.current.setData([sampleData[0]]);
    }
  };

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

      <div className="flex-grow border border-slate-700/50 bg-slate-900/50 rounded-lg mb-4 relative overflow-hidden" ref={chartContainerRef}>
        <div className="absolute top-2 left-2 z-10 text-xs flex gap-2">
          <span className="text-slate-400">O:</span><span className="text-white mr-2">{currentBar.open.toFixed(1)}</span>
          <span className="text-slate-400">H:</span><span className="text-white mr-2">{currentBar.high.toFixed(1)}</span>
          <span className="text-slate-400">L:</span><span className="text-white mr-2">{currentBar.low.toFixed(1)}</span>
          <span className="text-slate-400">C:</span><span className="text-white">{currentBar.close.toFixed(1)}</span>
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
              onClick={handleReset}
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
            <button className="p-2 bg-slate-800 hover:bg-slate-700 rounded text-slate-300 opacity-50 cursor-not-allowed">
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
