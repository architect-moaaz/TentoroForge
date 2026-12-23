import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { EstimateLine, type BuildEstimate } from "../GateReview";

const base: BuildEstimate = { usd: 41.6, low: 30.2, high: 55, screens: 24, basis: "organisation", builds: 6,
  said: "About $42", left: null, enough: true };

describe("the cost said before a build", () => {
  it("says the estimate and its usual range", () => {
    render(<EstimateLine e={base} />);
    expect(screen.getByText(/Estimated cost \$42 \(usually \$30–\$55\)/)).toBeTruthy();
  });
  it("warns when what is left will not cover it", () => {
    render(<EstimateLine e={{ ...base, left: 12, enough: false }} />);
    expect(screen.getByText(/only \$12 left, so the build won't start/)).toBeTruthy();
  });
  it("calls a typical build that", () => {
    render(<EstimateLine e={{ ...base, basis: "typical", low: null, high: null, usd: 12 }} />);
    expect(screen.getByText(/Estimated cost \$12 · a typical build/)).toBeTruthy();
  });
});
