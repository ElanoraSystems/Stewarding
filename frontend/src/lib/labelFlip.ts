const KEY = 'label_upside_down'

/** Whether labels should be turned 180 degrees because this computer's printer feeds them the other way up; remembered on this computer only. */
export function getFlip(): boolean {
  try {
    return localStorage.getItem(KEY) === '1'
  } catch {
    return false
  }
}

export function setFlip(on: boolean): void {
  try {
    localStorage.setItem(KEY, on ? '1' : '0')
  } catch {
    /* only a convenience */
  }
}

const SHAPE = 'label_shape'

export type LabelShape = 'portrait' | 'landscape'

/** Whether the browser label page is made for 50 x 75 mm stock fed the tall way (the default) or 75 x 50 mm; remembered on this computer only. */
export function getShape(): LabelShape {
  try {
    return localStorage.getItem(SHAPE) === 'landscape' ? 'landscape' : 'portrait'
  } catch {
    return 'portrait'
  }
}

export function setShape(shape: LabelShape): void {
  try {
    localStorage.setItem(SHAPE, shape)
  } catch {
    /* only a convenience */
  }
}
