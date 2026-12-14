import { type RefObject, useEffect, useRef, useState } from "react";
import { Search, Star, X } from "lucide-react";
import { send } from "../api";
import { appendClause, hasClause, toggleClause } from "./filterQuery";
import { tagClause, tagDisplayPath } from "./tagTree";
import { TagQueryInput } from "./TagQueryInput";
import type { Tag } from "./types";

interface Props {
  inputRef: RefObject<HTMLInputElement | null>;
  search: string;
  onSearch: (next: string) => void;
  tags: Tag[];
  onSavedViewCreated?: () => void;
}

const SEARCH_DEBOUNCE_MS = 180;

export function FilterPanel({ inputRef, search, onSearch, tags, onSavedViewCreated }: Props) {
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

  const [ruleKind, setRuleKind] = useState<"has_tag" | "exact_tag" | "not_tag">("has_tag");
  const [selectedTagId, setSelectedTagId] = useState<number | "">(tags[0]?.id ?? "");

  const panelRef = useRef<HTMLDivElement>(null);
  const debounceRef = useRef<number | null>(null);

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

  useEffect(() => {
    return () => {
      if (debounceRef.current !== null) window.clearTimeout(debounceRef.current);
    };
  }, []);

  const commitDraft = (val: string, immediate = true) => {
    setDraft(val);
    if (debounceRef.current !== null) {
      window.clearTimeout(debounceRef.current);
      debounceRef.current = null;
    }
    if (immediate) {
      onSearch(val.trim());
      return;
    }
    debounceRef.current = window.setTimeout(() => {
      debounceRef.current = null;
      onSearch(val.trim());
    }, SEARCH_DEBOUNCE_MS);
  };

  const addClause = (clause: string) => {
    commitDraft(appendClause(draft, clause));
  };

  const toggle = (clause: string) => {
    commitDraft(toggleClause(draft, clause));
  };

  const addTagRule = () => {
    if (selectedTagId === "") return;
    const t = tags.find((it) => it.id === selectedTagId);
    if (!t) return;
    if (ruleKind === "has_tag") addClause(tagClause(t.name));
    else if (ruleKind === "exact_tag") addClause(tagClause(t.name, { exact: true }));
    else addClause(tagClause(t.name, { negate: true }));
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
      <span className="search-icon" aria-hidden="true">
        <Search size={15} strokeWidth={1.5} />
      </span>
      <TagQueryInput
        inputRef={inputRef}
        type="text"
        className="search-input"
        placeholder="Search"
        aria-label="Search"
        value={draft}
        tags={tags}
        onChange={(val) => {
          commitDraft(val, false);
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
          aria-label="Clear search"
          title="Clear search"
        >
          <X size={14} strokeWidth={1.5} aria-hidden="true" />
        </button>
      )}
      <button
        type="button"
        className="filter-toggle"
        aria-pressed={open || Boolean(draft)}
        onClick={() => {
          setOpen((prev) => !prev);
        }}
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
                aria-pressed={hasClause(draft, "is:favorite")}
                onClick={() => {
                  toggle("is:favorite");
                }}
              >
                <Star size={12} strokeWidth={1.75} aria-hidden="true" />
                <span>Favorite</span>
              </button>
              <button
                type="button"
                className="tag-badge"
                aria-pressed={hasClause(draft, "is:untagged")}
                onClick={() => {
                  toggle("is:untagged");
                }}
              >
                Untagged
              </button>
              <button
                type="button"
                className="tag-badge"
                aria-pressed={hasClause(draft, "type:image")}
                onClick={() => {
                  toggle("type:image");
                }}
              >
                Images
              </button>
              <button
                type="button"
                className="tag-badge"
                aria-pressed={hasClause(draft, "type:video")}
                onClick={() => {
                  toggle("type:video");
                }}
              >
                Videos
              </button>
              <button
                type="button"
                className="tag-badge"
                aria-pressed={hasClause(draft, "is:portrait")}
                onClick={() => {
                  toggle("is:portrait");
                }}
              >
                Portrait
              </button>
              <button
                type="button"
                className="tag-badge"
                aria-pressed={hasClause(draft, "is:landscape")}
                onClick={() => {
                  toggle("is:landscape");
                }}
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
                onChange={(e) => {
                  setRuleKind(e.target.value as "has_tag" | "exact_tag" | "not_tag");
                }}
              >
                <option value="has_tag">Has tag (incl. children)</option>
                <option value="exact_tag">Exact tag only</option>
                <option value="not_tag">Does NOT have tag</option>
              </select>

              <select
                value={selectedTagId}
                onChange={(e) => {
                  setSelectedTagId(Number(e.target.value));
                }}
              >
                {tags.map((t) => (
                  <option key={t.id} value={t.id}>
                    {tagDisplayPath(t)}
                  </option>
                ))}
              </select>

              <button type="button" onClick={addTagRule}>
                + Add rule
              </button>
            </div>
          </div>

          <div className="filter-actions">
            <button
              type="button"
              className="ghost"
              onClick={() => {
                commitDraft("");
              }}
              disabled={!draft}
            >
              Reset all
            </button>

            <button
              type="button"
              onClick={() => {
                setShowSave((s) => !s);
              }}
              disabled={!draft.trim()}
            >
              Save as view
            </button>
          </div>

          {showSave && (
            <form
              className="filter-save-form"
              onSubmit={(e) => {
                void saveCurrentView(e);
              }}
            >
              <label>
                <span>Saved view name</span>
                <input
                  type="text"
                  placeholder="Vacation highlights"
                  value={viewName}
                  onChange={(e) => {
                    setViewName(e.target.value);
                  }}
                  autoFocus
                />
              </label>
              {saveError && (
                <p className="danger" style={{ margin: 0, fontSize: 12 }}>
                  {saveError}
                </p>
              )}
              <div className="filter-save-actions">
                <button
                  type="button"
                  className="ghost"
                  onClick={() => {
                    setShowSave(false);
                  }}
                >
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
