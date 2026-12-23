import type { MutableRefObject } from "react";
import type { MapControls } from "../../map/MapView";
import { Icon } from "../Icon";
import { MapCredit } from "../MapCredit";

interface Props {
  controls: MutableRefObject<MapControls | null>;
  /** Frames the whole list again. */
  onHome: () => void;
  /** The reader has moved the map since the list was last set to it, so there
   *  is an area to offer; or the list is kept to one. */
  offered: boolean;
  inZone: boolean;
  onArea: () => void;
  onLeaveArea: () => void;
}

/** What stands on the map: the way in and out, the way back to the whole
 *  city, and the offer to keep the list to what is in sight. The map itself
 *  is the page's one map (App.tsx), which shows through here. */
export function MapWindow({ controls, onHome, offered, inZone, onArea, onLeaveArea }: Props) {
  return (
    <div className="mapwin">
      <button type="button" className={`map-area${offered || inZone ? " on" : ""}${inZone ? " set" : ""}`} aria-pressed={inZone} onClick={inZone ? onLeaveArea : onArea}>
        <Icon name={inZone ? "close" : "refresh"} size={15} /><span>{inZone ? "This area only" : "Search this area"}</span>
      </button>
      <div className="map-zoom">
        <button type="button" aria-label="Zoom in" onClick={(e) => controls.current?.zoomBy(0.8, e.nativeEvent)}><Icon name="plus" size={17} /></button>
        <button type="button" aria-label="Zoom out" onClick={(e) => controls.current?.zoomBy(-0.8, e.nativeEvent)}><Icon name="minus" size={17} /></button>
        <button type="button" aria-label="Whole city" onClick={onHome}><Icon name="target" size={17} /></button>
      </div>
      <MapCredit />
    </div>
  );
}
