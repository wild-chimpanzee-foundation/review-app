import { icon } from "../lucide";

import { createImageControls, updateRangeFill } from "./image-controls";

const speeds = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 3, 4, 5, 6, 7, 8, 9, 10, 15, 20, 25];

export class ReviewPlayer {
  public readonly video: HTMLVideoElement;
  public fps: number | null = null;
  private controls: HTMLDivElement;
  private scrub: HTMLInputElement;
  private stamp: HTMLOutputElement;
  private intervalCancel: (() => void) | null = null;
  private readonly imageControls?: ReturnType<typeof createImageControls>;
  private readonly resetZoom?: () => void;

  constructor(root: HTMLElement, { externalImageControls = false } = {}) {
    const video = root.querySelector('video');
    if (!video) throw new Error('ReviewPlayer requires a video element');
    this.video = video;
    const surface = video.closest<HTMLElement>('.video-surface');
    if (!surface) throw new Error('ReviewPlayer requires .video-surface');
    this.controls = document.createElement('div');
    this.controls.className = 'player-controls';
    this.controls.innerHTML = `
      <button type="button" data-action="play" aria-label="Play"></button>
      <input data-action="scrub" type="range" min="0" max="0" step="any" value="0" aria-label="Seek video">
      <div class="playback-settings">
        <output aria-label="Playback time">00:00 / 00:00</output>
        <select data-action="speed" aria-label="Playback speed"></select>
        <button type="button" data-action="mute" aria-label="Unmute"></button>
        <button type="button" data-action="fullscreen" aria-label="Fullscreen"></button>
      </div>`;
    surface.after(this.controls);
    this.scrub = this.controls.querySelector('[data-action="scrub"]')!;
    this.stamp = this.controls.querySelector('output')!;
    if (!externalImageControls) {
      const options = document.createElement("details");
      options.className = "player-options";
      options.innerHTML = '<summary>Brightness, contrast &amp; zoom</summary>';
      const zoom = document.createElement("label");
      zoom.innerHTML = 'Zoom <input type="range" min="100" max="300" value="100">';
      const zoomInput = zoom.querySelector("input")!;
      const applyZoom = () => { video.style.transform = `scale(${zoomInput.valueAsNumber / 100})`; };
      this.resetZoom = () => { zoomInput.value = "100"; applyZoom(); };
      zoomInput.oninput = applyZoom;
      this.imageControls = createImageControls(video, this.resetZoom);
      options.append(this.imageControls.element, zoom);
      this.controls.after(options);
    }
    const button = (action: string) => this.controls.querySelector<HTMLButtonElement>(`[data-action="${action}"]`)!;
    const speed = this.controls.querySelector<HTMLSelectElement>('[data-action="speed"]')!;
    speed.replaceChildren(...speeds.map(rate => new Option(
      `${Number.isInteger(rate) ? rate.toFixed(1) : rate}x`,
      String(rate), rate === 1, rate === 1,
    )));
    const play = () => { this.cancelInterval(); if (this.video.paused) void this.video.play().catch(() => this.showError()); else this.video.pause(); };
    button('play').addEventListener('click', play);
    button('mute').addEventListener('click', () => { this.video.muted = !this.video.muted; });
    button('fullscreen').addEventListener('click', () => { void root.requestFullscreen?.().catch(() => {}); });
    speed.addEventListener('change', () => {
      try { video.defaultPlaybackRate = video.playbackRate = Number(speed.value); }
      catch { speed.value = String(video.playbackRate); }
    });
    this.scrub.addEventListener("input", () => {
      updateRangeFill(this.scrub);
      if (!externalImageControls) this.seek(this.scrub.valueAsNumber);
      else this.setTime(this.scrub.valueAsNumber);
    });
    this.video.addEventListener('timeupdate', () => this.update());
    this.video.addEventListener('loadedmetadata', () => {
      this.scrub.max = String(this.video.duration || 0); this.update();
      if (this.video.videoWidth && this.video.videoHeight) surface.style.setProperty('--video-ratio', `${this.video.videoWidth} / ${this.video.videoHeight}`);
    });
    this.video.addEventListener('loadstart', () => { surface.style.removeProperty('--video-ratio'); const msg = surface.querySelector<HTMLElement>('.media-message'); if (msg) { msg.hidden = true; msg.textContent = ''; } });
    this.video.addEventListener('error', () => this.showError());
    const updatePlay = () => {
      button("play").replaceChildren(icon(video.paused ? "play" : "pause"));
      button("play").setAttribute("aria-label", video.paused ? "Play" : "Pause");
    };
    const updateVolume = () => {
      button("mute").replaceChildren(icon(video.muted ? "volume-x" : "volume-2"));
      button("mute").setAttribute("aria-label", video.muted ? "Unmute" : "Mute");
    };
    button("fullscreen").append(icon("maximize"));
    updatePlay();
    updateVolume();
    video.addEventListener("play", updatePlay);
    video.addEventListener("pause", updatePlay);
    video.addEventListener("volumechange", updateVolume);
    this.video.addEventListener('ratechange', () => { if ([...speed.options].some(o => Number(o.value) === this.video.playbackRate)) speed.value = String(this.video.playbackRate); });
  }

