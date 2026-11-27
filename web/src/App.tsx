import { useCallback, useEffect, useState } from "react";
import { getJson, onLocked } from "./api";
import { startActivityReporting } from "./activity";
import { Home } from "./library/Home";
import { SetupScreen } from "./session/SetupScreen";
import { UnlockScreen } from "./session/UnlockScreen";

type SessionState = "loading" | "setup" | "locked" | "unlocked" | "unreachable";

interface SessionInfo {
  state: "setup" | "locked" | "unlocked";
  retry_after_ms: number;
  mode: "normal" | "dev";
}

const POLL_MS = 5000;

export function App() {
  const [state, setState] = useState<SessionState>("loading");

  const refresh = useCallback(() => {
    getJson<SessionInfo>("/api/session")
      .then((info) => {
        setState(info.state);
      })
      .catch(() => {
        setState((current) => (current === "unlocked" ? "locked" : "unreachable"));
      });
  }, []);

  useEffect(() => {
    document.title = "";
    onLocked(() => {
      setState("locked");
    });
    refresh();
    const timer = window.setInterval(refresh, POLL_MS);
    return () => {
      window.clearInterval(timer);
    };
  }, [refresh]);

  useEffect(() => {
    if (state !== "unlocked") return;
    return startActivityReporting();
  }, [state]);

  if (state === "loading") return <div className="blank" />;
  if (state === "unreachable") return <div className="blank" />;
  if (state === "setup") return <SetupScreen onDone={refresh} />;
  if (state === "locked") return <UnlockScreen onUnlocked={refresh} />;
  return (
    <Home
      onLock={() => {
        setState("locked");
      }}
    />
  );
}
