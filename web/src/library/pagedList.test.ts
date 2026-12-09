import { beforeEach, describe, expect, it, vi } from "vitest";
import type { BrowsePage, BrowseParams, FolderItem, MediaItem } from "./types";

vi.mock("../api", () => ({
  getJson: vi.fn(),
}));

import { getJson } from "../api";
import { PAGE, PagedList } from "./pagedList";

const mockedGetJson = vi.mocked(getJson);

const BASE_QUERY: BrowseParams = {
  view: "folder",
  folder_id: 10,
  flat: false,
  sort: "name",
  desc: false,
  seed: 1,
};

function makeFolder(id: number): FolderItem {
  return {
    kind: "folder",
    key: `f:${String(id)}`,
    id,
    name: `Folder ${String(id)}`,
    unavailable: false,
    important: false,
    tag_count: 0,
  };
}

function makeMedia(id: number): MediaItem {
  return {
    kind: "media",
    key: `m:${String(id)}`,
    id,
    name: `img_${String(id)}.jpg`,
    type: "image",
    ext: "jpg",
    width: 100,
    height: 100,
    duration_ms: null,
    size_bytes: 500,
    mtime: 1_700_000_000_000,
    taken_at: null,
    status: "ok",
    error: null,
    folder_id: 10,
    tag_count: 0,
    important: false,
    location: "local",
    has_thumb: true,
  };
}

function makePage(offset: number, total: number, items: (FolderItem | MediaItem)[]): BrowsePage {
  return {
    total,
    folders: items.filter((i) => i.kind === "folder").length,
    media: items.filter((i) => i.kind === "media").length,
    offset,
    items,
    breadcrumb: [{ id: 10, name: "Paris", source: "local" }],
  };
}