  setSource(url: string | null, emptyMessage = 'No video available'): void {
    if (url && this.video.src === new URL(url, document.baseURI).href) return;
    this.cancelInterval();
    this.video.pause();
    const surface = this.video.closest<HTMLElement>('.video-surface');
    const message = surface?.querySelector<HTMLElement>('.media-message');
    this.video.removeAttribute('src'); this.video.load();
    if (surface) surface.style.removeProperty('--video-ratio');
    this.scrub.value = '0'; this.scrub.max = '0'; this.update();
    if (!url) { if (message) { message.textContent = emptyMessage; message.hidden = false; } return; }
    if (message) { message.hidden = true; message.textContent = ''; }
    this.video.src = url; this.video.load();
  }

  seek(seconds: number): void {
    this.cancelInterval();
    this.video.pause();
    this.setTime(seconds);
  }

  private setTime(seconds: number): void {
    if (!Number.isFinite(seconds)) return;
    const duration = Number.isFinite(this.video.duration) ? this.video.duration : seconds;
    this.video.currentTime = Math.max(0, Math.min(duration, seconds));
  }

  step(frameCount: number): void {
    this.seek(this.video.currentTime + frameCount / (this.fps ?? 25));
  }

  async playInterval(start: number, end: number): Promise<boolean> {
    this.cancelInterval();
    const video = this.video;
    if (!Number.isFinite(video.duration) || video.readyState < 2 || end <= start) return false;
    const tolerance = 0.0001;
    const target = Math.min(end, video.duration);
    const hasFrameCallbacks = typeof video.requestVideoFrameCallback === "function";
    video.pause();
    return new Promise(resolve => {
      let phase: "seeking" | "playing" | "ending" = "seeking";
      let animation = 0;
      let frameCallback: number | undefined;
      let shown = -Infinity;
      const events = ["seeked", "seeking", "timeupdate", "pause", "ended", "error"];
      const deadline = window.setTimeout(
        () => finish(false),
        Math.min(30000, Math.max(5000, 3000 * (target - start) / video.playbackRate)),
      );
      const finish = (ok: boolean) => {
        if (this.intervalCancel !== cancel) return;
        this.intervalCancel = null;
        clearTimeout(deadline);
        cancelAnimationFrame(animation);
        if (frameCallback !== undefined) video.cancelVideoFrameCallback(frameCallback);
        for (const event of events) video.removeEventListener(event, check);
        video.pause();
        resolve(ok);
      };
      const cancel = () => finish(false);
      const check = () => {
        if (this.intervalCancel !== cancel) return;
        if (video.error) {
          finish(false);
        } else if (phase === "seeking" && !video.seeking) {
          if (Math.abs(video.currentTime - start) > tolerance) {
            finish(false);
            return;
          }
          phase = "playing";
          void video.play().then(() => {
            if (this.intervalCancel !== cancel || phase !== "playing") return;
            animation = requestAnimationFrame(tick);
            if (hasFrameCallbacks) frameCallback = video.requestVideoFrameCallback(onFrame);
          }).catch(() => finish(false));
        } else if (phase === "playing") {
          if (video.currentTime >= target && (video.ended || !hasFrameCallbacks || shown >= target - tolerance)) {
            phase = "ending";
            video.pause();
            this.setTime(target);
            if (!video.seeking) finish(true);
          } else if (video.seeking || video.paused) {
            finish(false);
          }
        } else if (phase === "ending" && !video.seeking) {
          finish(Math.abs(video.currentTime - target) <= tolerance && video.readyState >= 2);
        }
      };
      const tick = () => {
        check();
        if (this.intervalCancel === cancel && phase === "playing") animation = requestAnimationFrame(tick);
      };
      const onFrame: VideoFrameRequestCallback = (_now, metadata) => {
        shown = metadata.mediaTime;
        check();
        if (this.intervalCancel === cancel && phase === "playing") {
          frameCallback = video.requestVideoFrameCallback(onFrame);
        }
      };
      this.intervalCancel = cancel;
      for (const event of events) video.addEventListener(event, check);
      if (Math.abs(video.currentTime - start) > tolerance) this.setTime(start);
      check();
    });
  }

