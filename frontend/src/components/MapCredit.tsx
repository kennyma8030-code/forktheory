// Kept apart from the map's own code (map/style.ts), which comes after the
// page and which the credit does not wait for.
const ATTRIBUTION: { label: string; href: string }[] = [
  { label: "OpenFreeMap", href: "https://openfreemap.org" },
  { label: "© OpenMapTiles", href: "https://www.openmaptiles.org/" },
  { label: "© OpenStreetMap", href: "https://www.openstreetmap.org/copyright" },
];

/** Who the map's tiles and data are from. The licences require it wherever
 *  the map shows; each screen places it where nothing covers it. */
export function MapCredit() {
  return (
    <p className="map-credit">
      {ATTRIBUTION.map((a, i) => (
        <span key={a.href}>
          {i > 0 && " "}
          <a href={a.href} target="_blank" rel="noopener noreferrer">{a.label}</a>
        </span>
      ))}
    </p>
  );
}
