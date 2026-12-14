const { test, before, after } = require('node:test')
const assert = require('node:assert/strict')
const http = require('http')

let server
before(async () => {
	server = http.createServer((req, res) => {
		let body = ''
		req.on('data', (chunk) => { body += chunk })
		req.on('end', () => {
			const status = req.url === '/recommend' && JSON.parse(body).members.length ? 200 : 400
			res.writeHead(status, { 'content-type': 'application/json' })
			res.end(JSON.stringify(status === 200 ? { picks: [{ id: 'tt1' }] } : { error: 'members must be a non-empty list' }))
		})
	})
	await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve))
	process.env.LIVE_ENGINE_PORT = String(server.address().port)
})
after(() => server.close())

test('liveRequest returns the engine response', async () => {
	const { liveRequest } = require('../lib/live')
	assert.deepEqual(await liveRequest('/recommend', { members: ['alex'] }), { picks: [{ id: 'tt1' }] })
})

test('liveRequest passes engine errors on with their status', async () => {
	const { liveRequest } = require('../lib/live')
	await assert.rejects(liveRequest('/recommend', { members: [] }), (err) => err.status === 400 && /non-empty/.test(err.message))
})

test('liveRequest reports a missing engine as starting (503)', async () => {
	const { liveRequest } = require('../lib/live')
	const port = process.env.LIVE_ENGINE_PORT
	server.close()
	await assert.rejects(liveRequest('/options'), (err) => err.status === 503 && /starting/.test(err.message))
	process.env.LIVE_ENGINE_PORT = port
})

test('the restart delay backs off and has a cap', () => {
	const { nextRestartDelay } = require('../lib/live')
	assert.equal(nextRestartDelay(0), 5000)
	assert.equal(nextRestartDelay(1), 10000)
	assert.equal(nextRestartDelay(2), 20000)
	assert.equal(nextRestartDelay(50), 5 * 60 * 1000)
})
