const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const path = require('path')
const sharp = require('sharp')
const { useTempCache } = require('./tempCache')

const cacheDir = useTempCache()
const poster = require('../lib/poster')

const rape = { topic: 'sexual assault', level: 'rape', source: '11 of 12 DDD voters' }
const implied = { topic: 'sexual assault', level: 'implied', source: '4 of 4 DDD voters' }

function inRequest(host, callback) {
	let result
	poster.trackOrigin({ protocol: 'http', get: () => host }, {}, () => {
		result = callback()
	})
	return result
}

test('posterUrl serves flagged titles through the request host, with the most severe level', () => {
	assert.equal(inRequest('192.168.1.162:7070', () => poster.posterUrl('tt1', [implied, rape])), 'http://192.168.1.162:7070/poster/rape/tt1.jpg')
	assert.equal(inRequest('localhost:7070', () => poster.posterUrl('tt1', [])), 'https://images.metahub.space/poster/medium/tt1/img')
	assert.equal(poster.posterUrl('tt1', [rape]), 'https://images.metahub.space/poster/medium/tt1/img')
})

test('renderPoster draws the emblem on the poster once and caches the result', async () => {
	const source = await sharp({ create: { width: 500, height: 750, channels: 3, background: '#204060' } }).jpeg().toBuffer()
	const requests = []
	const fakeFetch = async (url) => {
		requests.push(url)
		return { ok: true, arrayBuffer: async () => source }
	}
	const first = await poster.renderPoster('implied', 'tt7', fakeFetch)
	const second = await poster.renderPoster('implied', 'tt7', fakeFetch)
	assert.deepEqual(requests, ['https://images.metahub.space/poster/medium/tt7/img'])
	assert.ok(first.equals(second))
	assert.ok(fs.existsSync(path.join(cacheDir, 'posters', 'implied-tt7.jpg')))

	const { width, height } = await sharp(first).metadata()
	assert.deepEqual([width, height], [500, 750])
	// The emblem (yellow) is in the top left corner; the bottom keeps the poster color.
	const pixel = async (left, top) => [...(await sharp(first).extract({ left, top, width: 1, height: 1 }).raw().toBuffer())]
	const [red, green, blue] = await pixel(56, 36)
	assert.ok(red > 200 && green > 150 && blue < 120, `emblem pixel ${red},${green},${blue}`)
	const [, , bottomBlue] = await pixel(250, 700)
	assert.ok(bottomBlue > 80)
})

test('concurrent renderPoster calls for one title share one fetch', async () => {
	const source = await sharp({ create: { width: 500, height: 750, channels: 3, background: '#204060' } }).jpeg().toBuffer()
	let requests = 0
	let release
	const gate = new Promise((resolve) => { release = resolve })
	const fakeFetch = async () => {
		requests += 1
		await gate
		return { ok: true, arrayBuffer: async () => source }
	}
	const first = poster.renderPoster('rape', 'tt9', fakeFetch)
	const second = poster.renderPoster('rape', 'tt9', fakeFetch)
	release()
	const [one, two] = await Promise.all([first, second])
	assert.equal(requests, 1)
	assert.ok(one.equals(two))
})

test('renderPoster fails when metahub has no poster', async () => {
	await assert.rejects(poster.renderPoster('rape', 'tt8', async () => ({ ok: false, status: 404 })), /HTTP 404/)
})

test('posterHandler rejects unknown levels and ids', () => {
	for (const params of [{ level: 'gore', id: 'tt1' }, { level: 'rape', id: '../x' }]) {
		let status
		poster.posterHandler({ params }, { status: (code) => ({ end: () => { status = code } }) })
		assert.equal(status, 404)
	}
})
