import { useId, useState, type SyntheticEvent } from "react";
import { Modal } from "./Modal";
import { TagQueryInput } from "./TagQueryInput";
import type { ProjectPanel } from "./types";

type PickOrder = "random" | "name" | "date" | "duration";

interface Props {
  panel: ProjectPanel;
  onSave: (panelId: number, updates: { rule: string | null; pick_order: PickOrder; locked: boolean }) => Promise<boolean>;
  onClose: () => void;
}

export function PanelRuleModal({ panel, onSave, onClose }: Props) {
  const [rule, setRule] = useState(panel.rule ?? "");
  const [pickOrder, setPickOrder] = useState<PickOrder>(panel.pick_order);
  const [locked, setLocked] = useState(panel.locked);
  const [busy, setBusy] = useState(false);

  const ruleId = useId();
  const orderId = useId();
  const lockId = useId();

  const submit = async (e: SyntheticEvent<HTMLFormElement>) => {
    e.preventDefault();
    setBusy(true);
    try {
      const ok = await onSave(panel.id, {
        rule: rule.trim() || null,
        pick_order: pickOrder,
        locked,
      });
      if (ok) onClose();
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title={`Panel ${String(panel.panel_index + 1)} Rule`}
      onClose={onClose}
      onSubmit={(e) => {
        void submit(e);
      }}
      footer={
        <>
          <button type="button" disabled={busy} onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="primary" disabled={busy}>
            Save
          </button>
        </>
      }
    >
      <div className="field">
        <label htmlFor={ruleId}>Tag Rule</label>
        <TagQueryInput
          id={ruleId}
          placeholder="e.g. is:portrait tag:sunset or tag:Trips/sunset"
          value={rule}
          onChange={setRule}
          autoFocus
        />
      </div>

      <div className="field">
        <label htmlFor={orderId}>Pick Order</label>
        <select
          id={orderId}
          value={pickOrder}
          onChange={(e) => {
            setPickOrder(e.target.value as PickOrder);
          }}
        >
          <option value="random">Random (seeded)</option>
          <option value="name">By name</option>
          <option value="date">By date</option>
          <option value="duration">By duration</option>
        </select>
      </div>

      <label htmlFor={lockId} className="field-inline">
        <input
          id={lockId}
          type="checkbox"
          checked={locked}
          onChange={(e) => {
            setLocked(e.target.checked);
          }}
        />
        Lock panel (prevent replacement during auto-placement and reshuffle)
      </label>
    </Modal>
  );
}
