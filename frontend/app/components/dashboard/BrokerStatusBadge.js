"use client";

import { useState, useEffect } from "react";
import { AlertCircle, AlertTriangle } from "lucide-react";
import { api } from "../../lib/api";
import { usePathname } from "next/navigation";

export function BrokerStatusBadge() {
  const [status, setStatus] = useState(null);
  const [currentTime, setCurrentTime] = useState(0);
  const pathname = usePathname();

  useEffect(() => {
    const fetchStatus = async () => {
      try {
        const data = await api.get("/auth/broker/status");
        setStatus(data);
        setCurrentTime(Date.now());
      } catch (err) {
        console.error("Broker status poll failed", err);
      }
    };
    fetchStatus();
    const interval = setInterval(fetchStatus, 60000);
    return () => clearInterval(interval);
  }, []);

  if (!status) return null;

  const handleReconnect = async (broker) => {
    try {
      const returnTo = encodeURIComponent(pathname);
      const res = await api.get(`/auth/oauth/${broker}/authorize?return_to=${returnTo}`);
      if (res && res.authorization_url) {
        window.location.assign(res.authorization_url);
      }
    } catch (err) {
      console.error(err);
    }
  };

  const renderPill = (brokerName, brokerData) => {
    if (!brokerData) return null;

    const isConnected = brokerData.connected;
    const isExpired = brokerData.expired;
    let isWarning = false;

    if (isConnected && !isExpired && brokerData.expires_at) {
      const expiresAt = new Date(brokerData.expires_at).getTime();
      const diffMinutes = (expiresAt - currentTime) / (1000 * 60);
      if (diffMinutes <= 60 && diffMinutes > 0) {
        isWarning = true;
      }
    }

    const titleCaseName = brokerName.charAt(0).toUpperCase() + brokerName.slice(1);

    if (!isConnected || isExpired) {
      // 🔴 RED STATE
      return (
        <button 
          key={brokerName}
          style={{
            display: 'flex', alignItems: 'center', gap: '6px',
            background: 'rgba(239, 68, 68, 0.15)', color: '#ef4444',
            border: '1px solid rgba(239, 68, 68, 0.3)', borderRadius: '16px',
            padding: '4px 10px', fontSize: '12px', fontWeight: 600,
            cursor: 'pointer'
          }}
          onClick={() => handleReconnect(brokerName)}
          title={`Click to reconnect ${titleCaseName}`}
        >
          <AlertCircle size={14} /> 
          {isExpired ? `${titleCaseName} Expired` : `${titleCaseName} Disconnected`}
        </button>
      );
    }

    if (isWarning) {
      // 🟡 YELLOW STATE
      return (
        <button 
          key={brokerName}
          style={{
            display: 'flex', alignItems: 'center', gap: '6px',
            background: 'rgba(245, 158, 11, 0.15)', color: '#f59e0b',
            border: '1px solid rgba(245, 158, 11, 0.3)', borderRadius: '16px',
            padding: '4px 10px', fontSize: '12px', fontWeight: 600,
            cursor: 'pointer'
          }}
          onClick={() => handleReconnect(brokerName)}
          title={`Token expires soon. Click to renew ${titleCaseName}`}
        >
          <AlertTriangle size={14} /> 
          {titleCaseName} 
        </button>
      );
    }

    // 🟢 GREEN STATE
    return (
      <div 
        key={brokerName}
        style={{
          display: 'flex', alignItems: 'center', gap: '6px',
          background: 'rgba(16, 185, 129, 0.1)', color: '#10b981',
          border: '1px solid rgba(16, 185, 129, 0.2)', borderRadius: '16px',
          padding: '4px 10px', fontSize: '12px', fontWeight: 600,
        }}
      >
        <span style={{ width: 6, height: 6, borderRadius: '50%', backgroundColor: '#10b981' }} />
        {titleCaseName} 
      </div>
    );
  };

  return (
    <div style={{ display: 'flex', gap: '8px' }}>
      {renderPill("upstox", status.upstox)}
      {renderPill("zerodha", status.zerodha)}
    </div>
  );
}
