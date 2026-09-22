"use client";

import { useState, useEffect } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Shield, Link2, Unlink, Activity, CheckCircle, XCircle } from "lucide-react";
import styles from "./page.module.css";
import { api } from "../../lib/api";

export default function SettingsPage() {
  const [isLoading, setIsLoading] = useState(true);
  const [brokers, setBrokers] = useState({
    hyperliquid_mainnet: { connected: false },
    hyperliquid_testnet: { connected: false }
  });

  const [toastMessage, setToastMessage] = useState("");
  const [toastType, setToastType] = useState("success"); // success or error
  
  // Modal state
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [activeProvider, setActiveProvider] = useState("");
  const [apiCreds, setApiCreds] = useState({
    api_key: "",
    api_secret: "",
    redirect_uri: ""
  });
  const [isSubmitting, setIsSubmitting] = useState(false);

  // Handle post-OAuth redirect
  useEffect(() => {
    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      if (params.get("status") === "success") {
        const broker = params.get("broker") || "Broker";
        setToastMessage(`Successfully connected to ${broker}!`);
        setToastType("success");
        setTimeout(() => setToastMessage(""), 4000);
        window.history.replaceState({}, document.title, window.location.pathname);
      } else if (params.get("error")) {
        setToastMessage(`Failed to connect: ${params.get("error")}`);
        setToastType("error");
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
            hyperliquid_mainnet: statuses.hyperliquid_mainnet || { connected: false },
            hyperliquid_testnet: statuses.hyperliquid_testnet || { connected: false }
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

  const handleConnectClick = (provider) => {
    setActiveProvider(provider);
    
    // Suggest the correct redirect URI based on the current environment to avoid 404s during OAuth callback
    const defaultUri = typeof window !== "undefined" && window.location.hostname === "localhost" 
      ? `http://localhost:8000/api/v1/auth/oauth/${provider}/callback` 
      : `https://api.quantioa.com/api/v1/auth/oauth/${provider}/callback`;

    setApiCreds({
      api_key: "",
      api_secret: "",
      redirect_uri: defaultUri
    });
    setIsModalOpen(true);
  };
  
  const handleSaveCredentialsAndConnect = async (e) => {
    e.preventDefault();
    setIsSubmitting(true);
    try {
      // 1. Save credentials
      await api.post(`/auth/broker/${activeProvider}/credentials`, apiCreds);
      
      // 2. Directs backend to generate an OAuth URL
      const res = await api.get(`/auth/oauth/${activeProvider}/authorize`);
      if (res && res.authorization_url) {
        // Leave the React App, go to broker login
        window.location.href = res.authorization_url;
      }
    } catch (err) {
      alert(`Could not construct ${activeProvider} OAuth request. Ensure credentials are correct.`);
      setIsSubmitting(false);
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
              background: toastType === 'success' ? '#10B981' : '#EF4444', 
              color: 'white', padding: '12px 24px',
              borderRadius: '8px', marginBottom: '20px', display: 'flex',
              alignItems: 'center', gap: '8px'
            }}
          >
            {toastType === 'success' ? <CheckCircle size={18} /> : <XCircle size={18} />}
            {toastMessage}
          </motion.div>
        )}
      </AnimatePresence>
      
      {/* Configuration Modal */}
      <AnimatePresence>
        {isModalOpen && (
          <div className={styles.modalOverlay} onClick={() => setIsModalOpen(false)}>
            <motion.div 
              className={styles.modalContent}
              initial={{ opacity: 0, scale: 0.95 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={{ opacity: 0, scale: 0.95 }}
              onClick={(e) => e.stopPropagation()}
            >
              <div className={styles.modalHeader}>
                <h2>Configure {activeProvider.charAt(0).toUpperCase() + activeProvider.slice(1)} API</h2>
                <button className={styles.closeBtn} onClick={() => setIsModalOpen(false)}>
                  <XCircle size={20} />
                </button>
              </div>
              
              <form onSubmit={handleSaveCredentialsAndConnect} className={styles.modalForm}>
                <div className={styles.formGroup}>
                  <label>Client ID / API Key</label>
                  <input 
                    type="text" 
                    required 
                    value={apiCreds.api_key}
                    onChange={(e) => setApiCreds({...apiCreds, api_key: e.target.value})}
                    placeholder="Enter your broker API key"
                  />
                </div>
                
                <div className={styles.formGroup}>
                  <label>Client Secret</label>
                  <input 
                    type="password" 
                    required 
                    value={apiCreds.api_secret}
                    onChange={(e) => setApiCreds({...apiCreds, api_secret: e.target.value})}
                    placeholder="Enter your broker API secret"
                  />
                </div>

                <div className={styles.formGroup}>
                  <label>Redirect URI</label>
                  <input 
                    type="text" 
                    required 
                    value={apiCreds.redirect_uri}
                    onChange={(e) => setApiCreds({...apiCreds, redirect_uri: e.target.value})}
                    placeholder="e.g. 0xYourWalletAddress"
                  />
                  <small style={{display: 'block', marginTop: '4px', color: '#9CA3AF', fontSize: '12px'}}>
                    Ensure this exactly matches the Redirect URI in your broker developer dashboard.
                  </small>
                </div>
                
                <div className={styles.modalFooter}>
                  <button type="button" className={styles.cancelBtn} onClick={() => setIsModalOpen(false)}>
                    Cancel
                  </button>
                  <button type="submit" className={styles.connectSubmitBtn} disabled={isSubmitting}>
                    {isSubmitting ? "Connecting..." : "Save & Authorize"}
                  </button>
                </div>
              </form>
            </motion.div>
          </div>
        )}
      </AnimatePresence>
      
      <h1 className={styles.title}>Broker Connections</h1>
      <p className={styles.subtitle}>
        Manage your authenticated sessions for Live Capital Deployment. The AI Engine automatically scales order sizes based on the connected broker&apos;s available margins.
      </p>

      {/* Hyperliquid Mainnet Card */}
      <div className={styles.card}>
        <div className={styles.cardLeft}>
          <div className={styles.brokerIcon}>
            <Activity size={24} />
          </div>
          <div className={styles.brokerInfo}>
            <h3>Hyperliquid Mainnet</h3>
            <p>L1 AppChain for high-frequency crypto perpetuals execution.</p>
            <div style={{ marginTop: '8px' }}>
              {brokers.hyperliquid_mainnet.connected ? (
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
          {brokers.hyperliquid_mainnet.connected ? (
            <button className={styles.disconnectBtn} onClick={() => handleDisconnect("hyperliquid_mainnet")}>
              <Unlink size={16} style={{ marginRight: '6px' }} /> Disconnect
            </button>
          ) : (
            <button className={styles.connectBtn} onClick={() => handleConnectClick("hyperliquid_mainnet")}>
              <Link2 size={16} /> Connect Wallet
            </button>
          )}
        </div>
      </div>

      {/* Hyperliquid Testnet Card */}
      <div className={styles.card}>
        <div className={styles.cardLeft}>
          <div className={styles.brokerIcon}>
            <Shield size={24} />
          </div>
          <div className={styles.brokerInfo}>
            <h3>Hyperliquid Testnet</h3>
            <p>Simulated L1 environment for forward-testing and vault validation.</p>
            <div style={{ marginTop: '8px' }}>
              {brokers.hyperliquid_testnet.connected ? (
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
          {brokers.hyperliquid_testnet.connected ? (
            <button className={styles.disconnectBtn} onClick={() => handleDisconnect("hyperliquid_testnet")}>
              <Unlink size={16} style={{ marginRight: '6px' }} /> Disconnect
            </button>
          ) : (
            <button className={styles.connectBtn} onClick={() => handleConnectClick("hyperliquid_testnet")}>
              <Link2 size={16} /> Connect Wallet
            </button>
          )}
        </div>
      </div>

    </motion.div>
  );
}