  handleKey(event: KeyboardEvent): boolean {
    const target = event.target as HTMLElement | null;
    if (target && /^(INPUT|SELECT|TEXTAREA|BUTTON)$/.test(target.tagName)) return false;
    let handled = true;
    switch (event.key) {
      case ' ': this.cancelInterval(); if (this.video.paused) void this.video.play().catch(() => this.showError()); else this.video.pause(); break;
      case 'ArrowLeft': case 'ArrowRight': if (!event.shiftKey) { handled = false; break; } this.seek(this.video.currentTime + (event.key === 'ArrowLeft' ? -5 : 5)); break;
      case 's': case 'S': case 'd': case 'D': { const speed = this.controls.querySelector<HTMLSelectElement>('[data-action="speed"]')!; const values = [...speed.options].map(option => Number(option.value)); const current = values.indexOf(this.video.playbackRate); const next = Math.max(0, Math.min(values.length - 1, current + (/s/i.test(event.key) ? -1 : 1))); this.video.defaultPlaybackRate = this.video.playbackRate = values[next]; speed.value = String(values[next]); break; }
      case '[': case '{': case ']': case '}': this.imageControls?.adjust(event.key); break;
      case 'z': case 'Z': this.resetZoom?.(); break;
      case 'f': case 'F': void this.video.closest('.player')?.requestFullscreen?.().catch(() => {}); break;
      case 'Escape': if (document.fullscreenElement) void document.exitFullscreen().catch(() => {}); else handled = false; break;
      default: handled = false;
    }
    if (handled) event.preventDefault();
    return handled;
  }
  setDimmed(value: boolean): void { this.video.classList.toggle('dimmed', value); }
  private cancelInterval(): void { this.intervalCancel?.(); }
  private showError(): void { const message = this.video.closest('.video-surface')?.querySelector<HTMLElement>('.media-message'); if (message) { message.textContent = 'Unable to load or play this video'; message.hidden = false; } }
  private update(): void {
    this.scrub.value = String(this.video.currentTime || 0);
    updateRangeFill(this.scrub);
    this.stamp.value = `${this.format(this.video.currentTime)} / ${this.format(this.video.duration)}`;
  }

  private format(seconds: number): string {
    const n = Number.isFinite(seconds) ? Math.floor(seconds) : 0;
    const minutes = String(Math.floor(n / 60)).padStart(2, "0");
    return `${minutes}:${String(n % 60).padStart(2, "0")}`;
  }
}
