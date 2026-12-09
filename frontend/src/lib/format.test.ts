import { describe, expect, it } from "vitest";
import {
  formatCores,
  formatMb,
  formatPct,
  formatScore,
  statusTone,
} from "./format";

describe("format helpers", () => {
  it("formats percentages, null as no data, and units explicitly", () => {
    expect(formatPct(42.34)).toBe("42.3%");
    expect(formatPct(null)).toBe("no data");
    expect(formatMb(2048.4)).toBe("2048 Mi");
    expect(formatCores(0.25)).toBe("250 m");
    expect(formatScore(88.456)).toBe("88.5");
  });

  it("maps status strings to semantic tones", () => {
    expect(statusTone("Running")).toBe("ok");
    expect(statusTone("ml")).toBe("ok");
    expect(statusTone("fallback")).toBe("warn");
    expect(statusTone("simulated")).toBe("warn");
    expect(statusTone("Rejected")).toBe("err");
    expect(statusTone("unknown-state")).toBe("unknown");
  });
});
