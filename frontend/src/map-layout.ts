import type { MapPlace } from "./types";
// Group screen-overlapping targets without moving or altering catalogue coordinates.
export function clusterPlaces(
  places: MapPlace[],
  project: (place: MapPlace) => { x: number; y: number },
  gap = 64,
): MapPlace[][] {
  const roots = places.map((_, index) => index);
  const root = (index: number): number =>
    roots[index] === index ? index : root(roots[index]);
  const points = places.map(project);
  for (let a = 0; a < places.length; a++)
    for (let b = a + 1; b < places.length; b++) {
      if (
        Math.hypot(points[a].x - points[b].x, points[a].y - points[b].y) < gap
      )
        roots[root(b)] = root(a);
    }
  const groups = new Map<number, MapPlace[]>();
  places.forEach((place, index) => {
    const key = root(index);
    groups.set(key, [...(groups.get(key) ?? []), place]);
  });
  return [...groups.values()];
}
