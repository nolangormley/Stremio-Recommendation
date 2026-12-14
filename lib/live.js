const { spawn } = require('child_process')
const { killProcessGroup } = require('./process')
const { FILES, engineArgs, cachePath } = require('./constants')
const { readJson } = require('./http')

const LIVE_PORT = Number(process.env.LIVE_ENGINE_PORT) || 7071
const RESTART_DELAY_MS = 5000
const MAX_RESTART_DELAY_MS = 5 * 60 * 1000
const STABLE_RUN_MS = 60 * 1000
const STOP_GRACE_MS = 5000
// The first request of a group of members builds its scores (about 3 s); this limit catches a hung engine.
const REQUEST_TIMEOUT_MS = 30 * 1000

let child = null
let stopping = false
let restartTimer = null
let restarts = 0
let startedAt = 0

// The child has its own process group, so launchd does not stop it with the server.
// If the server exits without a signal handler (for example, after a crash), stop the child here.
process.on('exit', () => {
	if (child) killProcessGroup(child, 'SIGTERM')
})

function nextRestartDelay(count) {
	return Math.min(RESTART_DELAY_MS * 2 ** Math.min(count, 10), MAX_RESTART_DELAY_MS)
}

function scheduleRestart(log, reason) {
	if (stopping || restartTimer) return
	if (Date.now() - startedAt >= STABLE_RUN_MS) restarts = 0
	const delay = nextRestartDelay(restarts)
	restarts += 1
	log(`live engine ${reason}; restarting in ${Math.ceil(delay / 1000)} s`)
	restartTimer = setTimeout(() => {
		restartTimer = null
		startLiveEngine(log)
	}, delay)
	restartTimer.unref()
}

// Runs `engine serve` as a child process, and restarts it when it exits.
// The child holds the graph in memory (about 2 GB) for the /live page.
function startLiveEngine(log = console.log) {
	stopping = false
	const proc = spawn(
		'uv',
		engineArgs(
			'serve',
			'--port', String(LIVE_PORT),
			'--ratings', cachePath(FILES.RATINGS),
			'--watched', cachePath(FILES.EXCLUDE),
			'--history', cachePath(FILES.HISTORY),
			'--format-labels', cachePath(FILES.FORMAT_LABELS)
		),
		{ stdio: ['ignore', 'inherit', 'inherit'], detached: process.platform !== 'win32' }
	)
	child = proc
	startedAt = Date.now()
	let gone = false
	const onGone = (reason) => {
		if (gone) return
		gone = true
		if (child === proc) child = null
		if (stopping) return
		scheduleRestart(log, reason)
	}
	proc.once('exit', (code, signal) => onGone(`exited (${signal || code})`))
	proc.once('error', (err) => onGone(`failed to start: ${err.message}`))
}

// Stops the child process group with the server, so it does not keep the port after a restart.
function stopLiveEngine() {
	stopping = true
	if (restartTimer) {
		clearTimeout(restartTimer)
		restartTimer = null
	}
	const proc = child
	if (!proc || proc.exitCode !== null || proc.signalCode !== null) return Promise.resolve()
	return new Promise((resolve) => {
		let done = false
		let killTimer = null
		const finish = () => {
			if (done) return
			done = true
			if (killTimer) clearTimeout(killTimer)
			resolve()
		}
		proc.once('exit', finish)
		proc.once('close', finish)
		proc.once('error', finish)
		killProcessGroup(proc, 'SIGTERM')
		killTimer = setTimeout(() => {
			killProcessGroup(proc, 'SIGKILL')
			finish()
		}, STOP_GRACE_MS)
	})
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
	try {
		return await readJson(res, 'The live engine request')
	} catch (err) {
		if (err.status) throw err
		throw Object.assign(new Error(err.message || 'The live engine returned an invalid response.'), { status: 502 })
	}
}

module.exports = { startLiveEngine, stopLiveEngine, liveRequest, nextRestartDelay }
