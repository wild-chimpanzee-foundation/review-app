import type { Frame, Reference } from "./api";
import { field, showDialog, text } from "../../shared/dialog";
import { t } from "../../shared/i18n";
import { ReviewPlayer } from "../../shared/media/review-player";

type FrameEdit =
  | { kind: "move-reference"; frame_id: string; playback_ms: number }
  | { kind: "retire-reference"; frame_id: string };

export function openReferenceEditor(
  reference: Reference,
  source: string,
  fps: number | null,
  initialFrame: Frame | undefined,
  save: (edit: FrameEdit) => Promise<void>,
) {
  const panel = document.createElement("div");
  panel.className = "player reference-editor";
  const surface = document.createElement("div");
  surface.className = "video-surface";
  const video = document.createElement("video");
  video.preload = "auto";
  video.muted = true;
  video.playsInline = true;
  surface.append(video);
  panel.append(surface);
  const player = new ReviewPlayer(panel, { externalImageControls: true });
  player.fps = fps;
  player.setSource(source);

  const frames = document.createElement("select");
  frames.replaceChildren(...[...reference.frames]
    .sort((a, b) => a.distance_m - b.distance_m || a.offset_ms - b.offset_ms)
    .map(frame => new Option(
      `${frame.distance_m} m · ${((frame.playback_offset_ms ?? frame.offset_ms) / 1000).toFixed(3)} s`,
      frame.id,
    )));
  if (initialFrame) frames.value = initialFrame.id;
  const seekFrame = () => {
    const frame = reference.frames.find(item => item.id === frames.value);
    if (frame) player.seek((frame.playback_offset_ms ?? frame.offset_ms) / 1000);
  };
  frames.onchange = seekFrame;
  video.addEventListener("loadedmetadata", seekFrame, { once: true });

  const steps = document.createElement("div");
  steps.className = "frame-steps";
  steps.ariaLabel = t("Step frames");
  if (fps) {
    for (const delta of [-20, -5, -1, 1, 5, 20]) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = delta > 0 ? `+${delta}` : String(delta);
      button.onclick = () => player.step(delta);
      steps.append(button);
    }
  }

  const operation = document.createElement("select");
  operation.append(new Option(t("Update frame position"), "move"), new Option(t("Remove frame"), "retire"));
  const warning = text("The frame will be removed from calibration. Saved distances and completed reviews are kept.");
  warning.hidden = true;
  operation.onchange = () => { warning.hidden = operation.value !== "retire"; };
  showDialog("Manage reference frames", [
    field("Reference frame", frames),
    panel,
    steps,
    field("Action", operation),
    warning,
  ], "Save", async () => {
    if (operation.value === "retire") {
      if (!window.confirm(warning.textContent ?? "")) return false;
      await save({ kind: "retire-reference", frame_id: frames.value });
    } else {
      if (video.readyState < 2 || video.seeking || !video.paused) {
        throw new Error(t("Pause on the reference frame and wait for it to load."));
      }
      await save({ kind: "move-reference", frame_id: frames.value, playback_ms: video.currentTime * 1000 });
    }
    return true;
  });
  document.querySelector<HTMLDialogElement>("#dialog")!.addEventListener(
    "close", () => player.setSource(null), { once: true },
  );
}
