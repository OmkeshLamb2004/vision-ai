import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  Activity, BarChart3, CircleAlert, LayoutDashboard, Library, Monitor,
  ScanLine, Scissors, Search, Settings, X,
} from "lucide-react";
import "@fontsource-variable/dm-sans";
import "./workspace.css";
import { message, request } from "./api";
import type { Recording } from "./api";
import {
  ContentStudioPage, DashboardPage, GlobalSearchPage, LibraryPage,
  ProcessingPage, ReportsPage, SettingsPage,
} from "./Pages";
import { WorkspacePage } from "./WorkspacePage";

type Route =
  | { page: "dashboard" }
  | { page: "library" }
  | { page: "search" }
  | { page: "studio" }
  | { page: "processing" }
  | { page: "reports" }
  | { page: "settings" }
  | { page: "video"; id: string; at: number | null };

function parseRoute(): Route {
  const hash = window.location.hash || "#/";
  const videoMatch = hash.match(/^#\/videos\/([a-f0-9-]+)(?:\?t=(\d+))?$/i);
  if (videoMatch) {
    return {
      page: "video",
      id: videoMatch[1],
      at: videoMatch[2] ? Number(videoMatch[2]) : null,
    };
  }
  if (hash.startsWith("#/library")) return { page: "library" };
  if (hash.startsWith("#/search")) return { page: "search" };
  if (hash.startsWith("#/studio")) return { page: "studio" };
  if (hash.startsWith("#/processing")) return { page: "processing" };
  if (hash.startsWith("#/reports")) return { page: "reports" };
  if (hash.startsWith("#/settings")) return { page: "settings" };
  return { page: "dashboard" };
}

const NAV_ITEMS = [
  { key: "dashboard", label: "Dashboard", href: "#/", icon: LayoutDashboard },
  { key: "library", label: "Library", href: "#/library", icon: Library },
  { key: "search", label: "Search", href: "#/search", icon: Search },
  { key: "studio", label: "Studio", href: "#/studio", icon: Scissors },
  { key: "processing", label: "Processing", href: "#/processing", icon: Activity },
  { key: "reports", label: "Reports", href: "#/reports", icon: BarChart3 },
  { key: "settings", label: "Settings", href: "#/settings", icon: Settings },
] as const;

function App() {
  const [route, setRoute] = useState<Route>(parseRoute);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const change = () => {
      setRoute(parseRoute());
      setError("");
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);

  async function open(file?: File) {
    if (busy) return;
    if (file && file.size > 1_000_000_000) {
      setError("Choose a recording up to 1 GB.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const video = await request<Recording>(
        file ? "/videos?name=" + encodeURIComponent(file.name) : "/example",
        { method: "POST", body: file }
      );
      window.location.hash = "/videos/" + video.id;
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  const choose = () => input.current?.click();

  return (
    <>
      <header className="topbar">
        <div className="top-inner">
          <a className="brand" href="#/" aria-label="Vision AI dashboard">
            <span className="brand-icon">
              <ScanLine size={25} />
            </span>
            VISION <b>AI</b>
          </a>
          <nav className="topnav" aria-label="Main modules">
            {NAV_ITEMS.map(({ key, label, href, icon: Icon }) => (
              <a
                key={key}
                href={href}
                className={
                  "nav-link" +
                  (route.page === key || (route.page === "video" && key === "library") ? " active" : "")
                }
              >
                <Icon size={15} />
                <span>{label}</span>
              </a>
            ))}
          </nav>
          <span className="local">
            <Monitor size={15} /> Local Studio
          </span>
        </div>
      </header>

      <input
        type="file"
        accept=".mp4,.webm,video/mp4,video/webm"
        ref={input}
        hidden
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = "";
          if (file) void open(file);
        }}
      />

      <main>
        {error && (
          <div className="notice" role="alert">
            <CircleAlert size={18} />
            <span>{error}</span>
            <button className="icon-button" aria-label="Dismiss error" onClick={() => setError("")}>
              <X size={16} />
            </button>
          </div>
        )}

        {route.page === "dashboard" && (
          <DashboardPage upload={open} choose={choose} example={() => open()} busy={busy} />
        )}
        {route.page === "library" && (
          <LibraryPage upload={open} choose={choose} busy={busy} />
        )}
        {route.page === "search" && <GlobalSearchPage />}
        {route.page === "studio" && <ContentStudioPage />}
        {route.page === "processing" && <ProcessingPage />}
        {route.page === "reports" && <ReportsPage />}
        {route.page === "settings" && <SettingsPage />}
        {route.page === "video" && (
          <WorkspacePage key={route.id + ":" + route.at} id={route.id} at={route.at} />
        )}
      </main>
    </>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
