import { X } from "lucide-react";

export interface ToastInfo {
  id: string;
  message: string;
  undoBatchId?: string | undefined;
  onUndo?: (() => void) | undefined;
}

export function ToastContainer({ toasts, onDismiss }: { toasts: ToastInfo[]; onDismiss: (id: string) => void }) {
  if (toasts.length === 0) return null;
  return (
    <div className="toast-container" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} className="toast">
          <span>{t.message}</span>
          {t.onUndo && (
            <button
              className="primary"
              onClick={() => {
                t.onUndo?.();
                onDismiss(t.id);
              }}
            >
              Undo
            </button>
          )}
          <button className="ghost icon-btn" onClick={() => { onDismiss(t.id); }} aria-label="Dismiss">
            <X size={14} strokeWidth={1.5} aria-hidden="true" />
          </button>
        </div>
      ))}
    </div>
  );
}
