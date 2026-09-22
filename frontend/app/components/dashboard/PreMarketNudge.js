"use client";

import { useEffect, useState } from "react";
import { AlertCircle } from "lucide-react";
import { api } from "../../lib/api";
import { usePathname } from "next/navigation";
import styles from "./PreMarketNudge.module.css";

export function PreMarketNudge() {
  const [status, setStatus] = useState(null);
  const pathname = usePathname();

  useEffect(() => {
    const fetchStatus = async () => {
      try {
        const data = await api.get("/auth/broker/status");
        setStatus(data);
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

  const renderBanner = (brokerName, brokerData) => {
    if (!brokerData || brokerData.connected) return null;
    
    let timeStr = "recently";
    if (brokerData.expires_at) {
        const date = new Date(brokerData.expires_at);
        timeStr = date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    }

    const displayName = brokerName === 'hyperliquid_mainnet' ? 'Mainnet' : 'Testnet';

    return (
      <div key={brokerName} className={styles.nudgeBanner}>
        <AlertCircle size={18} className={styles.icon} />
        <div>
          Your {displayName} session expired at {timeStr}.{" "}
          <button className={styles.linkBtn} onClick={() => handleReconnect(brokerName)}>
            Click here to reconnect
          </button>
        </div>
      </div>
    );
  };

  return (
    <div className={styles.nudgeContainer}>
      {renderBanner("hyperliquid_mainnet", status?.hyperliquid_mainnet)}
      {renderBanner("hyperliquid_testnet", status?.hyperliquid_testnet)}
    </div>
  );
}
