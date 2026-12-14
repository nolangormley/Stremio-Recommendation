// Shared guard for the rating page keyboard shortcuts. A shortcut must not
// run while the user types in a field or while a dialog is open, and a held key
// must not repeat a rating action.
function shortcutBlocked(event, root = typeof document !== 'undefined' ? document : null) {
	if (event.repeat) return true
	const target = event.target
	if (target?.closest?.('input, textarea, select, [contenteditable]')) return true
	if (root?.querySelector('dialog[open]')) return true
	return false
}

if (typeof module !== 'undefined') {
	module.exports = { shortcutBlocked }
}
