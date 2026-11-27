import { useEffect, useRef, useState } from "react";
import { ApiError, send } from "../api";

interface Props {
  onUnlocked: () => void;
}

export function UnlockScreen({ onUnlocked }: Props) {
  const input = useRef<HTMLInputElement>(null);
  const [value, setValue] = useState("");
  const [shake, setShake] = useState(0);
  const [busy, setBusy] = useState(false);
  const [waitUntil, setWaitUntil] = useState(0);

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

  async function submit() {
    if (!value || busy || waitUntil) return;
    setBusy(true);
    try {
      await send("POST", "/api/unlock", { passphrase: value });
      setValue("");
      onUnlocked();
    } catch (error) {
      setValue("");
      setShake((n) => n + 1);
      if (error instanceof ApiError) {
        const retry = Number(error.response.headers.get("Retry-After-Ms") ?? "0");
        if (retry > 0) setWaitUntil(Date.now() + retry);
      }
    } finally {
      setBusy(false);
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
