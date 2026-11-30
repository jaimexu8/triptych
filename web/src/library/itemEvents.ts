import { useState } from "react";
import type { Item } from "./types";

export interface ItemHandlers {
  dragType: string;
  onItemClick: (index: number, item: Item, event: React.MouseEvent) => void;
  onItemMenu: (index: number, item: Item, event: React.MouseEvent) => void;
  onOpen: (index: number) => void;
  onDragItem: (index: number, item: Item, event: React.DragEvent) => void;
  onDropOnFolder: (folderId: number, copy: boolean) => void;
}

export function useItemEvents(index: number, item: Item | undefined, handlers: ItemHandlers) {
  const [over, setOver] = useState(false);
  if (!item) return { over: false, events: {} };
  const folder = item.kind === "folder" && !item.unavailable;
  return {
    over,
    events: {
      draggable: true,
      onClick: (e: React.MouseEvent) => {
        handlers.onItemClick(index, item, e);
      },
      onDoubleClick: () => {
        handlers.onOpen(index);
      },
      onContextMenu: (e: React.MouseEvent) => {
        handlers.onItemMenu(index, item, e);
      },
      onDragStart: (e: React.DragEvent) => {
        handlers.onDragItem(index, item, e);
      },
      ...(folder && {
        onDragOver: (e: React.DragEvent) => {
          if (!e.dataTransfer.types.includes(handlers.dragType)) return;
          e.preventDefault();
          e.dataTransfer.dropEffect = e.altKey ? "copy" : "move";
          setOver(true);
        },
        onDragLeave: () => {
          setOver(false);
        },
        onDrop: (e: React.DragEvent) => {
          e.preventDefault();
          setOver(false);
          handlers.onDropOnFolder(item.id, e.altKey);
        },
      }),
    },
  };
}
