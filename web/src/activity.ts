import { send } from "./api";

const REPORT_EVERY_MS = 30_000;
let active = false;
let timer: number | null = null;
let lastReport = 0;

export function markActive(): void {
  active = true;
  if (Date.now() - lastReport >= REPORT_EVERY_MS) flush();
}

function flush(): void {
  if (!active) return;
  active = false;
  lastReport = Date.now();
  void send("POST", "/api/activity").catch(() => undefined);
}

const EVENTS = ["keydown", "pointerdown", "pointermove", "wheel", "touchstart"] as const;

export function startActivityReporting(): () => void {
  for (const name of EVENTS) window.addEventListener(name, markActive, { passive: true, capture: true });
  active = true;
  flush();
  timer = window.setInterval(flush, REPORT_EVERY_MS);
  return () => {
    for (const name of EVENTS) window.removeEventListener(name, markActive, { capture: true });
    if (timer !== null) window.clearInterval(timer);
    timer = null;
  };
}
