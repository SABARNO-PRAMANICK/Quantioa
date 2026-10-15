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

  const renderPaperBadge = () => (
    <div 
      style={{
        display: 'flex', alignItems: 'center', gap: '6px',
        background: 'rgba(16, 185, 129, 0.12)', color: '#34d399',
        border: '1px solid rgba(16, 185, 129, 0.3)', borderRadius: '16px',
        padding: '4px 10px', fontSize: '12px', fontWeight: 600,
      }}
      title="Live Paper Trading active on Hyperliquid L1 with realistic matching engine"
    >
      <span style={{ width: 6, height: 6, borderRadius: '50%', backgroundColor: '#34d399', boxShadow: '0 0 6px #34d399' }} />
      Live Paper Trading
    </div>
  );

  if (!status) return renderPaperBadge();

  const checkBrokerStatus = (brokerData) => {
    if (!brokerData) return { isConnected: false, isWarning: false, isExpired: false };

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

    return { isConnected, isExpired, isWarning };
  };

  const getConsolidatedStatus = () => {
    const mainnetStatus = checkBrokerStatus(status.hyperliquid_mainnet);
    const testnetStatus = checkBrokerStatus(status.hyperliquid_testnet);

    const anyWarning = mainnetStatus.isWarning || testnetStatus.isWarning;
    const anyConnected = (mainnetStatus.isConnected && !mainnetStatus.isExpired) || 
                         (testnetStatus.isConnected && !testnetStatus.isExpired);

    if (anyWarning) {
      return "WARNING";
    } else if (anyConnected) {
      return "CONNECTED";
    } else {
      return "DISCONNECTED";
    }
  };

  const consolidatedState = getConsolidatedStatus();

  if (consolidatedState === "DISCONNECTED") {
    return (
      <div 
        style={{
          display: 'flex', alignItems: 'center', gap: '6px',
          background: 'rgba(16, 185, 129, 0.12)', color: '#34d399',
          border: '1px solid rgba(16, 185, 129, 0.3)', borderRadius: '16px',
          padding: '4px 10px', fontSize: '12px', fontWeight: 600,
        }}
        title="Live Paper Trading active on Hyperliquid L1 with realistic matching engine"
      >
        <span style={{ width: 6, height: 6, borderRadius: '50%', backgroundColor: '#34d399', boxShadow: '0 0 6px #34d399' }} />
        Live Paper Trading
      </div>
    );
  }

  if (consolidatedState === "WARNING") {
    return (
      <div 
        style={{
          display: 'flex', alignItems: 'center', gap: '6px',
          background: 'rgba(245, 158, 11, 0.15)', color: '#f59e0b',
          border: '1px solid rgba(245, 158, 11, 0.3)', borderRadius: '16px',
          padding: '4px 10px', fontSize: '12px', fontWeight: 600,
        }}
        title="One or more broker tokens expire soon"
      >
        <AlertTriangle size={14} /> 
        Vault Connection Expiring
      </div>
    );
  }

  // CONNECTED STATE
  return (
    <div 
      style={{
        display: 'flex', alignItems: 'center', gap: '6px',
        background: 'rgba(16, 185, 129, 0.1)', color: '#10b981',
        border: '1px solid rgba(16, 185, 129, 0.2)', borderRadius: '16px',
        padding: '4px 10px', fontSize: '12px', fontWeight: 600,
      }}
      title="Broker connected and healthy"
    >
      <span style={{ width: 6, height: 6, borderRadius: '50%', backgroundColor: '#10b981' }} />
      Vault Connected
    </div>
  );
}
