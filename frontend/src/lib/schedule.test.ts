import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { buildSchedule, type DayCount, type Direction, type Frequency } from "./schedule";

/** The backend's golden fixture, so this engine and backend/app/engines/schedule.py can't drift apart. */
interface GoldenCase {
  name: string;
  input: { direction: Direction; currency: string; principal: string; interest_rate: string; day_count: DayCount; value_date: string; maturity_date: string; interest_frequency: Frequency };
  expected: { flows: Record<string, unknown>[] } & Record<string, unknown>;
}

const golden = JSON.parse(readFileSync(new URL("../../../backend/tests/golden/schedules.json", import.meta.url), "utf-8")) as { cases: GoldenCase[] };

describe("deal schedules match the backend's golden fixture", () => {
  it.each(golden.cases.map((c) => [c.name, c] as const))("%s", (_name, c) => {
    const expected = { ...c.expected, flows: c.expected.flows.map(({ working: _working, ...flow }) => flow) };
    expect(buildSchedule({ ...c.input })).toEqual(expected);
  });
});