describe("PagedList", () => {
  beforeEach(() => {
    mockedGetJson.mockReset();
  });

  it("loads page 0, updates metadata, and notifies subscribers", async () => {
    const items = [makeFolder(1), makeMedia(2)];
    mockedGetJson.mockResolvedValueOnce(makePage(0, 2, items));

    const list = new PagedList({ ...BASE_QUERY, search: "is:portrait" });
    const listener = vi.fn();
    const unsubscribe = list.subscribe(listener);

    await list.load();

    expect(mockedGetJson).toHaveBeenCalledWith("/api/browse", {
      view: "folder",
      folder_id: 10,
      flat: false,
      sort: "name",
      desc: false,
      seed: 1,
      search: "is:portrait",
      offset: 0,
      limit: PAGE,
    });
    expect(list.loaded).toBe(true);
    expect(list.failed).toBe(false);
    expect(list.total).toBe(2);
    expect(list.folders).toBe(1);
    expect(list.breadcrumb).toEqual([{ id: 10, name: "Paris", source: "local" }]);
    expect(list.item(0)?.key).toBe("f:1");
    expect(list.item(1)?.key).toBe("m:2");
    expect(list.indexOfKey("m:2")).toBe(1);
    expect(list.indexOfKey("m:999")).toBeNull();
    expect(list.getVersion()).toBe(1);
    expect(listener).toHaveBeenCalledTimes(1);

    unsubscribe();
    mockedGetJson.mockResolvedValueOnce(makePage(0, 2, items));
    list.refresh();
    await vi.waitFor(() => {
      expect(list.getVersion()).toBe(2);
    });
    expect(listener).toHaveBeenCalledTimes(1);
  });

  it("fetches subsequent pages via ensure and itemAt without duplicate requests", async () => {
    const page0Items = Array.from({ length: PAGE }, (_, i) => makeMedia(i + 1));
    const page1Items = [makeMedia(PAGE + 1), makeMedia(PAGE + 2)];
    mockedGetJson
      .mockResolvedValueOnce(makePage(0, PAGE + 2, page0Items))
      .mockResolvedValueOnce(makePage(PAGE, PAGE + 2, page1Items));

    const list = new PagedList(BASE_QUERY);
    await list.load();

    list.ensure(PAGE, PAGE + 10);
    list.ensure(PAGE, PAGE + 1);
    await vi.waitFor(() => {
      expect(list.item(PAGE)?.key).toBe(`m:${String(PAGE + 1)}`);
    });

    expect(mockedGetJson).toHaveBeenCalledTimes(2);
    expect(list.indexOfKey(`m:${String(PAGE + 2)}`)).toBe(PAGE + 1);

    const cached = await list.itemAt(PAGE + 1);
    expect(cached?.key).toBe(`m:${String(PAGE + 2)}`);
    expect(mockedGetJson).toHaveBeenCalledTimes(2);
  });

  it("evicts stale pages when total shrinks on refresh", async () => {
    const page0Items = Array.from({ length: PAGE }, (_, i) => makeMedia(i + 1));
    const page1Items = [makeMedia(PAGE + 1)];
    mockedGetJson
      .mockResolvedValueOnce(makePage(0, PAGE + 1, page0Items))
      .mockResolvedValueOnce(makePage(PAGE, PAGE + 1, page1Items))
      .mockResolvedValueOnce(makePage(0, 1, [makeMedia(1)]))
      .mockResolvedValueOnce(makePage(PAGE, 1, []));

    const list = new PagedList(BASE_QUERY);
    await list.load();
    await list.itemAt(PAGE);
    expect(list.item(PAGE)?.key).toBe(`m:${String(PAGE + 1)}`);

    list.refresh();
    await vi.waitFor(() => {
      expect(list.total).toBe(1);
    });
    expect(list.item(0)?.key).toBe("m:1");
    expect(list.item(PAGE)).toBeUndefined();
  });

  it("refreshes only the pages last in view and refetches the others when they come back", async () => {
    const total = PAGE * 3;
    const pageOf = (n: number) =>
      makePage(n * PAGE, total, Array.from({ length: PAGE }, (_, i) => makeMedia(n * PAGE + i + 1)));
    mockedGetJson.mockImplementation((_url, query) =>
      Promise.resolve(pageOf((query as { offset: number }).offset / PAGE)),
    );

    const list = new PagedList(BASE_QUERY);
    await list.load();
    list.ensure(PAGE, PAGE * 3 - 1);
    await vi.waitFor(() => {
      expect(list.item(PAGE * 2)).toBeDefined();
    });
    list.ensure(PAGE * 2, PAGE * 2 + 10);
    mockedGetJson.mockClear();

    list.refresh();
    await vi.waitFor(() => {
      expect(mockedGetJson).toHaveBeenCalled();
    });
    const offsets = () => mockedGetJson.mock.calls.map(([, query]) => (query as { offset: number }).offset);
    expect(offsets().sort((a, b) => a - b)).toEqual([PAGE, PAGE * 2]);

    mockedGetJson.mockClear();
    list.ensure(0, 10);
    list.ensure(0, 10);
    await vi.waitFor(() => {
      expect(offsets()).toEqual([0]);
    });
    expect(list.item(0)?.key).toBe("m:1");
  });

  it("fetches range keys via /api/browse/keys", async () => {
    mockedGetJson.mockResolvedValueOnce({ keys: ["m:5", "m:6", "m:7"] });
    const list = new PagedList(BASE_QUERY);
    const keys = await list.keys(4, 6);
    expect(keys).toEqual(["m:5", "m:6", "m:7"]);
    expect(mockedGetJson).toHaveBeenCalledWith("/api/browse/keys", {
      view: "folder",
      folder_id: 10,
      flat: false,
      sort: "name",
      desc: false,
      seed: 1,
      search: null,
      offset: 4,
      limit: 3,
    });
  });

  it("marks failed on fetch error and recovers on next refresh", async () => {
    mockedGetJson.mockRejectedValueOnce(new Error("network"));
    const list = new PagedList(BASE_QUERY);
    const listener = vi.fn();
    list.subscribe(listener);

    await list.load();
    expect(list.failed).toBe(true);
    expect(list.loaded).toBe(false);
    expect(listener).toHaveBeenCalledTimes(1);

    mockedGetJson.mockResolvedValueOnce(makePage(0, 1, [makeMedia(1)]));
    list.refresh();
    await vi.waitFor(() => {
      expect(list.loaded).toBe(true);
    });
    expect(list.failed).toBe(false);
  });

  it("ignores responses resolving after dispose", async () => {
    let resolvePage!: (page: BrowsePage) => void;
    mockedGetJson.mockImplementationOnce(
      () =>
        new Promise<BrowsePage>((resolve) => {
          resolvePage = resolve;
        }),
    );

    const list = new PagedList(BASE_QUERY);
    const listener = vi.fn();
    list.subscribe(listener);

    const pending = list.load();
    list.dispose();
    resolvePage(makePage(0, 1, [makeMedia(1)]));
    await pending;

    expect(list.loaded).toBe(false);
    expect(list.total).toBe(0);
    expect(listener).not.toHaveBeenCalled();
  });
});
