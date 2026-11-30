import { type RefObject, useEffect, useRef, useState } from "react";
import { send } from "../api";
import type { Tag, TagGroup } from "./types";

interface Props {
  inputRef: RefObject<HTMLInputElement | null>;
  search: string;
  onSearch: (next: string) => void;
  tags: Tag[];
  tagGroups: TagGroup[];
  onSavedViewCreated?: () => void;
}

export function FilterPanel({ inputRef, search, onSearch, tags, tagGroups, onSavedViewCreated }: Props) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(search);
  const [prevSearch, setPrevSearch] = useState(search);
  if (prevSearch !== search) {
    setPrevSearch(search);
    setDraft(search);
  }
  const [showSave, setShowSave] = useState(false);
  const [viewName, setViewName] = useState("");
  const [saveBusy, setSaveBusy] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  // Tag rule builder state
  const [ruleKind, setRuleKind] = useState<"has_tag" | "has_group" | "not_tag">("has_tag");
  const [selectedTagId, setSelectedTagId] = useState<number | "">(tags[0]?.id ?? "");
  const [selectedGroupId, setSelectedGroupId] = useState<number | "">(tagGroups[0]?.id ?? "");

  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (panelRef.current && !panelRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    if (open) {
      document.addEventListener("mousedown", handler);
    }
    return () => {
      document.removeEventListener("mousedown", handler);
    };
  }, [open]);

  const commitDraft = (val: string) => {
    setDraft(val);
    onSearch(val.trim());
  };

  const appendClause = (clause: string) => {
    const current = draft.trim();
    const next = current ? `${current} ${clause}` : clause;
    commitDraft(next);
  };

  const removeClause = (clause: string) => {
    const next = draft
      .replace(new RegExp(`\\b${clause}\\b`, "g"), "")
      .replace(/\s+/g, " ")
      .trim();
    commitDraft(next);
  };

  const toggleClause = (clause: string) => {
    if (draft.includes(clause)) {
      removeClause(clause);
    } else {
      appendClause(clause);
    }
  };

  const addTagRule = () => {
    if (ruleKind === "has_tag" && selectedTagId !== "") {
      const t = tags.find((it) => it.id === selectedTagId);
      if (t) appendClause(`tag:"${t.name}"`);
    } else if (ruleKind === "not_tag" && selectedTagId !== "") {
      const t = tags.find((it) => it.id === selectedTagId);
      if (t) appendClause(`-tag:"${t.name}"`);
    } else if (ruleKind === "has_group" && selectedGroupId !== "") {
      const g = tagGroups.find((it) => it.id === selectedGroupId);
      if (g) appendClause(`group:"${g.name}"`);
    }
  };

  const saveCurrentView = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (!viewName.trim() || !draft.trim()) return;
    setSaveBusy(true);
    setSaveError(null);
    try {
      await send("POST", "/api/saved-views", {
        name: viewName.trim(),
        query: draft.trim(),
      });
      setShowSave(false);
      setViewName("");
      onSavedViewCreated?.();
    } catch (err: unknown) {
      setSaveError(err instanceof Error ? err.message : "Failed to save view");
    } finally {
      setSaveBusy(false);
    }
  };

  return (
    <div className="search-container" ref={panelRef}>
      <span className="search-icon">🔍</span>
      <input
        ref={inputRef}
        type="text"
        className="search-input"
        placeholder="Search or filter (e.g. tag:portrait size:>10MB)…"
        value={draft}
        onChange={(e) => {
          setDraft(e.target.value);
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            commitDraft(draft);
          } else if (e.key === "Escape") {
            setOpen(false);
          }
        }}
        onBlur={() => {
          commitDraft(draft);
        }}
      />
      {draft && (
        <button
          type="button"
          className="search-clear"
          onClick={() => {
            commitDraft("");
          }}
          title="Clear search"
        >
          ✕
        </button>
      )}
      <button
        type="button"
        className="filter-toggle"
        aria-pressed={open || Boolean(draft)}
        onClick={() => { setOpen((prev) => !prev); }}
        title="Filter builder"
      >
        Filters
      </button>

      {open && (
        <div className="filter-panel" role="dialog" aria-label="Filters">
          <div>
            <h3>Quick filters</h3>
            <div className="filter-row">
              <button
                type="button"
                className="tag-badge"
                aria-pressed={draft.includes("is:important")}
                onClick={() => { toggleClause("is:important"); }}
              >
                ★ Important
              </button>
              <button
                type="button"
                className="tag-badge"
                aria-pressed={draft.includes("is:untagged")}
                onClick={() => { toggleClause("is:untagged"); }}
              >
                Untagged
              </button>
              <button
                type="button"
                className="tag-badge"
                aria-pressed={draft.includes("type:image")}
                onClick={() => { toggleClause("type:image"); }}
              >
                Images
              </button>
              <button
                type="button"
                className="tag-badge"
                aria-pressed={draft.includes("type:video")}
                onClick={() => { toggleClause("type:video"); }}
              >
                Videos
              </button>
              <button
                type="button"
                className="tag-badge"
                aria-pressed={draft.includes("aspect:portrait")}
                onClick={() => { toggleClause("aspect:portrait"); }}
              >
                Portrait
              </button>
              <button
                type="button"
                className="tag-badge"
                aria-pressed={draft.includes("aspect:landscape")}
                onClick={() => { toggleClause("aspect:landscape"); }}
              >
                Landscape
              </button>
            </div>
          </div>

          <div>
            <h3>Tag rule builder</h3>
            <div className="filter-row">
              <select
                value={ruleKind}
                onChange={(e) => { setRuleKind(e.target.value as "has_tag" | "has_group" | "not_tag"); }}
              >
                <option value="has_tag">Has tag</option>
                <option value="not_tag">Does NOT have tag</option>
                <option value="has_group">Has any in group</option>
              </select>

              {ruleKind === "has_group" ? (
                <select
                  value={selectedGroupId}
                  onChange={(e) => { setSelectedGroupId(Number(e.target.value)); }}
                >
                  {tagGroups.map((g) => (
                    <option key={g.id} value={g.id}>
                      {g.name}
                    </option>
                  ))}
                </select>
              ) : (
                <select
                  value={selectedTagId}
                  onChange={(e) => { setSelectedTagId(Number(e.target.value)); }}
                >
                  {tags.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name}
                    </option>
                  ))}
                </select>
              )}

              <button type="button" onClick={addTagRule}>
                + Add rule
              </button>
            </div>
          </div>

          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 4 }}>
            <button
              type="button"
              className="ghost"
              onClick={() => { commitDraft(""); }}
              disabled={!draft}
            >
              Reset all
            </button>

            <button
              type="button"
              onClick={() => { setShowSave((s) => !s); }}
              disabled={!draft.trim()}
            >
              Save as view…
            </button>
          </div>

          {showSave && (
            <form onSubmit={(e) => { void saveCurrentView(e); }} style={{ display: "grid", gap: 6, borderTop: "1px solid var(--border)", paddingTop: 8 }}>
              <label style={{ display: "grid", gap: 4, fontSize: 12 }}>
                <span>Saved view name</span>
                <input
                  type="text"
                  placeholder="e.g. Vacation Highlights"
                  value={viewName}
                  onChange={(e) => { setViewName(e.target.value); }}
                  autoFocus
                />
              </label>
              {saveError && <p className="danger" style={{ margin: 0, fontSize: 12 }}>{saveError}</p>}
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 6 }}>
                <button type="button" className="ghost" onClick={() => { setShowSave(false); }}>
                  Cancel
                </button>
                <button type="submit" className="primary" disabled={saveBusy || !viewName.trim()}>
                  Save
                </button>
              </div>
            </form>
          )}
        </div>
      )}
    </div>
  );
}
