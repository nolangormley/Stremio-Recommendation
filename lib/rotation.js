// Daily rotation of a ranked list, so that a Stremio row does not show the
// same first screen every day. Each item gets the key -rank / ROTATION_TEMPERATURE
// plus Gumbel noise from a generator seeded by the row and the day, and the
// list is sorted by that key (a Plackett-Luce sample). With 8, about half of
// the first 10 titles change from one day to the next, and titles below
// rank 25 seldom reach the first screen.
const ROTATION_TEMPERATURE = Number(process.env.ROTATION_TEMPERATURE) || 8
// The day changes at 04:00 local time, so a row does not change during an evening.
const DAY_START_HOURS = 4

function dayKey(now) {
	const shifted = new Date(now.getTime() - DAY_START_HOURS * 60 * 60 * 1000)
	const month = String(shifted.getMonth() + 1).padStart(2, '0')
	const day = String(shifted.getDate()).padStart(2, '0')
	return `${shifted.getFullYear()}-${month}-${day}`
}

// FNV-1a, 32 bit.
function hashString(text) {
	let hash = 0x811c9dc5
	for (const char of text) {
		hash ^= char.codePointAt(0)
		hash = Math.imul(hash, 0x01000193)
	}
	return hash >>> 0
}

// mulberry32: a small seeded generator of numbers in (0, 1).
function seededRandom(seed) {
	let state = seed
	return () => {
		state = (state + 0x6d2b79f5) | 0
		let mixed = Math.imul(state ^ (state >>> 15), 1 | state)
		mixed = (mixed + Math.imul(mixed ^ (mixed >>> 7), 61 | mixed)) ^ mixed
		return (((mixed ^ (mixed >>> 14)) >>> 0) + 0.5) / 4294967297
	}
}

function rotateDaily(items, rowKey, now = new Date(), temperature = ROTATION_TEMPERATURE) {
	const random = seededRandom(hashString(`${rowKey}:${dayKey(now)}`))
	return items
		.map((item, rank) => ({ item, key: -rank / temperature - Math.log(-Math.log(random())) }))
		.sort((left, right) => right.key - left.key)
		.map(({ item }) => item)
}

// One item per day. Each row gets a fixed shuffled order of the items, and the
// days walk through it, so an item comes back only after all others were shown.
function pickDaily(items, rowKey, now = new Date()) {
	if (!items.length) return undefined
	const random = seededRandom(hashString(rowKey))
	const order = items.map((item) => ({ item, key: random() })).sort((left, right) => left.key - right.key)
	const dayNumber = Math.round(Date.parse(`${dayKey(now)}T00:00:00Z`) / (24 * 60 * 60 * 1000))
	return order[dayNumber % order.length].item
}

module.exports = { rotateDaily, pickDaily, dayKey }
