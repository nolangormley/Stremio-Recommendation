// D-pad navigation for TV remotes (Fire TV sends arrows, Select as Enter, and Back).
// Arrow keys move focus to the nearest control in that direction.
// Select activates the focused control through the browser's own Enter handling.
// When a re-render removes the focused control, focus goes to the control
// nearest to the same place, so repeated Select presses keep working.

const DPAD_FOCUSABLE = 'button:not(:disabled), a[href], input:not([type=hidden]), select, textarea, [tabindex]:not([tabindex="-1"])'
const DPAD_DIRECTIONS = { ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right' }
// A control that is off to the side costs more than one that is further away in line.
const DPAD_ORTHOGONAL_COST = 3

function rectCenter(rect) {
	return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 }
}

// Gap between two ranges on one axis, 0 when they overlap.
function rangeGap(startA, endA, startB, endB) {
	return Math.max(0, startB - endA, startA - endB)
}

// Returns the index of the best rect in `candidates` to move to from `from`
// in `direction`, or -1 when no rect lies in that direction.
function pickTarget(from, candidates, direction) {
	const origin = rectCenter(from)
	const vertical = direction === 'up' || direction === 'down'
	const sign = direction === 'down' || direction === 'right' ? 1 : -1
	let best = -1
	let bestScore = Infinity

	candidates.forEach((rect, index) => {
		const center = rectCenter(rect)
		const along = sign * (vertical ? center.y - origin.y : center.x - origin.x)
		if (along <= 1) return
		const gap = vertical
			? rangeGap(from.left, from.right, rect.left, rect.right)
			: rangeGap(from.top, from.bottom, rect.top, rect.bottom)
		const offset = Math.abs(vertical ? center.x - origin.x : center.y - origin.y)
		const score = along + DPAD_ORTHOGONAL_COST * gap + 0.1 * offset
		if (score < bestScore) {
			bestScore = score
			best = index
		}
	})
	return best
}

// Returns the index of the rect whose center is nearest to `point`, or -1.
function nearestTo(point, candidates) {
	let best = -1
	let bestDistance = Infinity
	candidates.forEach((rect, index) => {
		const center = rectCenter(rect)
		const distance = Math.hypot(center.x - point.x, center.y - point.y)
		if (distance < bestDistance) {
			bestDistance = distance
			best = index
		}
	})
	return best
}

// Inside a text field, left and right move the caret; up and down leave the field.
// In a select, up and down change the value; left and right leave the control.
function keepsArrow(target, direction) {
	const textField = target.matches?.('textarea, input:not([type=button]):not([type=submit]):not([type=checkbox]):not([type=radio])')
	if (textField && (direction === 'left' || direction === 'right')) return true
	const select = target.matches?.('select, [role="listbox"]')
	return Boolean(select && (direction === 'up' || direction === 'down'))
}

if (typeof module !== 'undefined') {
	module.exports = { pickTarget, nearestTo, keepsArrow }
} else {
	installDpad()
}

function installDpad() {
	const dpad = { active: false, element: null, center: null }
	let keyboardNav = false

	// An open dialog (.modal) keeps focus inside it.
	function visibleControls() {
		const root = document.querySelector('dialog[open]') || document
		return [...root.querySelectorAll(DPAD_FOCUSABLE)].filter((node) => {
			const rect = node.getBoundingClientRect()
			return rect.width > 0 && rect.height > 0 && !node.closest('[hidden]')
		})
	}

	function focusControl(node) {
		node.focus({ preventScroll: true })
		node.scrollIntoView({ block: 'nearest', inline: 'nearest' })
	}

	function focusNearestToLast() {
		const controls = visibleControls()
		const index = dpad.center ? nearestTo(dpad.center, controls.map((node) => node.getBoundingClientRect())) : 0
		if (controls[index]) focusControl(controls[index])
	}

	function hasLiveFocus() {
		const current = document.activeElement
		return current && current !== document.body && current.isConnected
	}

	document.addEventListener('focusin', (event) => {
		dpad.element = event.target
		dpad.center = rectCenter(event.target.getBoundingClientRect())
	})

	document.addEventListener('pointerdown', () => {
		dpad.active = false
		keyboardNav = false
	})

	// Capture phase, so the arrow keys move focus before page shortcuts see them.
	document.addEventListener('keydown', (event) => {
		if (!event.metaKey && !event.ctrlKey && !event.altKey) keyboardNav = true
		const direction = DPAD_DIRECTIONS[event.key]
		if (!direction || event.metaKey || event.ctrlKey || event.altKey) return
		if (keepsArrow(event.target, direction)) return
		const previous = document.activeElement
		if (!hasLiveFocus()) {
			focusNearestToLast()
		} else {
			const controls = visibleControls().filter((node) => node !== document.activeElement)
			const index = pickTarget(document.activeElement.getBoundingClientRect(), controls.map((node) => node.getBoundingClientRect()), direction)
			if (index >= 0) focusControl(controls[index])
		}
		// Leave the arrow key alone when focus did not move, so the page can scroll.
		if (document.activeElement === previous) return
		event.preventDefault()
		event.stopImmediatePropagation()
		dpad.active = true
	}, true)

	// Pages rebuild cards after each answer. Put focus back near the same place,
	// for TV remotes and keyboard users alike.
	let pending = false
	new MutationObserver(() => {
		if (!(dpad.active || keyboardNav) || pending || !dpad.element || dpad.element.isConnected) return
		pending = true
		requestAnimationFrame(() => {
			pending = false
			if (!hasLiveFocus()) focusNearestToLast()
		})
	}).observe(document.body, { childList: true, subtree: true })
}
