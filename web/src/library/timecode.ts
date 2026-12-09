export function parseTimecode(raw: string): number | null {
  const text = raw.trim();
  if (!text) return null;
  const parts = text.split(":");
  if (parts.length > 3 || parts.some((p) => !/^\d*\.?\d*$/.test(p) || p === "" || p === ".")) return null;
  const nums = parts.map(Number);
  const seconds = nums[nums.length - 1] ?? 0;
  if (parts.length > 1 && seconds >= 60) return null;
  if (parts.length === 3 && (nums[1] ?? 0) >= 60) return null;
  const total = nums.reduce((acc, n) => acc * 60 + n, 0);
  return Number.isFinite(total) ? total : null;
}

export function formatTimecode(totalSeconds: number, decimals = 1): string {
  const safe = Math.max(0, totalSeconds);
  const scale = 10 ** decimals;
  const rounded = Math.round(safe * scale) / scale;
  const hours = Math.floor(rounded / 3600);
  const minutes = Math.floor((rounded % 3600) / 60);
  const secs = rounded - hours * 3600 - minutes * 60;
  let secText = secs.toFixed(decimals);
  if (decimals > 0) secText = secText.replace(/\.?0+$/, "");
  if (secs < 10) secText = `0${secText}`;
  return hours > 0 ? `${String(hours)}:${String(minutes).padStart(2, "0")}:${secText}` : `${String(minutes)}:${secText}`;
}
