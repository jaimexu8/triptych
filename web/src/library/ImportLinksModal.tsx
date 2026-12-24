import { useState } from "react";
import { send } from "../api";
import { Modal } from "./Modal";
import type { BatchJob } from "./types";

export function ImportLinksModal({
  folder,
  onClose,
  onStarted,
}: {
  folder: string;
  onClose: () => void;
  onStarted: (job: BatchJob) => void;
}) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const links = text.split(/\s+/).filter(Boolean);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await send<{ job: BatchJob }>("POST", "/api/imports", { links });
      onStarted(res.job);
      onClose();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Import failed");
      setBusy(false);
    }
  };

  return (
    <Modal
      title="Import from link"
      onClose={onClose}
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
      footer={
        <>
          <button type="button" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="primary" disabled={busy || links.length === 0}>
            Import
          </button>
        </>
      }
    >
      <label className="import-links">
        <span>Post links, one per line</span>
        <textarea
          rows={4}
          autoFocus
          spellCheck={false}
          value={text}
          disabled={busy}
          onChange={(e) => {
            setText(e.target.value);
          }}
        />
      </label>
      <p className="muted" style={{ margin: 0 }}>
        Photos and videos are saved to {folder} in My Drive, in a folder for each post.
      </p>
      {error && (
        <p className="danger" role="alert" style={{ margin: 0 }}>
          {error}
        </p>
      )}
    </Modal>
  );
}
