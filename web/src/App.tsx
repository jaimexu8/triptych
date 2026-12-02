import { useCallback, useEffect, useState } from "react";
import { getJson, onLocked, send } from "./api";
import { startActivityReporting } from "./activity";
import { Home } from "./library/Home";
import { SetupScreen } from "./session/SetupScreen";
import { UnlockScreen } from "./session/UnlockScreen";

export type SessionState = "loading" | "setup" | "locked" | "unlocked" | "unreachable" | "stopped";

interface SessionInfo {
  state: "setup" | "locked" | "unlocked";
  retry_after_ms: number;
  mode: "normal" | "dev";
}

const POLL_MS = 5000;

export function nextStateOnLock(current: SessionState): SessionState {
  return current === "stopped" ? "stopped" : "locked";
}

export function nextStateOnSession(current: SessionState, server: SessionInfo["state"]): SessionState {
  return current === "stopped" ? "stopped" : server;
}

export function nextStateOnPollError(current: SessionState): SessionState {
  if (current === "stopped") return "stopped";
  return current === "unlocked" ? "locked" : "unreachable";
}

export function App() {
  const [state, setState] = useState<SessionState>("loading");

  const refresh = useCallback(() => {
    getJson<SessionInfo>("/api/session")
      .then((info) => {
        setState((current) => nextStateOnSession(current, info.state));
      })
      .catch(() => {
        setState((current) => nextStateOnPollError(current));
      });
  }, []);

  useEffect(() => {
    document.title = "";
    onLocked(() => {
      setState((current) => nextStateOnLock(current));
    });
  }, []);

  const stopped = state === "stopped";

  useEffect(() => {
    if (stopped) return;
    refresh();
    const timer = window.setInterval(refresh, POLL_MS);
    return () => {
      window.clearInterval(timer);
    };
  }, [stopped, refresh]);

  useEffect(() => {
    if (state !== "unlocked") return;
    return startActivityReporting();
  }, [state]);

  const handleQuit = useCallback((emptyTrash: boolean) => {
    setState("stopped");
    void send("POST", "/api/quit", { empty_trash: emptyTrash })
      .catch(() => undefined)
      .finally(() => {
        window.close();
      });
  }, []);

  if (state === "loading" || state === "unreachable" || state === "stopped") return <div className="blank" />;
  if (state === "setup") return <SetupScreen onDone={refresh} />;
  if (state === "locked") return <UnlockScreen onUnlocked={refresh} />;
  return (
    <Home
      onLock={() => {
        setState("locked");
      }}
      onQuit={handleQuit}
    />
  );
}
