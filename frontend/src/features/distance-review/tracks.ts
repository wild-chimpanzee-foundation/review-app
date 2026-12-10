import { icon } from "../../shared/lucide";

export type TrackIndividual = { id: string; individual_number: number };
export type TrackSample = { individual_id: string; offset_ms: number; distance_m: number | null; status: string; skip_reason: string | null };
export type TracksModel = {
  individuals: TrackIndividual[];
  samples: TrackSample[];
  offsets: number[];
  duration: number;
  activeId: string | null;
  currentOffset: number | null;
  preview?: TrackSample;
};

const COLORS = { active: "#f59e0b", inactive: "#94a3b8", unsaved: "#38bdf8", grid: "#80808026", text: "#94a3b8" };
const LABEL_WIDTH = 62;
const RIGHT = 18;
const TOP = 22;
const BOTTOM = 52;
const finite = (n: number): boolean => Number.isFinite(n);

/** Compact, dependency-free distance and review-status timeline. */
export class DistanceTracks {
  private model: TracksModel | null = null;
  private ctx: CanvasRenderingContext2D | null;
  private resizeObserver: ResizeObserver | null = null;
  private distanceBottom = TOP;
  private laneHeight = 1;
  private distanceMax = 1;
  private hover: { x: number; y: number } | null = null;
  private readonly onMove = (event: MouseEvent): void => {
    const rect = this.canvas.getBoundingClientRect();
    this.hover = { x: event.clientX - rect.left, y: event.clientY - rect.top };
    this.draw();
  };
  private readonly onLeave = (): void => { this.hover = null; this.draw(); };
  private readonly onClick = (event: MouseEvent): void => {
    const model = this.model;
    if (!model || !model.offsets.length) return;
    const rect = this.canvas.getBoundingClientRect();
    const px = event.clientX - rect.left;
    const py = event.clientY - rect.top;
    const offsetMs = this.nearestOffset(this.xToOffset(px, this.plotWidth()), model.offsets);
    const lane = this.individualAt(py);
    let id = lane?.id;
    if (!id) {
      let best = Infinity;
      for (const sample of model.samples) {
        if (sample.distance_m == null || !finite(sample.distance_m)) continue;
        const distance = Math.abs(this.distanceY(sample.distance_m) - py);
        if (distance < best) { best = distance; id = sample.individual_id; }
      }
      id ??= model.activeId ?? model.individuals[0]?.id;
    }
    if (id) this.select(id, offsetMs);
  };

  constructor(private readonly canvas: HTMLCanvasElement, private readonly legend: HTMLElement,
    private readonly onSelect: (individualId: string, offset: number) => void) {
    this.ctx = canvas.getContext("2d");
    canvas.addEventListener("mousemove", this.onMove);
    canvas.addEventListener("mouseleave", this.onLeave);
    canvas.addEventListener("click", this.onClick);
    if (typeof ResizeObserver !== "undefined") {
      this.resizeObserver = new ResizeObserver(() => this.draw());
      this.resizeObserver.observe(canvas);
    }
  }

  render(model: TracksModel): void { this.model = model; this.renderLegend(); this.draw(); }

  private renderLegend(): void {
    if (!this.model) return;
    this.legend.replaceChildren();
    for (const individual of this.model.individuals) {
      const button = document.createElement("button");
      button.type = "button";
      button.append(icon("circle-dot"), ` #${individual.individual_number}`);
      button.title = `Review individual ${individual.individual_number}`;
      button.setAttribute("aria-pressed", String(individual.id === this.model.activeId));
      button.addEventListener("click", () => this.select(individual.id, this.model?.currentOffset ?? this.model?.offsets[0] ?? 0));
      this.legend.append(button);
    }
  }

  private select(id: string, offset: number): void { this.onSelect(id, offset); }
  private plotWidth(): number { return Math.max(1, this.canvas.clientWidth - LABEL_WIDTH - RIGHT); }
  private xToOffset(x: number, width: number): number {
    const durationMs = Math.max(1, (this.model?.duration ?? 1) * 1000);
    return Math.max(0, Math.min(durationMs, (x - LABEL_WIDTH) / width * durationMs));
  }
  private nearestOffset(value: number, offsets: number[]): number {
    let nearest = offsets[0];
    for (const offset of offsets) if (Math.abs(offset - value) < Math.abs(nearest - value)) nearest = offset;
    return nearest;
  }
  private individualAt(y: number): TrackIndividual | undefined {
    if (!this.model || y < this.distanceBottom) return undefined;
    return this.model.individuals[Math.floor((y - this.distanceBottom) / this.laneHeight)];
  }
  private distanceY(value: number): number {
    return this.distanceBottom - value / this.distanceMax * (this.distanceBottom - TOP);
  }

