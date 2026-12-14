const { test } = require('node:test')
const assert = require('node:assert/strict')
const { shortcutBlocked } = require('../public/keys')

const target = (selector) => ({ closest: (query) => (selector ? query.split(',').some((part) => part.trim() === selector) : null) })
const noDialog = { querySelector: () => null }
const openDialog = { querySelector: (query) => (query === 'dialog[open]' ? {} : null) }

test('shortcutBlocked allows a normal key press outside fields and dialogs', () => {
	assert.equal(shortcutBlocked({ repeat: false, target: target(null) }, noDialog), false)
})

test('shortcutBlocked ignores keys in inputs, selects and editable fields', () => {
	for (const selector of ['input', 'textarea', 'select', '[contenteditable]']) {
		assert.equal(shortcutBlocked({ repeat: false, target: target(selector) }, noDialog), true)
	}
})

test('shortcutBlocked ignores keys while a dialog is open and repeat presses', () => {
	assert.equal(shortcutBlocked({ repeat: false, target: target(null) }, openDialog), true)
	assert.equal(shortcutBlocked({ repeat: true, target: target(null) }, noDialog), true)
})
