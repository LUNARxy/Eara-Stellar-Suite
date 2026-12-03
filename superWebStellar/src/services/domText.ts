/**
 * DOM helpers that never parse markup.
 *
 * The alert and countdown helpers used to assign to `innerHTML`. Some of the
 * values they receive can carry backend text (`error.response.data.detail`,
 * server messages), so an HTML sink there was an XSS path. These helpers write
 * `textContent` only: markup is displayed literally and no node is created from
 * the value.
 */

/** Write a value as literal text. Missing elements are ignored. */
export function setText(element: Element | null | undefined, value: unknown): void {
  if (!element) {
    return
  }
  element.textContent = value === null || value === undefined ? '' : String(value)
}

/**
 * Replace an element with an inert clone of itself.
 *
 * Used to drop the click listeners a previous alert attached before reopening
 * the modal. Cloning does not re-parse HTML, unlike the `outerHTML` self-assign
 * it replaces.
 */
export function resetElement(element: Element | null | undefined): void {
  if (!element || !element.parentNode) {
    return
  }
  const fresh = element.cloneNode(true)
  element.parentNode.replaceChild(fresh, element)
}

/** Append a Material Icons ligature as a real element, never as a string. */
export function appendIcon(container: Element | null | undefined, ligature: string): void {
  if (!container) {
    return
  }
  const icon = document.createElement('i')
  icon.className = 'material-icons'
  icon.textContent = ligature
  container.appendChild(icon)
}
