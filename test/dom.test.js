const { test } = require('node:test')
const assert = require('node:assert/strict')
const dom = require('../public/dom')

function response({ ok = true, status = 200, statusText = 'OK', body = '' }) {
	return { ok, status, statusText, text: async () => body }
}

test('readJsonResponse parses JSON and reports non-JSON failures clearly', async () => {
	assert.deepEqual(await dom.readJsonResponse(response({ body: '{"a":1}' })), { a: 1 })
	assert.deepEqual(await dom.readJsonResponse(response({ body: '' })), {})
	await assert.rejects(dom.readJsonResponse(response({ ok: false, status: 502, statusText: 'Bad Gateway', body: 'not json' }), 'Upstream'),
		(err) => err.status === 502 && /Upstream failed: 502/.test(err.message))
	await assert.rejects(dom.readJsonResponse(response({ ok: false, status: 400, body: '{"error":"bad input"}' })), /bad input/)
	await assert.rejects(dom.readJsonResponse(response({ body: 'not json' })), /invalid response/)
})

test('loadSaved and saveSaved keep strings and JSON values, and survive storage errors', () => {
	const store = new Map()
	const storage = { getItem: (key) => store.get(key) ?? null, setItem: (key, value) => store.set(key, value) }
	dom.saveSaved('plain', 'alex', { storage })
	assert.equal(dom.loadSaved('plain', null, { parse: false, storage }), 'alex')
	dom.saveSaved('obj', { a: 1 }, { storage })
	assert.deepEqual(dom.loadSaved('obj', {}, { storage }), { a: 1 })
	assert.deepEqual(dom.loadSaved('missing', { fallback: true }, { storage }), { fallback: true })
	const broken = { getItem: () => '{oops', setItem: () => { throw new Error('quota') } }
	assert.equal(dom.loadSaved('broken', 'fallback', { parse: true, storage: broken }), 'fallback')
	dom.saveSaved('x', 'y', { storage: broken })
})

test('setStatusContent separates the message from the action button and hides when empty', () => {
	const classes = new Set()
	const buttons = []
	const bar = {
		classList: { toggle: (name, active) => active ? classes.add(name) : classes.delete(name) },
		querySelectorAll: () => buttons.slice(),
		append: (node) => { node.remove = () => { const index = buttons.indexOf(node); if (index >= 0) buttons.splice(index, 1) }; buttons.push(node) },
		hidden: false
	}
	const text = { textContent: '' }
	dom.setStatusContent(bar, text, 'Saved', { error: true })
	assert.equal(text.textContent, 'Saved')
	assert.ok(classes.has('error'))
	assert.deepEqual(buttons, [])
	assert.equal(bar.hidden, false)
	let clicked = false
	globalThis.document = { createElement: () => ({}) }
	const undo = dom.setStatusContent(bar, text, 'Saved', { undo: () => { clicked = true } })
	delete globalThis.document
	undo.onclick()
	assert.equal(clicked, true)
	assert.equal(buttons.length, 1)
	dom.setStatusContent(bar, text, '')
	assert.equal(bar.hidden, true)
	assert.deepEqual(buttons, [])
})
