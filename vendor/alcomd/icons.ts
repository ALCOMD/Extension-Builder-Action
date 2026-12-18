import arrowDown from './keyboard_arrow_down.svg?raw';
import arrowUp from './keyboard_arrow_up.svg?raw';

export type IconAsset = string;
export const keyboardArrowDownIcon = arrowDown;
export const keyboardArrowUpIcon = arrowUp;

export function resolveIconGeometry(asset: IconAsset) {
    const geometry = asset.trim().match(/^<svg xmlns="http:\/\/www\.w3\.org\/2000\/svg" height="20" viewBox="(0 -960 960 960)" width="20"><path d="([MmLlHhVvCcSsQqTtAaZz0-9., +\-]+)"\/><\/svg>$/);
    if (!geometry) throw new Error('Invalid sort icon geometry');
    return { viewBox: geometry[1], path: geometry[2] };
}
