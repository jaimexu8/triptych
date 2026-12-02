import { describe, expect, it } from "vitest";
import { Preloader, preloadOrder } from "./preload";
import type { MediaInfo } from "./types";

function info(id: number, view: MediaInfo["view"] = "image"): MediaInfo {
  return {
    id,
    name: `${String(id)}.jpg`,
    path: "",
    rel_path: "",
    type: view === "video" ? "video" : "image",
    ext: "jpg",
    width: 10,
    height: 10,
    duration_ms: null,
    size_bytes: 4,
    mtime: 0,
    taken_at: null,
    camera: null,
    status: "ok",
    error: null,
    folder_id: 1,
    breadcrumb: [],
    tags: [],
    important: false,
    importance_reason: null,
    view,
  };
}

function settle(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

function harness(views: Record<number, MediaInfo["view"]> = {}) {
  const fetched: string[] = [];
  const revoked: string[] = [];
  let urls = 0;
  const preloader = new Preloader({
    fetchInfo: (id) => Promise.resolve(info(id, views[id] ?? "image")),
    fetchBytes: (url, init) => {
      fetched.push(url);
      if (init.signal?.aborted) return Promise.reject(new Error("aborted"));
      return Promise.resolve(new Response(new Blob(["abcd"])));
    },
    createUrl: () => `blob:${String(++urls)}`,
    revokeUrl: (url) => revoked.push(url),
    maxConcurrent: 2,
  });
  return { preloader, fetched, revoked };
}

describe("preloadOrder", () => {
  it("looks further ahead in the direction of travel than behind", () => {
    expect(preloadOrder(5, 1, 100)).toEqual([6, 4, 7, 8]);
    expect(preloadOrder(5, -1, 100)).toEqual([4, 6, 3, 2]);
  });

  it("stays inside the list", () => {
    expect(preloadOrder(0, -1, 3)).toEqual([1]);
    expect(preloadOrder(2, 1, 3)).toEqual([1]);
  });
});

describe("Preloader", () => {
  it("loads the info and bytes of upcoming images but not the current one", async () => {
    const { preloader, fetched } = harness();
    preloader.want(1, [2, 3]);
    for (let i = 0; i < 5; i++) await settle();

    expect(fetched.sort()).toEqual(["/api/media/2/file", "/api/media/3/file"]);
    expect(preloader.info(2)?.id).toBe(2);
    expect(preloader.imageUrl(2)).toMatch(/^blob:/);
    expect(preloader.imageUrl(1)).toBeUndefined();
  });

  it("uses the display copy for images the browser can't show and only warms videos", async () => {
    const { preloader, fetched } = harness({ 2: "display", 3: "video" });
    preloader.want(1, [2, 3]);
    for (let i = 0; i < 5; i++) await settle();

    expect(fetched.sort()).toEqual(["/api/media/2/display", "/api/media/3/file"]);
    expect(preloader.imageUrl(3)).toBeUndefined();
  });

  it("frees memory for items that fall out of range", async () => {
    const { preloader, revoked } = harness();
    preloader.want(1, [2]);
    for (let i = 0; i < 5; i++) await settle();
    const first = preloader.imageUrl(2);

    for (let n = 10; n < 40; n++) {
      preloader.want(n, [n + 1]);
      for (let i = 0; i < 5; i++) await settle();
    }

    expect(preloader.imageUrl(2)).toBeUndefined();
    expect(revoked).toContain(first);
  });

  it("revokes everything on clear", async () => {
    const { preloader, revoked } = harness();
    preloader.want(1, [2, 3]);
    for (let i = 0; i < 5; i++) await settle();

    preloader.clear();

    expect(revoked).toHaveLength(2);
    expect(preloader.size).toBe(0);
  });
});
