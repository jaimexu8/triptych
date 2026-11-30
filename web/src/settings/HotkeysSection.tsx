import { useEffect, useMemo, useState } from "react";
import { MAC } from "../library/FileModals";
import { ACTIONS, type ActionId, bindingOf, bindingsFor, displayBinding, resolveKeymap } from "../library/keymap";
import type { Settings } from "../library/types";

export function HotkeysSection({
  settings,
  onChange,
}: {
  settings: Settings;
  onChange: (changes: Partial<Settings>) => void;
}) {
  const [recording, setRecording] = useState<ActionId | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const overrides = settings.hotkeys;
  const keymap = useMemo(() => resolveKeymap(overrides), [overrides]);

  useEffect(() => {
    if (recording === null) return;
    const onKey = (e: KeyboardEvent) => {
      e.preventDefault();
      e.stopPropagation();
      if (e.key === "Escape") {
        setRecording(null);
        return;
      }
      const binding = bindingOf(e);
      if (binding === null) return;
      const previous = keymap.get(binding);
      const label = (id: ActionId) => ACTIONS.find((a) => a.id === id)?.label ?? id;
      setNotice(
        previous && previous !== recording
          ? `${displayBinding(binding, MAC)} was ${label(previous)}. It now does ${label(recording)}.`
          : null,
      );
      onChange({ hotkeys: { ...overrides, [recording]: binding } });
      setRecording(null);
    };
    window.addEventListener("keydown", onKey, { capture: true });
    return () => {
      window.removeEventListener("keydown", onKey, { capture: true });
    };
  }, [recording, overrides, keymap, onChange]);

  const reset = (id: ActionId) => {
    onChange({ hotkeys: Object.fromEntries(Object.entries(overrides).filter(([key]) => key !== id)) });
  };

  return (
    <section aria-labelledby="hotkeys">
      <h2 id="hotkeys">Hotkeys</h2>
      <p className="muted">
        Click Change, then press the new key. Esc cancels. A key you take from another action is removed from it. Press ? anywhere
        to see the current keys.
      </p>
      {notice && (
        <p role="status" style={{ color: "var(--warning)" }}>
          {notice}
        </p>
      )}
      <table className="hotkeys">
        <tbody>
          {ACTIONS.map((a) => {
            const bindings = bindingsFor(a.id, overrides);
            return (
              <tr key={a.id}>
                <td>{a.label}</td>
                <td>
                  {recording === a.id ? (
                    <span className="muted">Press a key…</span>
                  ) : bindings.length > 0 ? (
                    bindings.map((b) => (
                      <kbd key={b} style={{ marginRight: 4 }}>
                        {displayBinding(b, MAC)}
                      </kbd>
                    ))
                  ) : (
                    <span className="muted">None</span>
                  )}
                </td>
                <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                  <button
                    type="button"
                    onClick={() => {
                      setRecording(a.id);
                    }}
                  >
                    Change
                  </button>{" "}
                  {a.id in overrides && (
                    <button
                      type="button"
                      onClick={() => {
                        reset(a.id);
                      }}
                    >
                      Reset
                    </button>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {Object.keys(overrides).length > 0 && (
        <button
          type="button"
          onClick={() => {
            onChange({ hotkeys: {} });
          }}
        >
          Reset all hotkeys
        </button>
      )}
    </section>
  );
}
