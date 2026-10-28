import { useEffect, useRef, useState } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import type { MapPlace, Snapshot } from "./types";
import { Icon } from "./Icon";
import { clusterPlaces } from "./map-layout";

export function TravelMap({
  places,
  selected,
  onSelect,
  snapshot,
  dayIndex = 0,
  label = "London",
  selectionVersion = 0,
}: {
  places: MapPlace[];
  selected: string | null;
  onSelect: (id: string) => void;
  snapshot?: Snapshot | null;
  dayIndex?: number;
  label?: string;
  selectionVersion?: number;
}) {
  const container = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const layers = useRef<L.LayerGroup | null>(null);
  const signature = useRef("");
  const currentPlaces = useRef<MapPlace[]>([]);
  const [tiles, setTiles] = useState(false);
  const [tileError, setTileError] = useState(false);
  const [zoom, setZoom] = useState(12);
  useEffect(() => {
    if (!container.current) return;
    const instance = L.map(container.current, {
      center: [51.5074, -0.1278],
      zoom: 12,
      scrollWheelZoom: false,
      attributionControl: false,
      zoomControl: true,
    });
    const credit = document.createElement("span");
    credit.textContent = String(
      import.meta.env.VITE_PUBLIC_TILE_CREDIT ??
        "Map tiles © OpenStreetMap contributors",
    );
    const creditUrl = String(
      import.meta.env.VITE_PUBLIC_TILE_CREDIT_URL ??
        "https://www.openstreetmap.org/copyright",
    );
    const anchor = document.createElement("a");
    anchor.href = creditUrl.startsWith("https://")
      ? creditUrl
      : "https://www.openstreetmap.org/copyright";
    anchor.target = "_blank";
    anchor.rel = "noopener";
    anchor.textContent = credit.textContent;
    L.control
      .attribution({ prefix: false })
      .addAttribution(anchor.outerHTML)
      .addTo(instance);
    map.current = instance;
    instance.on("zoomend", () => setZoom(instance.getZoom()));
    layers.current = L.layerGroup().addTo(instance);
    const observer = new ResizeObserver(() => {
      instance.invalidateSize();
      if (
        container.current?.clientWidth &&
        container.current.clientHeight &&
        currentPlaces.current.length
      ) {
        instance.fitBounds(
          L.latLngBounds(
            currentPlaces.current.map((p) => [p.latitude, p.longitude]),
          ),
          {
            padding: [48, 48],
            maxZoom: 17,
            animate: false,
          },
        );
      }
    });
    observer.observe(container.current);
    return () => {
      observer.disconnect();
      instance.remove();
      map.current = null;
      layers.current = null;
    };
  }, []);
  useEffect(() => {
    if (!map.current || !tiles) return;
    // Default OSM standard tiles: browser UA/Referer, ordinary HTTP caching, no prefetch.
    const configured = import.meta.env.VITE_PUBLIC_TILE_URL as
      string | undefined;
    const custom =
      configured &&
      configured !== "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
    if (
      custom &&
      (!configured.startsWith("https://") ||
        !import.meta.env.VITE_PUBLIC_TILE_CREDIT ||
        !import.meta.env.VITE_PUBLIC_TILE_CREDIT_URL)
    ) {
      setTileError(true);
      return;
    }
    const url = configured ?? "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
    const layer = L.tileLayer(url, {
      maxZoom: 19,
      minZoom: 2,
      updateWhenIdle: true,
      keepBuffer: 0,
    });
    layer.on("tileerror", () => setTileError(true));
    layer.addTo(map.current);
    return () => {
      layer.remove();
    };
  }, [tiles]);
  useEffect(() => {
    if (!map.current || !layers.current) return;
    const group = layers.current;
    currentPlaces.current = places;
    group.clearLayers();
    if (snapshot) {
      const coords = new Map<string, L.LatLngTuple>();
      snapshot.candidates.forEach((c) =>
        coords.set(c.id, [c.latitude, c.longitude]),
      );
      snapshot.days.forEach((d) =>
        d.items.forEach((i) => {
          if (i.place_id && coords.has(i.place_id))
            coords.set(i.id, coords.get(i.place_id)!);
        }),
      );
      if (snapshot.constraints.start)
        coords.set("start", [
          snapshot.constraints.start.latitude,
          snapshot.constraints.start.longitude,
        ]);
      if (snapshot.constraints.end)
        coords.set("end", [
          snapshot.constraints.end.latitude,
          snapshot.constraints.end.longitude,
        ]);
      snapshot.days[dayIndex]?.legs.forEach((leg) => {
        const from = coords.get(leg.from_id),
          to = coords.get(leg.to_id);
        if (!from || !to) return;
        const label = document.createElement("span");
        label.textContent = `${leg.evidence === "estimated" ? "Estimated" : "Provider-reported"} connection · ${Math.ceil(leg.duration_s / 60)} min. Straight connector; no route geometry.`;
        L.polyline([from, to], {
          color: "#a65e35",
          weight: 3,
          dashArray: "6 7",
          opacity: 0.8,
        })
          .bindTooltip(label)
          .addTo(group);
      });
    }
    const clusters = clusterPlaces(places, (place) =>
      map.current!.latLngToLayerPoint([place.latitude, place.longitude]),
    );
    clusters.forEach((members) => {
      const place = members[0];
      const multiple = members.length > 1;
      const active = members.some((member) => member.id === selected);
      const label = document.createElement("span");
      const title = multiple
        ? `${members.length} nearby places — open the list`
        : place.name;
      label.textContent = title;
      const marker = L.marker([place.latitude, place.longitude], {
        zIndexOffset: active ? 1000 : 0,
        keyboard: true,
        title,
        alt: title,
        icon: L.divIcon({
          className:
            "map-pin" +
            (multiple ? " cluster-marker" : "") +
            (active ? " is-selected" : ""),
          html: multiple
            ? `<span><b>${members.length}</b><small>nearby</small></span>`
            : `<span>${places.indexOf(place) + 1}</span>`,
          iconSize: multiple ? [44, 48] : [32, 40],
          iconAnchor: multiple ? [22, 44] : [16, 36],
        }),
      })
        .bindTooltip(label)
        .addTo(group);
      if (multiple) {
        const list = document.createElement("div");
        const heading = document.createElement("strong");
        heading.textContent = "Nearby at this scale";
        list.append(heading);
        for (const member of members) {
          const choice = document.createElement("button");
          choice.type = "button";
          choice.className = "cluster-choice";
          choice.textContent = `${places.indexOf(member) + 1}. ${member.name}`;
          choice.dataset.placeId = member.id;
          choice.onclick = () => {
            onSelect(member.id);
            map.current?.closePopup();
            window.setTimeout(
              () =>
                (
                  container.current?.querySelector(
                    ".map-pin.is-selected",
                  ) as HTMLElement | null
                )?.focus(),
              0,
            );
          };
          list.append(choice);
        }
        list.onkeydown = (event) => {
          if (event.key === "Escape") {
            map.current?.closePopup();
            marker.getElement()?.focus();
          }
        };
        marker
          .bindPopup(list, { maxWidth: 260 })
          .on("popupopen", () => list.querySelector("button")?.focus());
      } else marker.on("click", () => onSelect(place.id));
    });
    const next = places
      .map((p) => `${p.id}:${p.latitude}:${p.longitude}`)
      .join("|");
    if (
      next &&
      signature.current !== next &&
      container.current?.clientWidth &&
      container.current.clientHeight
    ) {
      map.current.fitBounds(
        L.latLngBounds(places.map((p) => [p.latitude, p.longitude])),
        { padding: [48, 48], maxZoom: 17, animate: false },
      );
      signature.current = next;
    }
  }, [places, selected, onSelect, snapshot, dayIndex, zoom]);
  useEffect(() => {
    const target = places.find((place) => place.id === selected);
    if (
      target &&
      map.current &&
      !map.current.getBounds().contains([target.latitude, target.longitude])
    ) {
      map.current.panTo([target.latitude, target.longitude], {
        animate: false,
      });
    }
  }, [selected, selectionVersion, places]);
  return (
    <section className="map-panel" aria-label="Places map">
      <div className="panel-heading">
        <span className="eyebrow">YOUR BEARINGS</span>
        <span className="map-city">
          <Icon name="pin" size={14} /> {label}
        </span>
      </div>
      <div
        className="map-surface"
        ref={container}
        aria-label="Interactive map; the places list provides the same selections"
      />
      {!tiles && (
        <div className="map-pause">
          <Icon name="map" size={26} />
          <strong>Places, in perspective.</strong>
          <p>
            Markers use saved coordinates.
            <br />
            Load street tiles when you need them.
          </p>
          <button className="secondary small" onClick={() => setTiles(true)}>
            Load street map
          </button>
          <small>External OpenStreetMap tiles</small>
        </div>
      )}
      <div className="map-caption">
        <span className="dashed-key" /> Straight connectors are estimates, not
        street routes.
      </div>
      {tiles && (
        <button
          className="text-button tile-toggle"
          onClick={() => setTiles(false)}
        >
          Pause street tiles
        </button>
      )}
      {tileError && (
        <p role="status" className="map-error">
          Street tiles unavailable. Markers, places and the timeline still work.
        </p>
      )}
      <div className="map-bottom">
        <Icon name="book" />
        <p>
          <strong>Follow the story, not just the route.</strong>
          <span>Open a place to see its cultural sources.</span>
        </p>
      </div>
    </section>
  );
}
