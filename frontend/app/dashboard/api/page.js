"use client";

import { useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  Key, Plus, Eye, EyeOff, Copy, Trash2, CheckCircle,
  Clock, Shield,
} from "lucide-react";
import styles from "./page.module.css";

// ── Mock Keys ────────────────────────────────────────────────────────────────

const mockKeys = [
  {
    id: "k1",
    name: "Production Bot",
    key: "qtoa_live_a1b2c3d4e5f6g7h8i9j0k1l2m3n4",
    type: "live",
    permissions: ["read", "trade"],
    createdAt: "Feb 12, 2026",
    lastUsed: "2 min ago",
  },
  {
    id: "k2",
    name: "Test Bot",
    key: "qtoa_test_x9y8w7v6u5t4s3r2q1p0o9n8m7l6",
    type: "sandbox",
    permissions: ["read"],
    createdAt: "Jan 28, 2026",
    lastUsed: "5 days ago",
  },
];

// ── Animation Variants ───────────────────────────────────────────────────────

const containerVariants = {
  hidden: { opacity: 0 },
  show: { opacity: 1, transition: { staggerChildren: 0.07 } },
};

const itemVariants = {
  hidden: { opacity: 0, y: 14 },
  show: { opacity: 1, y: 0, transition: { type: "spring", stiffness: 400, damping: 28 } },
};

function maskKey(key) {
  return key.slice(0, 10) + "••••••••" + key.slice(-4);
}

// ── Component ────────────────────────────────────────────────────────────────

export default function ApiKeysPage() {
  const [keys] = useState(mockKeys);
  const [revealed, setRevealed] = useState({});
  const [copied, setCopied] = useState(null);

  const toggleReveal = (id) => {
    setRevealed((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const copyKey = (id, key) => {
    navigator.clipboard.writeText(key);
    setCopied(id);
    setTimeout(() => setCopied(null), 2000);
  };

  return (
    <motion.div
      className={styles.container}
      variants={containerVariants}
      initial="hidden"
      animate="show"
    >
      <motion.div className={styles.pageHeader} variants={itemVariants}>
        <div>
          <h1 className={styles.pageTitle}>Broker Connections</h1>
          <p className={styles.pageSubtitle}>
            Manage programmatic access to the Quantioa trading engine.
          </p>
        </div>
        <button className={styles.generateBtn}>
          <Plus size={16} /> Generate Key
        </button>
      </motion.div>

      {/* Key Cards */}
      {keys.map((k) => (
        <motion.div key={k.id} className={styles.keyCard} variants={itemVariants}>
          <div className={styles.keyTop}>
            <div className={styles.keyIcon}>
              <Key size={20} />
            </div>
            <div className={styles.keyInfo}>
              <div className={styles.keyName}>{k.name}</div>
              <span className={`${styles.typeBadge} ${k.type === "live" ? styles.typeLive : styles.typeSandbox}`}>
                {k.type === "live" ? <Shield size={10} /> : null}
                {k.type.toUpperCase()}
              </span>
            </div>
          </div>

          <div className={styles.keyValueRow}>
            <code className={styles.keyValue}>
              {revealed[k.id] ? k.key : maskKey(k.key)}
            </code>
            <div className={styles.keyActions}>
              <button
                className={styles.iconBtn}
                onClick={() => toggleReveal(k.id)}
                title={revealed[k.id] ? "Hide" : "Reveal"}
              >
                {revealed[k.id] ? <EyeOff size={14} /> : <Eye size={14} />}
              </button>
              <button
                className={styles.iconBtn}
                onClick={() => copyKey(k.id, k.key)}
                title="Copy"
              >
                {copied === k.id ? <CheckCircle size={14} className={styles.copiedIcon} /> : <Copy size={14} />}
              </button>
              <button className={`${styles.iconBtn} ${styles.dangerBtn}`} title="Revoke">
                <Trash2 size={14} />
              </button>
            </div>
          </div>

          <div className={styles.keyMeta}>
            <span><Clock size={12} /> Created: {k.createdAt}</span>
            <span>Last used: {k.lastUsed}</span>
            <span>Permissions: {k.permissions.join(", ")}</span>
          </div>
        </motion.div>
      ))}

      {/* Rate Limit Footer */}
      <motion.div className={styles.rateLimitPanel} variants={itemVariants}>
        <div className={styles.rateInfo}>
          <span className={styles.rateLabel}>Rate Limit</span>
          <span className={styles.rateValue}>100 req/min</span>
        </div>
        <div className={styles.rateDivider} />
        <div className={styles.rateInfo}>
          <span className={styles.rateLabel}>Usage Today</span>
          <div className={styles.usageBar}>
            <div className={styles.usageFill} style={{ width: "23%" }} />
          </div>
          <span className={styles.rateValue}>23 / 100</span>
        </div>
      </motion.div>
    </motion.div>
  );
}
