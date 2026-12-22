import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, getJson, send } from "../api";

interface Props {
  onUnlocked: () => void;
}

export const MIN_AUTO_UNLOCK_LENGTH = 8;
const SLOW_UNLOCK_MS = 500;
const OPENING_POLL_MS = 400;

type Opening = "unlocking" | "updating";

export function openingMessage(opening: Opening): string {
  return opening === "updating" ? "Updating your library for this version. This can take a few seconds." : "Unlocking…";
}

function useSlowUnlockStatus(requesting: boolean): Opening | null {
  const [opening, setOpening] = useState<Opening | null>(null);
  useEffect(() => {
    if (!requesting) return;
    let cancelled = false;
    let timer = 0;
    const poll = async () => {
      try {
        const session = await getJson<{ opening: Opening | null }>("/api/session");
        if (!cancelled) setOpening(session.opening ?? "unlocking");
      } catch {
        if (!cancelled) setOpening("unlocking");
      }
      if (!cancelled) timer = window.setTimeout(() => void poll(), OPENING_POLL_MS);
    };
    timer = window.setTimeout(() => void poll(), SLOW_UNLOCK_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      setOpening(null);
    };
  }, [requesting]);
  return opening;
}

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
  const latestValue = useRef("");
  const lastAttempted = useRef("");
  const [value, setValue] = useState("");
  const [shake, setShake] = useState(0);
  const [busy, setBusy] = useState(false);
  const [waitUntil, setWaitUntil] = useState(0);
  const [requesting, setRequesting] = useState(false);
  const opening = useSlowUnlockStatus(requesting);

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

  async function drainAuto() {
    if (inFlight.current) return;
    inFlight.current = true;
    const isMounted = () => mounted.current;
    try {
      while (isMounted()) {
        const candidate = latestValue.current;
        if (!shouldAutoUnlock(candidate, lastAttempted.current, busy, false, waitUntil)) return;
        lastAttempted.current = candidate;
        setRequesting(true);
        try {
          await send("POST", "/api/unlock", { passphrase: candidate, auto: true });
          if (!isMounted()) return;
          latestValue.current = "";
          setValue("");
          onUnlocked();
          return;
        } catch (error) {
          if (!isMounted()) return;
          applyRetryHeader(error);
          if (error instanceof ApiError && error.status === 429) return;
        } finally {
          if (isMounted()) setRequesting(false);
        }
      }
    } finally {
      inFlight.current = false;
    }
  }

  async function submit() {
    if (!value || busy || waitUntil) return;
    setBusy(true);
    setRequesting(true);
    lastAttempted.current = value;
    try {
      await send("POST", "/api/unlock", { passphrase: value, auto: false });
      if (!mounted.current) return;
      latestValue.current = "";
      setValue("");
      onUnlocked();
    } catch (error) {
      if (!mounted.current) return;
      latestValue.current = "";
      setValue("");
      lastAttempted.current = "";
      setShake((n) => n + 1);
      applyRetryHeader(error);
    } finally {
      if (mounted.current) {
        setBusy(false);
        setRequesting(false);
      }
    }
  }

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
          const next = e.target.value;
          latestValue.current = next;
          setValue(next);
          void drainAuto();
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") void submit();
        }}
      />
      <div key={shake} className={shake ? "unlock-line shake" : "unlock-line"} aria-hidden="true">
        <span className="unlock-stars">{"*".repeat(value.length)}</span>
        <span className={waitUntil ? "unlock-cursor waiting" : "unlock-cursor"} />
      </div>
      <p className="unlock-status" role="status">
        {opening && (
          <>
            <span className="spinner" aria-hidden="true" />
            {openingMessage(opening)}
          </>
        )}
      </p>
    </div>
  );
}
