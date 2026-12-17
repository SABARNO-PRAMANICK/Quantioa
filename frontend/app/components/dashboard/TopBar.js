"use client";

import { Bell, Search, User, CheckCircle, PanelLeftClose, PanelLeftOpen, Sparkles } from "lucide-react";
import styles from "../../dashboard/layout.module.css";
import { useAuth } from "../../context/AuthContext";
import { useSpline } from "../SharedSplineProvider";
import { BrokerStatusBadge } from "./BrokerStatusBadge";
import { useRouter, useSearchParams, usePathname } from "next/navigation";
import { useEffect, useState } from "react";

/**
 * Role → Human-readable label mapping.
 * Extensible — add new roles here as tiers evolve.
 */
const ROLE_LABELS = {
  FREE_TRADER: "Free Tier",
  PRO: "Pro",
  PREMIUM: "Premium",
  ADMIN: "Admin",
};

/**
 * Extract initials from a full name string.
 * Falls back to "U" if name is empty/null.
 *
 * @param {string|null} fullName - e.g. "Sabarno Pramanick"
 * @returns {string} - e.g. "SP"
 */
function getInitials(fullName) {
  if (!fullName || typeof fullName !== "string") return "U";
  const parts = fullName.trim().split(/\s+/);
  if (parts.length === 1) return parts[0][0].toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

export function TopBar({ collapsed = false, onToggleSidebar }) {
  const { user } = useAuth();
  const { splineEnabled, toggleSpline } = useSpline();
  const router = useRouter();
  const searchParams = useSearchParams();
  const pathname = usePathname();
  const [successToast, setSuccessToast] = useState(null);

  useEffect(() => {
    if (searchParams.get("status") === "success") {
      const broker = searchParams.get("broker");
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setSuccessToast(`Successfully connected to ${broker}`);
      setTimeout(() => setSuccessToast(null), 3000);
      router.replace(pathname);
    }
  }, [searchParams, pathname, router]);

  const displayName = user?.full_name || user?.email?.split("@")[0] || "Trader";
  const roleLabel = ROLE_LABELS[user?.role] || user?.role || "Trader";
  const initials = getInitials(user?.full_name);

  return (
    <header className={styles.topbar}>
      <div className={styles.topbarLeft}>
        <button
          type="button"
          className={styles.sidebarToggle}
          onClick={onToggleSidebar}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
        >
          {collapsed ? <PanelLeftOpen size={18} /> : <PanelLeftClose size={18} />}
        </button>

        <div className={styles.searchContainer}>
          <Search size={16} className={styles.searchIcon} />
          <input
            type="text"
            placeholder="Search symbols, strategies, or docs..."
            className={styles.searchInput}
          />
        </div>
      </div>

      <div className={styles.actions}>
        {successToast && (
          <div style={{ color: '#10b981', display: 'flex', alignItems: 'center', gap: '4px', fontSize: '13px', marginRight: '10px' }}>
            <CheckCircle size={14} /> {successToast}
          </div>
        )}
        <BrokerStatusBadge />
        <div className={styles.marketStatus} title="Hyperliquid L1 24/7 Perpetual Market Stream">
          <span className={styles.statusDot} style={{ background: '#34d399', boxShadow: '0 0 8px #34d399' }}></span>
          <span className={styles.statusText} style={{ color: '#34d399', fontWeight: 600 }}>Hyperliquid L1 (24/7)</span>
        </div>

        <button
          type="button"
          onClick={toggleSpline}
          aria-pressed={splineEnabled}
          aria-label="Toggle 3D Spline background"
          title={
            splineEnabled
              ? "3D Spline Background ON — click to switch to Magenta Glass terminal mode"
              : "Magenta Glass Background ON — click to turn on 3D Spline render"
          }
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: "7px",
            padding: "5px 10px",
            borderRadius: "999px",
            border: splineEnabled
              ? "1px solid rgba(197, 19, 93, 0.55)"
              : "1px solid rgba(255, 255, 255, 0.14)",
            background: splineEnabled
              ? "rgba(197, 19, 93, 0.18)"
              : "rgba(255, 255, 255, 0.05)",
            color: "#f8fafc",
            fontSize: "11px",
            fontWeight: 600,
            letterSpacing: "0.04em",
            cursor: "pointer",
            transition: "all 0.2s ease",
          }}
        >
          <Sparkles size={13} style={{ color: splineEnabled ? "#f472b6" : "#94a3b8" }} />
          <span>{splineEnabled ? "3D ON" : "3D OFF"}</span>
          <span
            style={{
              width: "26px",
              height: "14px",
              borderRadius: "999px",
              background: splineEnabled ? "rgba(197, 19, 93, 0.85)" : "rgba(148, 163, 184, 0.35)",
              position: "relative",
              display: "inline-block",
              transition: "background 0.2s ease",
            }}
          >
            <span
              style={{
                position: "absolute",
                top: "2px",
                left: splineEnabled ? "14px" : "2px",
                width: "10px",
                height: "10px",
                borderRadius: "50%",
                background: "#ffffff",
                transition: "left 0.2s ease",
              }}
            />
          </span>
        </button>

        <button className={styles.iconBtn} aria-label="Notifications">
          <Bell size={18} />
          <span className={styles.badge}>3</span>
        </button>

        <div className={styles.userProfile}>
          <div className={styles.avatar} aria-label="User avatar">
            {user?.full_name ? (
              <span className={styles.avatarInitials}>{initials}</span>
            ) : (
              <User size={16} />
            )}
          </div>
          <div className={styles.userInfo}>
            <div className={styles.userName}>{displayName}</div>
            <div className={styles.userTier}>{roleLabel}</div>
          </div>
        </div>
      </div>
    </header>
  );
}
