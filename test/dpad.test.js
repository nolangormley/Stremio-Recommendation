const { test } = require('node:test')
const assert = require('node:assert/strict')
const { pickTarget, nearestTo, keepsArrow } = require('../public/dpad')

const control = (kind) => ({
	matches: (query) => (kind === 'input' && query.startsWith('textarea, input'))
		|| (kind === 'select' && query.startsWith('select,'))
})

const box = (left, top, width = 40, height = 40) => ({ left, top, width, height, right: left + width, bottom: top + height })

// The Quick-fire rating scale: 5 columns, 2 rows, then 2 action buttons below.
const scale = [...Array(10).keys()].map((index) => box((index % 5) * 50, Math.floor(index / 5) * 50))
const actions = [box(0, 110, 115, 40), box(125, 110, 115, 40)]

test('moves within a grid row and column', () => {
	assert.equal(pickTarget(scale[2], scale, 'right'), 3)
	assert.equal(pickTarget(scale[2], scale, 'left'), 1)
	assert.equal(pickTarget(scale[2], scale, 'down'), 7)
	assert.equal(pickTarget(scale[7], scale, 'up'), 2)
})

test('returns -1 at an edge', () => {
	assert.equal(pickTarget(scale[4], scale, 'right'), -1)
	assert.equal(pickTarget(scale[0], scale, 'up'), -1)
})

test('does not wrap to the next row', () => {
	assert.equal(pickTarget(scale[9], scale, 'right'), -1)
	assert.equal(pickTarget(scale[5], scale, 'left'), -1)
})

test('goes down to the action button under the focused column', () => {
	const all = [...scale, ...actions]
	assert.equal(pickTarget(scale[5], all, 'down'), 10)
	assert.equal(pickTarget(scale[9], all, 'down'), 11)
	assert.equal(pickTarget(actions[1], all, 'up'), 8)
})

test('prefers an overlapping control over a nearer one off to the side', () => {
	const from = box(0, 0, 100, 40)
	const below = box(0, 200, 100, 40)
	const diagonal = box(150, 60, 100, 40)
	assert.equal(pickTarget(from, [diagonal, below], 'down'), 1)
})

test('nearestTo finds the control at the same place after a re-render', () => {
	assert.equal(nearestTo({ x: 120, y: 70 }, scale), 7)
	assert.equal(nearestTo({ x: 0, y: 0 }, []), -1)
})

test('keepsArrow leaves text field case movement and select value changes to the browser', () => {
	assert.equal(keepsArrow(control('input'), 'left'), true)
	assert.equal(keepsArrow(control('input'), 'right'), true)
	assert.equal(keepsArrow(control('input'), 'up'), false)
	assert.equal(keepsArrow(control('select'), 'up'), true)
	assert.equal(keepsArrow(control('select'), 'down'), true)
	assert.equal(keepsArrow(control('select'), 'left'), false)
	assert.equal(keepsArrow(control('none'), 'down'), false)
})
