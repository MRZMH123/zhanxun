const controlSelector = 'button, a[href], summary, [role="button"], [role="tab"], label:has(input:is([type="radio"], [type="checkbox"]))'
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)')

export function installHoverRipples(root) {
  const active = new Map()

  function onEnter(event) {
    if (event.pointerType !== 'mouse' || reducedMotion.matches || document.documentElement.hasAttribute('data-paused')) return
    const host = event.target instanceof Element && event.target.closest(controlSelector)
    if (!(host instanceof HTMLElement) || !root.contains(host) || host.hasAttribute('data-no-ripple')) return
    if ((event.relatedTarget instanceof Node && host.contains(event.relatedTarget)) ||
        host.closest('[inert], [aria-disabled="true"]') || host.matches(':disabled') ||
        (host instanceof HTMLLabelElement && host.control?.disabled)) return

    // A quick re-entry starts a fresh ring at the new pointer position.
    active.get(host)?.()
    const { left, top } = host.getBoundingClientRect()
    const x = event.clientX - left - host.clientLeft
    const y = event.clientY - top - host.clientTop
    const radius = Math.ceil(Math.hypot(Math.max(x, host.clientWidth - x), Math.max(y, host.clientHeight - y)))
    if (!radius) return

    const clip = document.createElement('span')
    clip.className = 'hover-ripple'
    clip.setAttribute('aria-hidden', 'true')
    const ring = document.createElement('span')
    ring.className = 'hover-ripple__ring'
    ring.style.width = ring.style.height = radius * 2 + 'px'
    ring.style.left = x - radius + 'px'
    ring.style.top = y - radius + 'px'
    clip.append(ring)
    const needsPosition = getComputedStyle(host).position === 'static'
    if (needsPosition) host.classList.add('hover-ripple-origin')
    host.append(clip)

    const animation = ring.animate([
      { transform: 'scale(0.012)', opacity: 0.95 },
      { opacity: 0.74, offset: 0.35 },
      { transform: 'scale(1)', opacity: 0 }
    ], { duration: 740, easing: 'cubic-bezier(.18,.60,.32,1)', fill: 'forwards' })

    function clear() {
      if (active.get(host) !== clear) return
      active.delete(host)
      animation.cancel()
      clip.remove()
      if (needsPosition) host.classList.remove('hover-ripple-origin')
    }
    active.set(host, clear)
    animation.finished.then(clear, clear)
  }

  root.addEventListener('pointerover', onEnter, { passive: true })
  return () => {
    root.removeEventListener('pointerover', onEnter)
    for (const clear of active.values()) clear()
  }
}