  private draw(): void {
    const ctx = this.ctx, model = this.model;
    if (!ctx || !model) return;
    const width = Math.max(1, this.canvas.clientWidth);
    const height = Math.max(188, TOP + BOTTOM + model.individuals.length * 48);
    const plotBottom = height - BOTTOM;
    const band = (plotBottom - TOP) / 4;
    this.distanceBottom = plotBottom - band;
    this.laneHeight = band / Math.max(1, model.individuals.length);
    const ratio = window.devicePixelRatio || 1;
    this.canvas.width = Math.round(width * ratio); this.canvas.height = Math.round(height * ratio);
    this.canvas.style.height = `${height}px`;
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0); ctx.clearRect(0, 0, width, height);
    const plotWidth = this.plotWidth(), durationMs = Math.max(1, model.duration * 1000);
    const x = (offset: number): number => LABEL_WIDTH + Math.max(0, Math.min(durationMs, offset)) / durationMs * plotWidth;
    const byId = new Map<string, TrackSample[]>();
    const at = new Map<string, TrackSample>();
    const valid: TrackSample[] = [];
    for (const sample of model.samples) {
      if (!finite(sample.offset_ms) || sample.offset_ms < 0 || sample.offset_ms > durationMs) continue;
      valid.push(sample);
      const own = byId.get(sample.individual_id) ?? []; own.push(sample); byId.set(sample.individual_id, own);
      at.set(`${sample.individual_id}:${sample.offset_ms}`, sample);
    }
    for (const own of byId.values()) own.sort((a, b) => a.offset_ms - b.offset_ms);
    const values = valid.flatMap(s => s.distance_m != null && finite(s.distance_m) ? [s.distance_m] : []);
    if (model.preview?.distance_m != null && finite(model.preview.distance_m)) values.push(model.preview.distance_m);
    this.distanceMax = Math.max(1, Math.ceil(Math.max(0, ...values) * 1.1));
    ctx.font = "11px system-ui, sans-serif"; ctx.textBaseline = "middle";
    ctx.fillStyle = COLORS.text;
    ctx.textAlign = "left";
    if (model.individuals.length) ctx.fillText("Distance (m) / status lanes", LABEL_WIDTH, 8);
    ctx.strokeStyle = COLORS.text; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(LABEL_WIDTH, TOP); ctx.lineTo(LABEL_WIDTH, plotBottom);
    ctx.lineTo(LABEL_WIDTH + plotWidth, plotBottom); ctx.stroke();
    ctx.textAlign = "center";
    const timeInterval = Math.max(1, model.duration / 6);
    const timeScale = 10 ** Math.floor(Math.log10(timeInterval));
    const timeRatio = timeInterval / timeScale;
    const timeStep = (timeRatio < 1.5 ? 1 : timeRatio < 3.5 ? 2 : timeRatio < 7.5 ? 5 : 10) * timeScale;
    for (let second = 0; second <= model.duration; second += timeStep) {
      ctx.fillText(String(second), x(second * 1000), plotBottom + 13);
    }
    ctx.fillText("Time (s)", LABEL_WIDTH + plotWidth / 2, plotBottom + 34);
    ctx.textAlign = "right";
    const distanceStep = Math.max(1, Math.ceil(this.distanceMax / 5));
    for (let value = 0; value <= this.distanceMax; value += distanceStep) {
      const py = this.distanceY(value);
      ctx.strokeStyle = COLORS.grid;
      ctx.beginPath(); ctx.moveTo(LABEL_WIDTH, py); ctx.lineTo(LABEL_WIDTH + plotWidth, py); ctx.stroke();
      ctx.fillText(`${value} m`, LABEL_WIDTH - 7, py);
    }
    const scheduled = [...new Set(model.offsets.filter(o => finite(o) && o >= 0 && o <= durationMs))].sort((a, b) => a - b);
    for (const [lane, individual] of model.individuals.entries()) {
      const own = byId.get(individual.id) ?? [];
      const color = individual.id === model.activeId ? COLORS.active : COLORS.inactive;
      ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.beginPath();
      let connected = false;
      for (const offset of scheduled) {
        const sample = at.get(`${individual.id}:${offset}`);
        if (!sample) { connected = false; continue; }
        const measured = sample.distance_m != null && finite(sample.distance_m) && !sample.skip_reason && !["pending", "unreviewed"].includes(sample.status);
        if (!measured) { connected = false; continue; }
        const px = x(sample.offset_ms), py = this.distanceY(sample.distance_m!);
        if (connected) ctx.lineTo(px, py); else ctx.moveTo(px, py);
        connected = true;
      }
      ctx.stroke();
      for (const sample of own) {
        const px = x(sample.offset_ms);
        if (sample.distance_m != null && finite(sample.distance_m) && !sample.skip_reason) {
          ctx.fillStyle = color; ctx.strokeStyle = color; ctx.beginPath(); ctx.arc(px, this.distanceY(sample.distance_m), 3, 0, Math.PI * 2);
          if (["pending", "unreviewed"].includes(sample.status)) { ctx.fillStyle = "white"; ctx.fill(); ctx.stroke(); } else ctx.fill();
        }
      }
      const laneY = this.distanceBottom + (lane + 0.5) * this.laneHeight;
      ctx.textAlign = "left"; ctx.fillStyle = COLORS.text; ctx.fillText(`#${individual.individual_number}`, 4, laneY);
      for (let i = 0; i < scheduled.length; i++) {
        const offset = scheduled[i], sample = at.get(`${individual.id}:${offset}`);
        const px = x(offset);
        if (sample?.skip_reason) {
          ctx.save(); ctx.strokeStyle = color;
          ctx.lineWidth = sample.skip_reason === "individual absent" ? 5 : 2;
          ctx.setLineDash(sample.skip_reason === "midpoint not visible" ? [1, 3] : []);
          const start = x(i > 0 ? (scheduled[i - 1] + offset) / 2 : 0);
          const end = x(i + 1 < scheduled.length ? (scheduled[i + 1] + offset) / 2 : durationMs);
          ctx.beginPath(); ctx.moveTo(start, laneY); ctx.lineTo(end, laneY); ctx.stroke(); ctx.restore();
        } else if (!sample || ["pending", "unreviewed"].includes(sample.status)) {
          ctx.strokeStyle = color; ctx.fillStyle = "white"; ctx.lineWidth = 1.5; ctx.beginPath(); ctx.arc(px, laneY, 3, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
        }
      }
    }
    const preview = model.preview;
    if (preview) {
      const px = x(preview.offset_ms);
      if (preview.distance_m != null && finite(preview.distance_m)) {
        const py = this.distanceY(preview.distance_m); ctx.fillStyle = COLORS.unsaved; ctx.beginPath(); ctx.moveTo(px, py - 5); ctx.lineTo(px + 5, py); ctx.lineTo(px, py + 5); ctx.lineTo(px - 5, py); ctx.closePath(); ctx.fill();
      } else {
        const lane = model.individuals.findIndex(i => i.id === preview.individual_id);
        if (lane >= 0) { const py = this.distanceBottom + (lane + 0.5) * this.laneHeight; ctx.fillStyle = COLORS.unsaved; ctx.beginPath(); ctx.moveTo(px, py - 5); ctx.lineTo(px + 5, py); ctx.lineTo(px, py + 5); ctx.lineTo(px - 5, py); ctx.closePath(); ctx.fill(); }
      }
    }
    if (model.currentOffset !== null && finite(model.currentOffset)) {
      const px = x(model.currentOffset); ctx.strokeStyle = COLORS.active; ctx.lineWidth = 1; ctx.setLineDash([3, 3]);
      ctx.beginPath(); ctx.moveTo(px, TOP); ctx.lineTo(px, height - BOTTOM); ctx.stroke(); ctx.setLineDash([]);
    }
    if (this.hover) this.drawTooltip(ctx, this.hover.x, this.hover.y, at, scheduled, height, width);
  }

