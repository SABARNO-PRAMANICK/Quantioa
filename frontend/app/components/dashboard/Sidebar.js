"use client";

import { Home, Layers, PieChart, Settings, LogOut, Code, Activity, ShieldAlert, MonitorPlay } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import styles from "../../dashboard/layout.module.css";
import { motion } from "framer-motion";

const navItems = [
  { icon: Home, label: "Dashboard", href: "/dashboard" },
  { icon: Activity, label: "Live Paper Trading", href: "/dashboard/paper-trading" },
  { icon: MonitorPlay, label: "Historical Scenario Demo", href: "/dashboard/demo" },
  { icon: PieChart, label: "Positions", href: "/dashboard/positions" },
  { icon: Layers, label: "Strategies", href: "/dashboard/strategies" },
  { icon: ShieldAlert, label: "Risk Limits", href: "/dashboard/risk" },
  { icon: Settings, label: "Broker Connections", href: "/dashboard/settings" },
];

import { useAuth } from "../../context/AuthContext";

export function Sidebar() {
  const pathname = usePathname();
  const { logout, user } = useAuth();

  return (
    <div className={styles.sidebar}>
      <div className={styles.logoContainer}>
        <Link href="/" className={styles.logo}>Quantioa</Link>
        <span className={styles.statusBadge}>
          <Activity size={12} className={styles.pulse} /> Live
        </span>
      </div>

      <nav className={styles.nav}>
        {navItems.map((item) => {
          const isActive = pathname === item.href;
          return (
            <Link key={item.href} href={item.href} className={`${styles.navItem} ${isActive ? styles.active : ""}`}>
              {isActive && (
                <motion.div
                  layoutId="active-nav"
                  className={styles.activeIndicator}
                  transition={{ type: "spring", stiffness: 300, damping: 30 }}
                />
              )}
              <item.icon size={18} className={styles.navIcon} />
              <span className={styles.navLabel}>{item.label}</span>
            </Link>
          );
        })}
      </nav>

      <div className={styles.sidebarFooter}>
        <div className={styles.brokerInfo}>
          <div className={styles.brokerLabel}>Trading Environment</div>
          <div className={styles.brokerName} style={{ color: '#34d399', fontWeight: 600 }}>🟢 Live Paper (L1 WS)</div>
        </div>
        <button className={styles.logoutBtn} onClick={() => logout()}>
          <LogOut size={16} />
          <span>Exit</span>
        </button>
      </div>
    </div>
  );
}
