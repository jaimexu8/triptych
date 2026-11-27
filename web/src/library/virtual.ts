import {
  elementScroll,
  observeElementOffset,
  observeElementRect,
  type VirtualItem,
  Virtualizer,
} from "@tanstack/react-virtual";
import { type RefObject, useLayoutEffect, useMemo, useSyncExternalStore } from "react";

interface Snapshot {
  items: readonly VirtualItem[];
  totalSize: number;
}

class VirtualRows {
  private readonly virtualizer: Virtualizer<HTMLElement, Element>;
  private element: HTMLElement | null = null;
  private snapshot: Snapshot = { items: [], totalSize: 0 };
  private readonly listeners = new Set<() => void>();

  constructor() {
    this.virtualizer = new Virtualizer<HTMLElement, Element>(this.options(0, 1, 0));
  }

  private options(count: number, size: number, overscan: number) {
    return {
      count,
      overscan,
      getScrollElement: () => this.element,
      estimateSize: () => size,
      scrollToFn: elementScroll,
      observeElementRect,
      observeElementOffset,
      onChange: () => {
        this.publish();
      },
    };
  }

  configure(element: HTMLElement | null, count: number, size: number, overscan: number): void {
    this.element = element;
    this.virtualizer.setOptions(this.options(count, size, overscan));
    this.virtualizer.measure();
    this.virtualizer._willUpdate();
    this.publish();
  }

  mount = (): (() => void) => {
    const cleanup = this.virtualizer._didMount();
    this.virtualizer._willUpdate();
    this.publish();
    return cleanup;
  };

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getSnapshot = (): Snapshot => this.snapshot;

  scrollToIndex = (index: number): void => {
    this.virtualizer.scrollToIndex(index, { align: "auto" });
  };

  private publish(): void {
    const items = this.virtualizer.getVirtualItems();
    const totalSize = this.virtualizer.getTotalSize();
    const prev = this.snapshot;
    const same =
      prev.totalSize === totalSize &&
      prev.items.length === items.length &&
      prev.items[0]?.index === items[0]?.index &&
      prev.items[0]?.start === items[0]?.start &&
      prev.items[prev.items.length - 1]?.index === items[items.length - 1]?.index;
    if (same) return;
    this.snapshot = { items: [...items], totalSize };
    for (const listener of this.listeners) listener();
  }
}

export interface VirtualRowsView extends Snapshot {
  scrollToIndex: (index: number) => void;
}

export function useVirtualRows(
  scrollRef: RefObject<HTMLElement | null>,
  count: number,
  rowSize: number,
  overscan: number,
): VirtualRowsView {
  const rows = useMemo(() => new VirtualRows(), []);
  useLayoutEffect(() => rows.mount(), [rows]);
  useLayoutEffect(() => {
    rows.configure(scrollRef.current, count, rowSize, overscan);
  }, [rows, scrollRef, count, rowSize, overscan]);
  const snapshot = useSyncExternalStore(rows.subscribe, rows.getSnapshot);
  return { ...snapshot, scrollToIndex: rows.scrollToIndex };
}