  private drawTooltip(ctx: CanvasRenderingContext2D, px: number, py: number, at: Map<string, TrackSample>, offsets: number[], height: number, width: number): void {
    const individual = this.individualAt(py);
    if (!individual || px < LABEL_WIDTH || !offsets.length) return;
    const offset = this.nearestOffset(this.xToOffset(px, this.plotWidth()), offsets);
    const sample = at.get(`${individual.id}:${offset}`);
    const number = individual.individual_number;
    const text = `${(offset / 1000).toFixed(2)}s · ${sample ? sample.distance_m == null ? sample.skip_reason ?? sample.status : `${sample.distance_m.toFixed(2)}m · ${sample.status}` : "unsaved / unreviewed"}`;
    ctx.font = "11px system-ui, sans-serif"; const boxWidth = ctx.measureText(text).width + 12;
    const bx = Math.min(width - boxWidth - 3, Math.max(LABEL_WIDTH, px + 8));
    const by = Math.min(height - 25, Math.max(this.distanceBottom, py - 23));
    ctx.fillStyle = "#202833"; ctx.fillRect(bx, by, boxWidth, 20); ctx.fillStyle = "white"; ctx.textAlign = "left"; ctx.textBaseline = "middle";
    ctx.fillText(`#${number} · ${text}`, bx + 6, by + 10);
  }
}
