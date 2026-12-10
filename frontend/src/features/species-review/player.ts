import { ReviewPlayer } from "../../shared/media/review-player";
import { createImageControls } from "../../shared/media/image-controls";

export function setupSpeciesPlayer(root: HTMLElement) {
  const player = new ReviewPlayer(root, { externalImageControls: true });
  const { video } = player;
  const surface = video.closest<HTMLElement>(".video-surface")!;
  const zoomLabel = root.querySelector<HTMLOutputElement>("#species-zoom")!;
  const speed = root.querySelector<HTMLSelectElement>('[data-action="speed"]')!;
  const imageControls = createImageControls(video, resetZoom);
  imageControls.element.classList.add("species-image-controls");
  root.querySelector(".player-controls")!.after(imageControls.element);
  let zoom = 1;
  let x = 0;
  let y = 0;
  let drag: { id: number; x: number; y: number } | undefined;

  function applyZoom() {
    const limitX = (zoom - 1) * surface.clientWidth / 2;
    const limitY = (zoom - 1) * surface.clientHeight / 2;
    x = Math.max(-limitX, Math.min(limitX, x));
    y = Math.max(-limitY, Math.min(limitY, y));
    video.style.transform = `translate(${x}px, ${y}px) scale(${zoom})`;
    video.toggleAttribute("data-zoomed", zoom > 1);
    zoomLabel.value = zoom.toFixed(2);
  }

  function resetZoom() {
    zoom = 1;
    applyZoom();
  }

  function play(allowMutedFallback = false) {
    if (!video.hasAttribute("src")) return;
    void video.play().catch(async error => {
      if (allowMutedFallback && error.name === "NotAllowedError" && !video.muted) {
        video.muted = true;
        await video.play().catch(() => undefined);
      }
    });
  }

  video.addEventListener("loadstart", resetZoom);
  surface.addEventListener("wheel", event => {
    if (event.ctrlKey || !video.videoWidth) return;
    event.preventDefault();
    const next = Math.max(1, Math.min(5, zoom - Math.sign(event.deltaY) * .1));
    const rect = surface.getBoundingClientRect();
    const mouseX = event.clientX - rect.left - rect.width / 2;
    const mouseY = event.clientY - rect.top - rect.height / 2;
    x = mouseX - (mouseX - x) * next / zoom;
    y = mouseY - (mouseY - y) * next / zoom;
    zoom = next;
    applyZoom();
  }, { passive: false });
  surface.onpointerdown = event => {
    if (zoom <= 1 || event.button !== 0) return;
    surface.setPointerCapture(event.pointerId);
    drag = { id: event.pointerId, x: event.clientX - x, y: event.clientY - y };
  };
  surface.onpointermove = event => {
    if (!drag || drag.id !== event.pointerId) return;
    x = event.clientX - drag.x;
    y = event.clientY - drag.y;
    applyZoom();
  };
  surface.onlostpointercapture = () => { drag = undefined; };

  function handleKey(event: KeyboardEvent) {
    switch (event.key.toLowerCase()) {
      case " ": if (video.paused) play(); else video.pause(); break;
      case "arrowleft":
      case "arrowright":
        if (Number.isFinite(video.duration)) {
          video.currentTime = Math.max(0, Math.min(video.duration, video.currentTime + (event.key === "ArrowLeft" ? -5 : 5)));
        }
        break;
      case "s":
      case "d":
        speed.selectedIndex = Math.max(0, Math.min(speed.options.length - 1, speed.selectedIndex + (event.key.toLowerCase() === "s" ? -1 : 1)));
        speed.dispatchEvent(new Event("change"));
        break;
      case "[":
      case "]":
      case "{":
      case "}": imageControls.adjust(event.key); break;
      case "r": imageControls.reset(); break;
      case "z": resetZoom(); break;
      case "f":
        if (document.fullscreenElement === root) void document.exitFullscreen();
        else root.querySelector<HTMLButtonElement>('[data-action="fullscreen"]')!.click();
        break;
      default: return false;
    }
    event.preventDefault();
    return true;
  }

  return { player, play, handleKey };
}
