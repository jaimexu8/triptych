import { useEffect, useId, useState } from "react";
import { send } from "../api";
import { Modal } from "./Modal";
import { TagQueryInput } from "./TagQueryInput";
import type { AutoPlacePreview, Project, ProjectSlide } from "./types";

type PickOrder = "random" | "name" | "date" | "duration";
type PanelRuleDraft = Record<number, { rule: string; pick_order: PickOrder }>;

interface Props {
  projectId: number;
  slide: ProjectSlide;
  keepManualPicks: boolean;
  onKeepManualPicksChange: (keep: boolean) => void;
  onApplied: (project: Project, message: string) => void;
  onError: (message: string) => void;
  onClose: () => void;
}

function buildInitialDraft(slide: ProjectSlide): PanelRuleDraft {
  const draft: PanelRuleDraft = {};
  for (const pa of slide.panels) {
    draft[pa.panel_index] = {
      rule: pa.rule ?? "",
      pick_order: pa.pick_order,
    };
  }
  return draft;
}

function parseAppendCount(raw: string): number {
  const parsed = Number.parseInt(raw, 10);
  if (!Number.isFinite(parsed)) return 1;
  return Math.max(1, Math.min(20, parsed));
}

export function AutoPlaceModal({
  projectId,
  slide,
  keepManualPicks,
  onKeepManualPicksChange,
  onApplied,
  onError,
  onClose,
}: Props) {
  const [scope, setScope] = useState<"current" | "append_n" | "append_until_exhausted">("current");
  const [appendCountInput, setAppendCountInput] = useState("3");
  const [noRepeats, setNoRepeats] = useState(true);
  const [sharedPools, setSharedPools] = useState(true);
  const [inheritLibraryFilter, setInheritLibraryFilter] = useState(false);
  const [libraryFilter, setLibraryFilter] = useState("");
  const [panelRulesDraft, setPanelRulesDraft] = useState<PanelRuleDraft>(() => buildInitialDraft(slide));
  const [previewData, setPreviewData] = useState<AutoPlacePreview | null>(null);
  const [running, setRunning] = useState(false);

  const idPrefix = useId();

  useEffect(() => {
    let cancelled = false;
    const timer = window.setTimeout(() => {
      const activeFilter = inheritLibraryFilter && libraryFilter.trim() ? libraryFilter.trim() : undefined;
      void send<AutoPlacePreview>("POST", `/api/projects/${String(projectId)}/auto-place/preview`, {
        slide_id: slide.id,
        panel_rules: panelRulesDraft,
        shared_pools: sharedPools,
        no_repeats: noRepeats,
        library_filter: activeFilter,
      })
        .then((res) => {
          if (!cancelled) setPreviewData(res);
        })
        .catch(() => {
          if (!cancelled) setPreviewData(null);
        });
    }, 200);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [projectId, slide.id, panelRulesDraft, sharedPools, noRepeats, inheritLibraryFilter, libraryFilter]);

  const run = async () => {
    setRunning(true);
    try {
      const res = await send<{ project: Project; warnings: string[]; slides_added: number }>(
        "POST",
        `/api/projects/${String(projectId)}/auto-place`,
        {
          slide_id: slide.id,
          scope,
          count: parseAppendCount(appendCountInput),
          no_repeats: noRepeats,
          shared_pools: sharedPools,
          keep_manual_picks: keepManualPicks,
          library_filter: inheritLibraryFilter && libraryFilter.trim() ? libraryFilter.trim() : undefined,
          panel_rules: panelRulesDraft,
        },
      );
      const message =
        res.warnings.length > 0
          ? `Auto-placed with ${String(res.warnings.length)} warning(s)`
          : res.slides_added > 0
            ? `Auto-placed ${String(res.slides_added)} slides`
            : "Auto-placed slide";
      onApplied(res.project, message);
      onClose();
    } catch {
      onError("Failed to run auto-placement");
    } finally {
      setRunning(false);
    }
  };

  return (
    <Modal
      wide
      title="Auto-placement"
      onClose={onClose}
      footer={
        <>
          <button type="button" disabled={running} onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="primary btn-run-autoplace"
            disabled={running}
            onClick={() => {
              void run();
            }}
          >
            {running ? "Running…" : "Run Auto-Placement"}
          </button>
        </>
      }
    >
      <div className="field-group">
        <span className="field-group-title">Per-panel rules and pick order</span>
        {slide.panels.map((pa) => {
          const idx = pa.panel_index;
          const draft = panelRulesDraft[idx] ?? { rule: "", pick_order: "random" as PickOrder };
          const match = previewData?.panel_matches.find((m) => m.panel_index === idx);
          const ruleInputId = `${idPrefix}-rule-${String(idx)}`;
          const orderSelectId = `${idPrefix}-order-${String(idx)}`;

          return (
            <div key={pa.id} className="autoplace-row">
              <label htmlFor={ruleInputId} className="autoplace-panel-label">
                Panel {idx + 1}
              </label>
              <TagQueryInput
                id={ruleInputId}
                className="autoplace-rule-input"
                placeholder="e.g. is:portrait tag:sunset or tag:Trips/sunset"
                value={draft.rule}
                onChange={(rule) => {
                  setPanelRulesDraft((prev) => ({
                    ...prev,
                    [idx]: { ...draft, rule },
                  }));
                }}
              />
              <label htmlFor={orderSelectId} className="sr-only">
                Panel {idx + 1} pick order
              </label>
              <select
                id={orderSelectId}
                value={draft.pick_order}
                onChange={(e) => {
                  setPanelRulesDraft((prev) => ({
                    ...prev,
                    [idx]: { ...draft, pick_order: e.target.value as PickOrder },
                  }));
                }}
              >
                <option value="random">Random (seeded)</option>
                <option value="name">By name</option>
                <option value="date">By date</option>
                <option value="duration">By duration</option>
              </select>
              <span className={match?.match_count === 0 ? "autoplace-match zero" : "autoplace-match"}>
                {match !== undefined ? `${String(match.match_count)} match` : "…"}
              </span>
            </div>
          );
        })}
      </div>

      <div className="field-group">
        <span className="field-group-title">Scope</span>
        <label htmlFor={`${idPrefix}-scope-current`} className="field-inline">
          <input
            id={`${idPrefix}-scope-current`}
            type="radio"
            name={`${idPrefix}-scope`}
            checked={scope === "current"}
            onChange={() => {
              setScope("current");
            }}
          />
          Fill current slide
        </label>
        <div className="field-inline">
          <input
            id={`${idPrefix}-scope-append`}
            type="radio"
            name={`${idPrefix}-scope`}
            checked={scope === "append_n"}
            onChange={() => {
              setScope("append_n");
            }}
          />
          <label htmlFor={`${idPrefix}-scope-append`}>Append</label>
          <input
            id={`${idPrefix}-append-count`}
            className="autoplace-count-input"
            type="number"
            aria-label="Number of slides to append"
            min={1}
            max={20}
            value={appendCountInput}
            onChange={(e) => {
              setAppendCountInput(e.target.value);
            }}
            onBlur={() => {
              setAppendCountInput(String(parseAppendCount(appendCountInput)));
            }}
          />
          <span>slide(s)</span>
        </div>
        <label htmlFor={`${idPrefix}-scope-exhaust`} className="field-inline">
          <input
            id={`${idPrefix}-scope-exhaust`}
            type="radio"
            name={`${idPrefix}-scope`}
            checked={scope === "append_until_exhausted"}
            onChange={() => {
              setScope("append_until_exhausted");
            }}
          />
          Append slides until any panel rule has no matches left
        </label>
      </div>

      <div className="field-group">
        <span className="field-group-title">Options</span>
        <label htmlFor={`${idPrefix}-no-repeats`} className="field-inline">
          <input
            id={`${idPrefix}-no-repeats`}
            type="checkbox"
            checked={noRepeats}
            onChange={(e) => {
              setNoRepeats(e.target.checked);
            }}
          />
          No repeats (file appears at most once per project)
        </label>
        <label htmlFor={`${idPrefix}-shared-pools`} className="field-inline">
          <input
            id={`${idPrefix}-shared-pools`}
            type="checkbox"
            checked={sharedPools}
            onChange={(e) => {
              setSharedPools(e.target.checked);
            }}
          />
          Shared pools (panels with same rule draw from one pool)
        </label>
        <label htmlFor={`${idPrefix}-keep-manual`} className="field-inline">
          <input
            id={`${idPrefix}-keep-manual`}
            type="checkbox"
            checked={keepManualPicks}
            onChange={(e) => {
              onKeepManualPicksChange(e.target.checked);
            }}
          />
          Keep manual picks and locked panels
        </label>
        <label htmlFor={`${idPrefix}-inherit-filter`} className="field-inline">
          <input
            id={`${idPrefix}-inherit-filter`}
            type="checkbox"
            checked={inheritLibraryFilter}
            onChange={(e) => {
              setInheritLibraryFilter(e.target.checked);
            }}
          />
          Inherit library filter
        </label>
        {inheritLibraryFilter && (
          <div className="field">
            <label htmlFor={`${idPrefix}-lib-filter`}>Library filter</label>
            <input
              id={`${idPrefix}-lib-filter`}
              type="text"
              placeholder="e.g. type:image modified<30d"
              value={libraryFilter}
              onChange={(e) => {
                setLibraryFilter(e.target.value);
              }}
            />
          </div>
        )}
      </div>

      <div className="autoplace-preview">
        {previewData ? (
          <>
            <div>
              Maximum full slides possible: <strong>{previewData.max_full_slides}</strong>
            </div>
            {previewData.warnings.map((w) => (
              <div key={w} className="autoplace-warning">
                Warning: {w}
              </div>
            ))}
          </>
        ) : (
          <span className="muted">Calculating matches…</span>
        )}
      </div>
    </Modal>
  );
}
