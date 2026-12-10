import { divIcon, featureGroup, map, marker, tileLayer, type Map as LeafletMap } from "leaflet";
import "leaflet/dist/leaflet.css";
import { t } from "../../shared/i18n";

export type VideoLocation = {
  latitude: number;
  longitude: number;
  camera_id: string | null;
  video_count: number;
};

export function setupLocationMap(card: HTMLElement, host: HTMLElement, basemap: HTMLInputElement) {
  let current: LeafletMap | undefined;
  const tiles = tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>',
    maxZoom: 19,
  });
  const syncBasemap = () => {
    if (!current) return;
    if (basemap.checked) tiles.addTo(current);
    else tiles.remove();
  };
  basemap.onchange = syncBasemap;
  const icon = divIcon({
    className: "overview-map-marker",
    iconSize: [16, 16],
  });

  function clear() {
    current?.remove();
    current = undefined;
    card.hidden = true;
  }

  function render(locations: VideoLocation[]) {
    clear();
    const markers = locations
      .filter(({ latitude, longitude }) => Number.isFinite(latitude) && Number.isFinite(longitude))
      .map(location => {
        const label = document.createElement("span");
        const videos = t("{count} videos", { count: location.video_count });
        label.textContent = location.camera_id ? `${location.camera_id} · ${videos}` : videos;
        return marker([location.latitude, location.longitude], {
          icon, title: label.textContent, alt: label.textContent,
        }).bindTooltip(label);
      });
    if (!markers.length) return;
    card.hidden = false;
    current = map(host, { maxZoom: 19 });
    const layer = featureGroup(markers).addTo(current);
    if (markers.length === 1) current.setView(markers[0].getLatLng(), 10);
    else current.fitBounds(layer.getBounds(), { padding: [30, 30], maxZoom: 18 });
    syncBasemap();
  }

  return { render, clear };
}
