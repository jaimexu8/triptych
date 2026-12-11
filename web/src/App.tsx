import { useCallback, useEffect, useState } from "react";
import { getJson, onLocked, send } from "./api";
import { startActivityReporting } from "./activity";
import { Home } from "./library/Home";
import { preloader } from "./library/preload";
import { SetupScreen } from "./session/SetupScreen";
import { UnlockScreen } from "./session/UnlockScreen";

export type SessionState = "loading" | "setup" | "locked" | "unlocked" | "unreachable" | "stopped";

interface SessionInfo {
  state: "setup" | "locked" | "unlocked";
  retry_after_ms: number;
  mode: "normal" | "dev";
  serve: boolean;
}

interface SessionEvent {
  state: SessionInfo["state"];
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
  const [serve, setServe] = useState(false);

  const refresh = useCallback(() => {
    getJson<SessionInfo>("/api/session")
      .then((info) => {
        setServe(info.serve);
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

  useEffect(() => {
    if (state !== "unlocked") return;
    const events = new EventSource("/api/events");
    events.onmessage = (message: MessageEvent<string>) => {
      const next = (JSON.parse(message.data) as SessionEvent).state;
      setState((current) => nextStateOnSession(current, next));
    };
    events.onerror = refresh;
    return () => {
      events.close();
    };
  }, [state, refresh]);

  useEffect(() => {
    if (state === "locked") preloader.clear();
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
  if (state === "setup") return <SetupScreen needsCode={serve} onDone={refresh} />;
  if (state === "locked") return <UnlockScreen onUnlocked={refresh} />;
  return (
    <Home
      onLock={() => {
        setState("locked");
      }}
      onQuit={serve ? null : handleQuit}
    />
  );
}
