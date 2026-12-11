import { useState } from "react";
import { ApiError, send } from "../api";

interface Props {
  needsCode: boolean;
  onDone: () => void;
}

export function strength(passphrase: string): number {
  if (!passphrase) return 0;
  const classes = [/[a-z]/, /[A-Z]/, /[0-9]/, /[^a-zA-Z0-9]/].filter((re) => re.test(passphrase)).length;
  const words = passphrase.trim().split(/\s+/).length;
  const bits = passphrase.length * Math.log2(Math.max(10, classes * 18)) + (words > 2 ? words * 4 : 0);
  return Math.min(4, Math.floor(bits / 25));
}

const LABELS = ["Too weak", "Weak", "Fair", "Good", "Strong"];

function setupError(error: unknown): string {
  if (error instanceof ApiError && error.status === 409) return "A vault already exists.";
  if (error instanceof ApiError && error.status === 403) return "The setup code is wrong.";
  return "Could not create the vault.";
}

export function SetupScreen({ needsCode, onDone }: Props) {
  const [code, setCode] = useState("");
  const [first, setFirst] = useState("");
  const [second, setSecond] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const score = strength(first);
  const mismatch = second.length > 0 && first !== second;
  const ready = first.length >= 8 && first === second && (!needsCode || code.trim().length > 0) && !busy;

  async function submit() {
    if (!ready) return;
    setBusy(true);
    setError(null);
    try {
      await send("POST", "/api/setup", { passphrase: first, setup_code: code });
      onDone();
    } catch (e) {
      setError(setupError(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="setup">
      <form
        className="setup-card"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <h1>Create a passphrase</h1>
        <p className="muted">
          Triptych encrypts everything it stores on {needsCode ? "the server" : "this computer"} with this passphrase.
          It cannot be recovered if you forget it; your media and Drive data stay safe, but the local catalog would have
          to be rebuilt.
        </p>
        {needsCode && (
          <label>
            Setup code
            <input
              type="text"
              autoComplete="off"
              spellCheck={false}
              value={code}
              autoFocus
              onChange={(e) => {
                setCode(e.target.value);
              }}
            />
            <span className="muted">Printed by ./triptych serve on the server.</span>
          </label>
        )}
        <label>
          Passphrase
          <input
            type="password"
            autoComplete="new-password"
            value={first}
            autoFocus={!needsCode}
            onChange={(e) => {
              setFirst(e.target.value);
            }}
          />
        </label>
        <div className="meter" aria-label={`Strength: ${LABELS[score] ?? ""}`}>
          {[0, 1, 2, 3].map((i) => (
            <span key={i} className={i < score ? "on" : ""} />
          ))}
          <em>{first ? LABELS[score] : ""}</em>
        </div>
        <label>
          Type it again
          <input
            type="password"
            autoComplete="new-password"
            value={second}
            onChange={(e) => {
              setSecond(e.target.value);
            }}
          />
        </label>
        {mismatch && <p className="danger">The passphrases don't match.</p>}
        {first.length > 0 && first.length < 8 && <p className="muted">Use at least 8 characters.</p>}
        {error && <p className="danger">{error}</p>}
        <button className="primary" type="submit" disabled={!ready}>
          Create passphrase
        </button>
      </form>
    </div>
  );
}
