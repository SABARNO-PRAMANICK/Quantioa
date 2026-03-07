"use client";

import { useState, useEffect } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Shield, Link2, Unlink, Activity, CheckCircle, XCircle } from "lucide-react";
import styles from "./page.module.css";
import { api } from "../../lib/api";

export default function SettingsPage() {
  const [isLoading, setIsLoading] = useState(true);
  const [brokers, setBrokers] = useState({
    upstox: { connected: false },
    zerodha: { connected: false }
  });

  const [toastMessage, setToastMessage] = useState("");

  // Handle post-OAuth redirect
  useEffect(() => {
    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      if (params.get("status") === "success") {
        const broker = params.get("broker") || "Broker";
        setToastMessage(`Successfully connected to ${broker}!`);
        setTimeout(() => setToastMessage(""), 4000);
        window.history.replaceState({}, document.title, window.location.pathname);
      }
    }
  }, []);

  // Fetch true connection status from backend
  useEffect(() => {
    const fetchBrokerStatus = async () => {
      try {
        const statuses = await api.get("/auth/broker/status");
        if (statuses) {
          setBrokers({
            upstox: statuses.upstox || { connected: false },
            zerodha: statuses.zerodha || { connected: false }
          });
        }
      } catch (err) {
        console.error("Failed to load broker status:", err);
      } finally {
        setIsLoading(false);
      }
    };
    
    fetchBrokerStatus();
  }, []);

  const handleConnect = async (provider) => {
    try {
      // Directs backend to generate an OAuth URL
      const res = await api.get(`/auth/oauth/${provider}/authorize`);
      if (res && res.authorization_url) {
        // Leave the React App, go to broker login
        window.location.href = res.authorization_url;
      }
    } catch (err) {
      alert(`Could not construct ${provider} OAuth request.`);
    }
  };

  const handleDisconnect = async (provider) => {
    try {
      await api.delete(`/auth/broker/${provider}/disconnect`);
      const updatedBrokers = { ...brokers };
      updatedBrokers[provider] = { connected: false };
      setBrokers(updatedBrokers);
    } catch (err) {
      console.error(`Failed to disconnect ${provider}:`, err);
      alert(`Could not disconnect ${provider}. Please try again.`);
    }
  };

  if (isLoading) {
    return <div style={{ padding: '24px', color: '#FFF0F5' }}>Loading broker configurations...</div>;
  }

  return (
    <motion.div 
      className={styles.container}
      initial={{ opacity: 0, y: 20 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.4 }}
    >
      <AnimatePresence>
        {toastMessage && (
          <motion.div
            initial={{ opacity: 0, y: -20 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -20 }}
            style={{
              background: '#10B981', color: 'white', padding: '12px 24px',
              borderRadius: '8px', marginBottom: '20px', display: 'flex',
              alignItems: 'center', gap: '8px'
            }}
          >
            <CheckCircle size={18} />
            {toastMessage}
          </motion.div>
        )}
      </AnimatePresence>
      
      <h1 className={styles.title}>Broker Connections</h1>
      <p className={styles.subtitle}>
        Manage your authenticated sessions for Live Capital Deployment. The AI Engine automatically scales order sizes based on the connected broker&apos;s available margins.
      </p>

      {/* Upstox Card */}
      <div className={styles.card}>
        <div className={styles.cardLeft}>
          <div className={styles.brokerIcon}>
            <Activity size={24} />
          </div>
          <div className={styles.brokerInfo}>
            <h3>Upstox API v3</h3>
            <p>High-frequency historical data & sub-millisecond execution routing.</p>
            <div style={{ marginTop: '8px' }}>
              {brokers.upstox.connected ? (
                <span className={`${styles.statusBadge} ${styles.statusConnected}`}>
                  <CheckCircle size={12} /> Connected
                </span>
              ) : (
                <span className={`${styles.statusBadge} ${styles.statusDisconnected}`}>
                  <XCircle size={12} /> Disconnected
                </span>
              )}
            </div>
          </div>
        </div>
        <div className={styles.cardRight}>
          {brokers.upstox.connected ? (
            <button className={styles.disconnectBtn} onClick={() => handleDisconnect("upstox")}>
              <Unlink size={16} style={{ marginRight: '6px' }} /> Disconnect
            </button>
          ) : (
            <button className={styles.connectBtn} onClick={() => handleConnect("upstox")}>
              <Link2 size={16} /> Authorize Broker
            </button>
          )}
        </div>
      </div>

      {/* Zerodha Card */}
      <div className={styles.card}>
        <div className={styles.cardLeft}>
          <div className={styles.brokerIcon}>
            <Shield size={24} />
          </div>
          <div className={styles.brokerInfo}>
            <h3>Zerodha Kite Connect</h3>
            <p>Industry-standard reliable order placement and margin reporting.</p>
            <div style={{ marginTop: '8px' }}>
              {brokers.zerodha.connected ? (
                <span className={`${styles.statusBadge} ${styles.statusConnected}`}>
                  <CheckCircle size={12} /> Connected
                </span>
              ) : (
                <span className={`${styles.statusBadge} ${styles.statusDisconnected}`}>
                  <XCircle size={12} /> Disconnected
                </span>
              )}
            </div>
          </div>
        </div>
        <div className={styles.cardRight}>
          {brokers.zerodha.connected ? (
            <button className={styles.disconnectBtn} onClick={() => handleDisconnect("zerodha")}>
              <Unlink size={16} style={{ marginRight: '6px' }} /> Disconnect
            </button>
          ) : (
            <button className={styles.connectBtn} onClick={() => handleConnect("zerodha")}>
              <Link2 size={16} /> Authorize Broker
            </button>
          )}
        </div>
      </div>

    </motion.div>
  );
}
