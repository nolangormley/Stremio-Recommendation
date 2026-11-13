const path = require('path')
const { spawn } = require('child_process')
const cache = require('./cache')

const ENGINE_DIR = path.join(__dirname, '..', 'engine')
const LIVE_PORT = Number(process.env.LIVE_ENGINE_PORT) || 7071
const RESTART_DELAY_MS = 5000
// The first request of a group of members builds its scores (about 3 s); this limit catches a hung engine.
const REQUEST_TIMEOUT_MS = 30 * 1000

let child = null
let stopping = false

// Runs `engine serve` as a child process, and restarts it when it exits.
// The child holds the graph in memory (about 2 GB) for the /live page.
function startLiveEngine(log = console.log) {
	child = spawn(
		'uv',
		[
			'--directory', ENGINE_DIR,
			'run', 'engine', 'serve',
			'--port', String(LIVE_PORT),
			'--ratings', path.join(cache.CACHE_DIR, 'ratings.json'),
			'--watched', path.join(cache.CACHE_DIR, 'engine-exclude.json'),
			'--history', path.join(cache.CACHE_DIR, 'engine-history.json'),
			'--format-labels', path.join(cache.CACHE_DIR, 'format-labels.json')
		],
		{ stdio: ['ignore', 'inherit', 'inherit'] }
	)
	child.on('exit', (code, signal) => {
		child = null
		if (stopping) return
		log(`live engine exited (${signal || code}); restarting in ${RESTART_DELAY_MS / 1000} s`)
		setTimeout(() => startLiveEngine(log), RESTART_DELAY_MS).unref()
	})
}

// Stops the child with the server, so it does not keep the port after a restart.
function stopLiveEngine() {
	stopping = true
	child?.kill()
}

async function liveRequest(pathname, body) {
	let res
	try {
		res = await fetch(`http://127.0.0.1:${LIVE_PORT}${pathname}`, {
			...(body === undefined ? {} : { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }),
			signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS)
		})
	} catch (err) {
		if (err.name === 'TimeoutError') throw Object.assign(new Error('The live engine did not answer in time.'), { status: 504 })
		throw Object.assign(new Error('The live engine is starting. Try again in a few seconds.'), { status: 503 })
	}
	const data = await res.json()
	if (!res.ok) throw Object.assign(new Error(data.error || res.statusText), { status: res.status })
	return data
}

module.exports = { startLiveEngine, stopLiveEngine, liveRequest }
