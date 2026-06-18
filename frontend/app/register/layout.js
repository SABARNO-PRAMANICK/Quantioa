import styles from "../login/layout.module.css";

export const metadata = {
  title: "Quantioa - Apply for Access",
  description: "Secure registration to the Quantioa AI Trading Platform",
};

export default function RegisterLayout({ children }) {
  return (
    <div className={styles.authContainer}>
      <div className={styles.authBackground}>
        <div className={styles.bgOverlay} />
      </div>
      <div className={styles.authFormWrapper}>
        <div className={styles.authPanel}>
          {children}
        </div>
      </div>
    </div>
  );
}
