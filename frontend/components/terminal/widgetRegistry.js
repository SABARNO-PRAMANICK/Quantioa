import {
  CandlestickChart,
  Quote,
  Newspaper,
  Coins,
  Grid2X2,
  Star,
  ListFilter,
  BarChart3,
  Wallet,
  Brain,
  Globe2,
  PlayCircle,
  Layers,
  Activity,
} from "lucide-react";

import ChartWidget from "./widgets/ChartWidget";
import QuoteWidget from "./widgets/QuoteWidget";
import PositionsWidget from "./widgets/PositionsWidget";
import NewsSentimentWidget from "./widgets/NewsSentimentWidget";
import CryptoTableWidget from "./widgets/CryptoTableWidget";
import HeatmapWidget from "./widgets/HeatmapWidget";
import WatchlistWidget from "./widgets/WatchlistWidget";
import ScreenerWidget from "./widgets/ScreenerWidget";
import ExecutionBookWidget from "./widgets/ExecutionBookWidget";
import PortfolioWidget from "./widgets/PortfolioWidget";
import AIReasoningWidget from "./widgets/AIReasoningWidget";
import MacroWidget from "./widgets/MacroWidget";
import SessionControlWidget from "./widgets/SessionControlWidget";
import OrderFlowWidget from "./widgets/OrderFlowWidget";

/**
 * Terminal widget registry. The order here is the function-key rail order,
 * and each entry carries its default grid footprint (12-column layout).
 *
 * The chart is the only tall panel; every other widget is kept compact with
 * internally scrollable content.
 */
export const WIDGETS = [
  {
    id: "chart",
    label: "CHART",
    title: "Chart",
    icon: CandlestickChart,
    component: ChartWidget,
    layout: { x: 0, y: 0, w: 8, h: 10, minW: 4, minH: 6 },
  },
  {
    id: "quote",
    label: "QUOTE",
    title: "Quote",
    icon: Quote,
    component: QuoteWidget,
    layout: { x: 8, y: 0, w: 4, h: 3, minW: 3, minH: 2 },
  },
  {
    id: "positions",
    label: "POSITIONS",
    title: "Open Positions",
    icon: Layers,
    component: PositionsWidget,
    layout: { x: 8, y: 3, w: 4, h: 3, minW: 3, minH: 2 },
  },
  {
    id: "session",
    label: "SESSION",
    title: "Session Telemetry",
    icon: PlayCircle,
    component: SessionControlWidget,
    layout: { x: 8, y: 6, w: 4, h: 4, minW: 3, minH: 3 },
  },
  {
    id: "book",
    label: "BOOK",
    title: "Book",
    icon: BarChart3,
    component: ExecutionBookWidget,
    layout: { x: 0, y: 10, w: 3, h: 4, minW: 3, minH: 3 },
  },
  {
    id: "orderflow",
    label: "ORDER FLOW",
    title: "Order Flow",
    icon: Activity,
    component: OrderFlowWidget,
    layout: { x: 3, y: 10, w: 3, h: 4, minW: 3, minH: 3 },
  },
  {
    id: "ai",
    label: "AI ASSIST",
    title: "AI Reasoning",
    icon: Brain,
    component: AIReasoningWidget,
    layout: { x: 6, y: 10, w: 3, h: 4, minW: 3, minH: 3 },
  },
  {
    id: "portfolio",
    label: "PORTFOLIO",
    title: "Portfolio",
    icon: Wallet,
    component: PortfolioWidget,
    layout: { x: 9, y: 10, w: 3, h: 3, minW: 3, minH: 2 },
  },
  {
    id: "crypto",
    label: "CRYPTO",
    title: "Crypto",
    icon: Coins,
    component: CryptoTableWidget,
    layout: { x: 0, y: 14, w: 4, h: 3, minW: 3, minH: 2 },
  },
  {
    id: "heatmap",
    label: "HEATMAP",
    title: "Heatmap",
    icon: Grid2X2,
    component: HeatmapWidget,
    layout: { x: 4, y: 14, w: 3, h: 3, minW: 2, minH: 2 },
  },
  {
    id: "watchlist",
    label: "WATCHLIST",
    title: "Watchlist",
    icon: Star,
    component: WatchlistWidget,
    layout: { x: 7, y: 14, w: 2, h: 3, minW: 2, minH: 2 },
  },
  {
    id: "screener",
    label: "SCREENER",
    title: "Screener",
    icon: ListFilter,
    component: ScreenerWidget,
    layout: { x: 9, y: 14, w: 3, h: 3, minW: 3, minH: 2 },
  },
  {
    id: "news",
    label: "NEWS",
    title: "News & Sentiment",
    icon: Newspaper,
    component: NewsSentimentWidget,
    layout: { x: 0, y: 17, w: 6, h: 3, minW: 4, minH: 3 },
  },
  {
    id: "macro",
    label: "MACRO",
    title: "Macro",
    icon: Globe2,
    component: MacroWidget,
    layout: { x: 6, y: 17, w: 6, h: 3, minW: 4, minH: 3 },
  },
];

export const DEFAULT_LAYOUT = WIDGETS.map((w) => ({ i: w.id, ...w.layout }));
export const DEFAULT_ENABLED = WIDGETS.map((w) => w.id);

export const widgetById = (id) => WIDGETS.find((w) => w.id === id);
