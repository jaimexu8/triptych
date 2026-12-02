import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, send } from "../api";

interface Props {
  onUnlocked: () => void;
}

export const MIN_AUTO_UNLOCK_LENGTH = 8;
export const AUTO_UNLOCK_DEBOUNCE_MS = 350;

export function shouldAutoUnlock(
  value: string,
  lastAttempted: string,
  busy: boolean,
  autoChecking: boolean,
  waitUntil: number,
): boolean {
  return (
    value.length >= MIN_AUTO_UNLOCK_LENGTH &&
    value !== lastAttempted &&
    !busy &&
    !autoChecking &&
    waitUntil === 0
  );
}

export function UnlockScreen({ onUnlocked }: Props) {
  const input = useRef<HTMLInputElement>(null);
  const mounted = useRef(true);
  const inFlight = useRef(false);
  const lastAttempted = useRef("");
  const [value, setValue] = useState("");
  const [shake, setShake] = useState(0);
  const [busy, setBusy] = useState(false);
  const [waitUntil, setWaitUntil] = useState(0);
  const [retryTick, setRetryTick] = useState(0);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  useEffect(() => {
    input.current?.focus();
  }, [busy, waitUntil]);

  useEffect(() => {
    if (waitUntil === 0) return;
    const timer = window.setTimeout(() => {
      setWaitUntil(0);
    }, Math.max(0, waitUntil - Date.now()));
    return () => {
      window.clearTimeout(timer);
    };
  }, [waitUntil]);

  const applyRetryHeader = useCallback((error: unknown) => {
    if (error instanceof ApiError) {
      const retry = Number(error.response.headers.get("Retry-After-Ms") ?? "0");
      if (retry > 0) setWaitUntil(Date.now() + retry);
    }
  }, []);

  async function submit() {
    if (!value || busy || waitUntil) return;
    setBusy(true);
    lastAttempted.current = value;
    try {
      await send("POST", "/api/unlock", { passphrase: value });
      if (!mounted.current) return;
      setValue("");
      onUnlocked();
    } catch (error) {
      if (!mounted.current) return;
      setValue("");
      lastAttempted.current = "";
      setShake((n) => n + 1);
      applyRetryHeader(error);
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  useEffect(() => {
    if (value.length < MIN_AUTO_UNLOCK_LENGTH || busy || waitUntil > 0) return;
    const candidate = value;
    const timer = window.setTimeout(() => {
      if (!shouldAutoUnlock(candidate, lastAttempted.current, busy, inFlight.current, waitUntil)) return;
      inFlight.current = true;
      lastAttempted.current = candidate;
      void send("POST", "/api/unlock", { passphrase: candidate })
        .then(() => {
          if (!mounted.current) return;
          setValue("");
          onUnlocked();
        })
        .catch((error: unknown) => {
          if (!mounted.current) return;
          applyRetryHeader(error);
        })
        .finally(() => {
          inFlight.current = false;
          if (mounted.current) setRetryTick((n) => n + 1);
        });
    }, AUTO_UNLOCK_DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [value, busy, waitUntil, retryTick, onUnlocked, applyRetryHeader]);

  return (
    <div
      className="unlock"
      onPointerDown={(e) => {
        e.preventDefault();
        input.current?.focus();
      }}
    >
      <label htmlFor="passphrase" className="sr-only">
        Passphrase
      </label>
      <input
        id="passphrase"
        ref={input}
        className="unlock-input"
        type="password"
        autoComplete="current-password"
        value={value}
        disabled={busy || waitUntil > 0}
        onChange={(e) => {
          setValue(e.target.value);
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") void submit();
        }}
      />
      <div key={shake} className={shake ? "unlock-line shake" : "unlock-line"} aria-hidden="true">
        <span className="unlock-stars">{"*".repeat(value.length)}</span>
        <span className={waitUntil ? "unlock-cursor waiting" : "unlock-cursor"} />
      </div>
    </div>
  );
}
