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
