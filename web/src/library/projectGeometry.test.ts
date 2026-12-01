import { describe, expect, it } from "vitest";
import rawFixture from "../../../tests/fixtures/panel_geometry.json";
import {
  computePanelCssRect,
  computePanelPixelRect,
  findLayoutDividers,
  moveLayoutDivider,
  PRESET_LAYOUTS,
  removePanelRect,
  splitPanelRect,
  type PixelRect,
} from "./projectGeometry";
import type { ProjectPanelGeometry } from "./types";

interface FixtureCase {
  name: string;
  preset: string;
  canvas: { width: number; height: number };
  margin: number;
  gap: number;
  panels: ProjectPanelGeometry[];
  expected: PixelRect[];
}

interface GeometryFixture {
  cases: FixtureCase[];
}

const fixture: GeometryFixture = rawFixture;

function parsePercent(expr: string): number {
  const m = /^([-\d.]+)%$/.exec(expr.trim());
  if (!m) throw new Error(`Unexpected CSS percentage: ${expr}`);
  return Number(m[1]) / 100;
}

describe("projectGeometry", () => {
  it("matches all shared fixture cases in tests/fixtures/panel_geometry.json", () => {
    expect(fixture.cases.length).toBeGreaterThanOrEqual(6);
    for (const tc of fixture.cases) {
      expect(tc.panels.length).toBe(tc.expected.length);

      tc.panels.forEach((panel, i) => {
        const expected = tc.expected[i];
        expect(expected).toBeDefined();
        if (!expected) return;

        const actual = computePanelPixelRect(panel, tc.canvas.width, tc.canvas.height, tc.margin, tc.gap);
        expect(actual.left, `${tc.name} panel ${String(i)} left`).toBeCloseTo(expected.left, 6);
        expect(actual.top, `${tc.name} panel ${String(i)} top`).toBeCloseTo(expected.top, 6);
        expect(actual.width, `${tc.name} panel ${String(i)} width`).toBeCloseTo(expected.width, 6);
        expect(actual.height, `${tc.name} panel ${String(i)} height`).toBeCloseTo(expected.height, 6);

        const css = computePanelCssRect(panel, tc.canvas.width, tc.canvas.height, tc.margin, tc.gap);
        expect(parsePercent(css.left), `${tc.name} css left fraction`).toBeCloseTo(expected.left / tc.canvas.width, 6);
        expect(parsePercent(css.top), `${tc.name} css top fraction`).toBeCloseTo(expected.top / tc.canvas.height, 6);
        expect(parsePercent(css.width), `${tc.name} css width fraction`).toBeCloseTo(expected.width / tc.canvas.width, 6);
        expect(parsePercent(css.height), `${tc.name} css height fraction`).toBeCloseTo(expected.height / tc.canvas.height, 6);
      });
    }
  });

  it("scales percent rects proportionally with fixture pixel rects at any canvas scale", () => {
    const scales = [0.25, 0.5, 0.75, 1, 1.5];
    for (const tc of fixture.cases) {
      const cssRects = tc.panels.map((panel) =>
        computePanelCssRect(panel, tc.canvas.width, tc.canvas.height, tc.margin, tc.gap),
      );
      for (const scale of scales) {
        const renderedW = tc.canvas.width * scale;
        const renderedH = tc.canvas.height * scale;
        cssRects.forEach((css, i) => {
          const expected = tc.expected[i];
          expect(expected).toBeDefined();
          if (!expected) return;
          expect(parsePercent(css.left) * renderedW, `${tc.name} @${String(scale)} left`).toBeCloseTo(
            expected.left * scale,
            6,
          );
          expect(parsePercent(css.top) * renderedH, `${tc.name} @${String(scale)} top`).toBeCloseTo(
            expected.top * scale,
            6,
          );
          expect(parsePercent(css.width) * renderedW, `${tc.name} @${String(scale)} width`).toBeCloseTo(
            expected.width * scale,
            6,
          );
          expect(parsePercent(css.height) * renderedH, `${tc.name} @${String(scale)} height`).toBeCloseTo(
            expected.height * scale,
            6,
          );
        });
      }
    }
  });

  it("maintains equal gaps and flush outer edges across all 6 presets", () => {
    const presetNames = ["row-2", "row-3", "row-4", "grid-2x2", "large-left-2-stacked", "col-3"];
    const canvasW = 1920;
    const canvasH = 1080;
    const margin = 16;
    const gap = 8;

    for (const preset of presetNames) {
      const panels = PRESET_LAYOUTS[preset];
      expect(panels, `preset ${preset}`).toBeDefined();
      if (!panels) continue;

      const rects = panels.map((p) => computePanelPixelRect(p, canvasW, canvasH, margin, gap));

      const minLeft = Math.min(...rects.map((r) => r.left));
      const minTop = Math.min(...rects.map((r) => r.top));
      const maxRight = Math.max(...rects.map((r) => r.left + r.width));
      const maxBottom = Math.max(...rects.map((r) => r.top + r.height));

      expect(minLeft, `${preset} flush left`).toBeCloseTo(margin, 6);
      expect(minTop, `${preset} flush top`).toBeCloseTo(margin, 6);
      expect(maxRight, `${preset} flush right`).toBeCloseTo(canvasW - margin, 6);
      expect(maxBottom, `${preset} flush bottom`).toBeCloseTo(canvasH - margin, 6);

      for (let i = 0; i < rects.length; i++) {
        for (let j = i + 1; j < rects.length; j++) {
          const a = rects[i];
          const b = rects[j];
          const pa = panels[i];
          const pb = panels[j];
          if (!a || !b || !pa || !pb) continue;

          if (Math.abs(pa.x + pa.w - pb.x) < 1e-4) {
            expect(b.left - (a.left + a.width), `${preset} horiz gap ${String(i)}-${String(j)}`).toBeCloseTo(gap, 6);
          }
          if (Math.abs(pa.y + pa.h - pb.y) < 1e-4) {
            expect(b.top - (a.top + a.height), `${preset} vert gap ${String(i)}-${String(j)}`).toBeCloseTo(gap, 6);
          }
        }
      }
    }
  });

  it("splits, removes, and drags dividers in custom layouts", () => {
    const start: ProjectPanelGeometry[] = [{ x: 0, y: 0, w: 1, h: 1 }];
    const splitH = splitPanelRect(start, 0, "horizontal");
    expect(splitH).toEqual([
      { x: 0, y: 0, w: 0.5, h: 1 },
      { x: 0.5, y: 0, w: 0.5, h: 1 },
    ]);

    const splitV = splitPanelRect(splitH, 1, "vertical");
    expect(splitV).toEqual([
      { x: 0, y: 0, w: 0.5, h: 1 },
      { x: 0.5, y: 0, w: 0.5, h: 0.5 },
      { x: 0.5, y: 0.5, w: 0.5, h: 0.5 },
    ]);

    const dividers = findLayoutDividers(splitV);
    const vDiv = dividers.find((d) => d.orientation === "vertical");
    expect(vDiv).toBeDefined();
    if (vDiv) {
      const moved = moveLayoutDivider(splitV, vDiv, 0.7);
      expect(moved[0]?.w).toBeCloseTo(0.7, 6);
      expect(moved[1]?.x).toBeCloseTo(0.7, 6);
      expect(moved[1]?.w).toBeCloseTo(0.3, 6);
      expect(moved[2]?.x).toBeCloseTo(0.7, 6);
      expect(moved[2]?.w).toBeCloseTo(0.3, 6);
    }

    const removed = removePanelRect(splitV, 2);
    expect(removed).toEqual([
      { x: 0, y: 0, w: 0.5, h: 1 },
      { x: 0.5, y: 0, w: 0.5, h: 1 },
    ]);
  });
});
