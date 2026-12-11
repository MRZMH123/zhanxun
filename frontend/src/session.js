// Only the cookie selector is stored here. The server keeps the login token HttpOnly.
const slotKey = 'zhanxun.sessionSlot'
export function hasSavedSession() { return Boolean(sessionStorage.getItem(slotKey)) }
export function sessionSlot() {
  let slot = sessionStorage.getItem(slotKey)
  if (!slot) {
    slot = requestId()
    saveSession(slot)
  }
  return slot
}
export function requestId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('')
}
export function saveSession(slot) { sessionStorage.setItem(slotKey, slot) }
export function downloadUrl(orderId) {
  const slot = sessionSlot()
  return '/api/v1/orders/' + orderId + '/download' + (slot ? '?slot=' + slot : '')
}
export async function sessionFetch(path, options = {}, slot = sessionSlot()) {
  const headers = new Headers(options.headers)
  if (slot) headers.set('X-Session-Slot', slot)
  const response = await fetch('/api/v1' + path, { ...options, headers, credentials: 'same-origin' })
  if (response.status === 401 && slot === sessionSlot() && !path.startsWith('/auth/')) {
    window.dispatchEvent(new Event('zhanxun-session-expired'))
  }
  return response
}
