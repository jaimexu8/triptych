import { useEffect, useId, useRef, useState, type InputHTMLAttributes, type Ref } from "react";
import { getJson } from "../api";
import { activeTagToken, insertTagSuggestion, matchTagQuery, tagDisplayPath } from "./tagTree";
import type { Tag } from "./types";

type Props = Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange"> & {
  value: string;
  onChange: (value: string) => void;
  tags?: Tag[];
  inputRef?: Ref<HTMLInputElement | null>;
};

export function TagQueryInput({ value, onChange, tags: tagsProp, inputRef, ...rest }: Props) {
  const [fetched, setFetched] = useState<Tag[]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const wrapRef = useRef<HTMLDivElement>(null);
  const listId = useId();

  useEffect(() => {
    if (tagsProp) return;
    let cancelled = false;
    void getJson<{ tags: Tag[] }>("/api/tags").then((r) => {
      if (!cancelled) setFetched(r.tags);
    });
    return () => {
      cancelled = true;
    };
  }, [tagsProp]);

  const tags = tagsProp ?? fetched;
  const token = activeTagToken(value);
  const suggestions = token ? matchTagQuery(tags, token.needle).slice(0, 8) : [];
  const show = open && token !== null && suggestions.length > 0;
  const highlight = suggestions.length === 0 ? 0 : Math.min(active, suggestions.length - 1);

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", handler);
    return () => {
      document.removeEventListener("mousedown", handler);
    };
  }, []);

  const pick = (tag: Tag) => {
    if (!token) return;
    onChange(insertTagSuggestion(value, tag.name, token));
    setOpen(false);
    setActive(0);
  };

  return (
    <div className="tag-query-input" ref={wrapRef}>
      <input
        {...rest}
        ref={inputRef}
        value={value}
        aria-autocomplete="list"
        aria-controls={show ? listId : undefined}
        aria-expanded={show}
        onChange={(e) => {
          onChange(e.target.value);
          setOpen(true);
          setActive(0);
        }}
        onFocus={() => {
          setOpen(true);
        }}
        onKeyDown={(e) => {
          if (!show) {
            rest.onKeyDown?.(e);
            return;
          }
          if (e.key === "ArrowDown") {
            e.preventDefault();
            setActive((i) => Math.min(i + 1, suggestions.length - 1));
          } else if (e.key === "ArrowUp") {
            e.preventDefault();
            setActive((i) => Math.max(i - 1, 0));
          } else if (e.key === "Enter" || e.key === "Tab") {
            const choice = suggestions[highlight];
            if (choice) {
              e.preventDefault();
              pick(choice);
              return;
            }
            rest.onKeyDown?.(e);
          } else if (e.key === "Escape") {
            setOpen(false);
          } else {
            rest.onKeyDown?.(e);
          }
        }}
      />
      {show && (
        <ul id={listId} className="tag-query-suggestions" role="listbox">
          {suggestions.map((t, i) => (
            <li key={t.id} role="option" aria-selected={i === highlight}>
              <button
                type="button"
                className={i === highlight ? "active" : undefined}
                onMouseDown={(e) => {
                  e.preventDefault();
                  pick(t);
                }}
                onMouseEnter={() => {
                  setActive(i);
                }}
              >
                {t.color && <span className="dot" style={{ background: t.color }} />}
                <span>{t.name}</span>
                {t.path !== t.name && <span className="muted">{tagDisplayPath(t)}</span>}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
