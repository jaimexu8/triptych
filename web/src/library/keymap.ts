export type ActionId =
  | "undo"
  | "redo"
  | "trash"
  | "archive"
  | "download"
  | "rename"
  | "move"
  | "tags"
  | "important"
  | "project"
  | "newFolder"
  | "cut"
  | "copy"
  | "paste"
  | "selectAll"
  | "search"
  | "cheatSheet"
  | "autoAdvance"
  | "extract"
  | "extractArchive"
  | "toggleSidebar"
  | "toggleHotbar"
  | "toggleFilmstrip"
  | "toggleNeighbors"
  | "zoomIn"
  | "zoomOut"
  | "zoomReset"
  | "lock"
  | "back"
  | "forward"
  | "tag1"
  | "tag2"
  | "tag3"
  | "tag4"
  | "tag5"
  | "tag6"
  | "tag7"
  | "tag8"
  | "tag9";

export interface ActionSpec {
  id: ActionId;
  label: string;
  defaults: readonly string[];
}

const TAG_SLOTS = [1, 2, 3, 4, 5, 6, 7, 8, 9] as const;

export const ACTIONS: readonly ActionSpec[] = [
  { id: "undo", label: "Undo", defaults: ["Mod+Z"] },
  { id: "redo", label: "Redo", defaults: ["Mod+Y", "Mod+Shift+Z"] },
  { id: "trash", label: "Trash", defaults: ["Delete", "Backspace", "Mod+Backspace"] },
  { id: "archive", label: "Archive", defaults: ["Shift+A"] },
  { id: "download", label: "Download", defaults: ["D"] },
  { id: "rename", label: "Rename", defaults: ["F2", "R"] },
  { id: "move", label: "Move to folder", defaults: ["M"] },
  { id: "tags", label: "All tags", defaults: ["T"] },
  { id: "important", label: "Toggle Favorite", defaults: ["F"] },
  { id: "project", label: "Add to project", defaults: ["P"] },
  { id: "newFolder", label: "New folder", defaults: ["Shift+N"] },
  { id: "extract", label: "Extract zip archive", defaults: ["E"] },
  { id: "extractArchive", label: "Extract zip and archive it", defaults: ["Shift+E"] },
  { id: "cut", label: "Cut", defaults: ["Mod+X"] },
  { id: "copy", label: "Copy", defaults: ["Mod+C"] },
  { id: "paste", label: "Paste", defaults: ["Mod+V"] },
  { id: "selectAll", label: "Select all", defaults: ["Mod+A"] },
  { id: "search", label: "Focus search", defaults: ["/", "Mod+F"] },
  { id: "cheatSheet", label: "Hotkey cheat sheet", defaults: ["?"] },
  { id: "autoAdvance", label: "Toggle auto-advance", defaults: ["A"] },
  { id: "toggleSidebar", label: "Toggle sidebar", defaults: ["\\"] },
  { id: "toggleHotbar", label: "Toggle hotbar", defaults: ["H"] },
  { id: "toggleFilmstrip", label: "Toggle thumbnail strip in viewer", defaults: ["S"] },
  { id: "toggleNeighbors", label: "Toggle previous and next in viewer", defaults: ["N"] },
  { id: "zoomIn", label: "Larger thumbnails", defaults: ["Mod+=", "Mod+Plus"] },
  { id: "zoomOut", label: "Smaller thumbnails", defaults: ["Mod+-"] },
  { id: "zoomReset", label: "Default thumbnail size", defaults: ["Mod+0"] },
  { id: "lock", label: "Lock", defaults: ["L"] },
  { id: "back", label: "Back", defaults: ["Alt+ArrowLeft", "Mod+["] },
  { id: "forward", label: "Forward", defaults: ["Alt+ArrowRight", "Mod+]"] },
  ...TAG_SLOTS.map((n) => ({ id: `tag${String(n)}` as ActionId, label: `Pinned tag ${String(n)}`, defaults: [String(n)] })),
];

export interface KeyLike {
  key: string;
  ctrlKey: boolean;
  metaKey: boolean;
  altKey: boolean;
  shiftKey: boolean;
}

const MODIFIER_KEYS = new Set(["Control", "Meta", "Alt", "Shift", "CapsLock"]);

export function bindingOf(e: KeyLike): string | null {
  if (MODIFIER_KEYS.has(e.key)) return null;
  const letter = /^[a-z]$/i.test(e.key);
  const symbol = e.key.length === 1 && !letter && e.key !== " ";
  const key = e.key === " " ? "Space" : e.key === "+" ? "Plus" : letter ? e.key.toUpperCase() : e.key;
  const parts: string[] = [];
  if (e.ctrlKey || e.metaKey) parts.push("Mod");
  if (e.altKey) parts.push("Alt");
  if (e.shiftKey && !symbol) parts.push("Shift");
  parts.push(key);
  return parts.join("+");
}

export function bindingsFor(id: ActionId, overrides: Readonly<Record<string, string>>): string[] {
  const override = overrides[id];
  if (override !== undefined) return override ? [override] : [];
  const spec = ACTIONS.find((a) => a.id === id);
  const claimed = new Set(Object.entries(overrides).filter(([other]) => other !== id).map(([, b]) => b));
  return (spec?.defaults ?? []).filter((b) => !claimed.has(b));
}

export function resolveKeymap(overrides: Readonly<Record<string, string>>): Map<string, ActionId> {
  const map = new Map<string, ActionId>();
  for (const action of ACTIONS) {
    for (const binding of bindingsFor(action.id, overrides)) map.set(binding, action.id);
  }
  return map;
}

export function displayBinding(binding: string, mac: boolean): string {
  return binding
    .split("+")
    .map((part) => {
      if (part === "Mod") return mac ? "⌘" : "Ctrl";
      if (part === "Alt") return mac ? "⌥" : "Alt";
      if (part === "Shift") return mac ? "⇧" : "Shift";
      if (part === "ArrowLeft") return "←";
      if (part === "ArrowRight") return "→";
      if (part === "Plus") return "+";
      return part;
    })
    .join(mac ? "" : "+");
}

export function isTyping(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName));
}
