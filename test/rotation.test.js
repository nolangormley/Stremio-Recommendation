const { test } = require('node:test')
const assert = require('node:assert/strict')
const { rotateDaily, pickDaily, dayKey } = require('../lib/rotation')

const ranked = Array.from({ length: 50 }, (_, rank) => rank)
const firstScreen = (order) => order.slice(0, 10)

test('rotateDaily keeps every item and is stable within a day', () => {
	const morning = rotateDaily(ranked, 'row', new Date(2026, 10, 1, 9))
	const evening = rotateDaily(ranked, 'row', new Date(2026, 10, 1, 23))
	assert.deepEqual([...morning].sort((left, right) => left - right), ranked)
	assert.deepEqual(morning, evening)
})

test('rotateDaily changes the first screen from day to day', () => {
	const today = firstScreen(rotateDaily(ranked, 'row', new Date(2026, 10, 1, 12)))
	const tomorrow = firstScreen(rotateDaily(ranked, 'row', new Date(2026, 10, 2, 12)))
	assert.notDeepEqual(today, tomorrow)
	assert.notDeepEqual(firstScreen(rotateDaily(ranked, 'other row', new Date(2026, 10, 1, 12))), today)
})

test('rotateDaily favors the top of the ranking', () => {
	let fromTop = 0
	let fromBottom = 0
	for (let day = 1; day <= 60; day += 1) {
		const screen = firstScreen(rotateDaily(ranked, 'row', new Date(2026, 0, day, 12)))
		fromTop += screen.filter((rank) => rank < 10).length
		fromBottom += screen.filter((rank) => rank >= 25).length
	}
	assert.ok(fromTop > 60 * 5, `top-10 titles on the first screen: ${fromTop}`)
	assert.ok(fromBottom < 60 * 1.5, `rank 25+ titles on the first screen: ${fromBottom}`)
})

test('the day starts at 04:00 local time', () => {
	assert.equal(dayKey(new Date(2026, 10, 2, 3, 59)), '2026-11-01')
	assert.equal(dayKey(new Date(2026, 10, 2, 4, 0)), '2026-11-02')
})

test('pickDaily is stable within a day and shows every item before one comes back', () => {
	const items = ['a', 'b', 'c', 'd', 'e']
	assert.equal(pickDaily(items, 'row', new Date(2026, 10, 1, 9)), pickDaily(items, 'row', new Date(2026, 10, 1, 23)))
	const week = Array.from({ length: items.length }, (_, day) => pickDaily(items, 'row', new Date(2026, 10, 1 + day, 12)))
	assert.deepEqual([...week].sort(), items)
	assert.equal(pickDaily([], 'row'), undefined)
})
