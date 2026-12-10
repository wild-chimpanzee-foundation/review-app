import type { Sample, Visibility } from "./api";

export type SampleChoice =
  | { kind: "zero" }
  | { kind: "visibility"; reason: Visibility }
  | { kind: "reference"; frameId: string };

export const zero: SampleChoice = { kind: "zero" };
export const visibilityChoice = (reason: Visibility): SampleChoice => ({ kind: "visibility", reason });
export const referenceChoice = (frameId: string): SampleChoice => ({ kind: "reference", frameId });

export function referenceFrameId(selection: SampleChoice | null) {
  return selection?.kind === "reference" ? selection.frameId : null;
}

export function sameChoice(a: SampleChoice | null, b: SampleChoice | null) {
  if (a?.kind !== b?.kind) return false;
  if (a?.kind === "reference") return b?.kind === "reference" && a.frameId === b.frameId;
  if (a?.kind === "visibility") return b?.kind === "visibility" && a.reason === b.reason;
  return true;
}

export function sampleChoice(sample?: Sample): SampleChoice | null {
  if (!sample || sample.status === "pending") return null;
  if (sample.skip_reason) return visibilityChoice(sample.skip_reason);
  if (sample.distance_m === 0) return zero;
  const id = sample.display_reference_frame_id ?? sample.reference_frame_id;
  return id ? referenceChoice(id) : null;
}

export function suggestedChoice(sample?: Sample): SampleChoice | null {
  const suggestion = sample?.suggestion;
  if (suggestion?.reference_frame_id) return referenceChoice(suggestion.reference_frame_id);
  return suggestion?.skip_reason ? visibilityChoice(suggestion.skip_reason) : null;
}
