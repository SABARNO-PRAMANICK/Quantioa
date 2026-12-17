import "./globals.css";

export const metadata = {
  title: "Quantioa — AI-Powered Trading Platform",
  description:
    "Institutional-grade AI trading with real-time market analysis, autonomous strategy execution, and 6-layer risk management. Built for the Indian markets.",
  keywords: [
    "AI trading",
    "algorithmic trading",
    "quantitative finance",
    "Indian stock market",
    "automated trading",
  ],
  openGraph: {
    title: "Quantioa — AI-Powered Trading Platform",
    description:
      "Institutional-grade AI trading with real-time market analysis, autonomous strategy execution, and 6-layer risk management.",
    type: "website",
    locale: "en_IN",
    siteName: "Quantioa",
  },
};

import { AuthProvider } from "./context/AuthContext";
import SharedSplineProvider from "./components/SharedSplineProvider";

export default function RootLayout({ children }) {
  return (
    <html
      lang="en"
      style={{
        "--font-inter": "'Inter', system-ui, sans-serif",
        "--font-pixel": "'Silkscreen', monospace",
        "--font-mono": "'Space Mono', monospace",
      }}
    >
      <head>
        <link
          rel="stylesheet"
          href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&family=Silkscreen:wght@400;700&family=Space+Mono:wght@400;700&display=swap"
        />
      </head>
      <body>
        <AuthProvider>
          <SharedSplineProvider>
            {children}
          </SharedSplineProvider>
        </AuthProvider>
      </body>
    </html>
  );
}
