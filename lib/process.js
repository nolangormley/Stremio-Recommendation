// Runs a child process in its own process group, so that a timeout or stop can
// also end the processes it started (for example `uv` and its Python child).
const { spawn } = require('child_process')

const KILL_GRACE_MS = 2000

function killProcessGroup(proc, signal) {
	if (!proc?.pid) return
	try {
		process.kill(-proc.pid, signal)
	} catch {
		try {
			proc.kill(signal)
		} catch {
			// The process already exited.
		}
	}
}

// Promise form of execFile, with process-group kill on timeout.
function execFileGroup(command, args, options = {}) {
	return new Promise((resolve, reject) => {
		const proc = spawn(command, args, {
			cwd: options.cwd,
			env: options.env,
			stdio: ['ignore', 'pipe', 'pipe'],
			detached: process.platform !== 'win32'
		})
		let stdout = ''
		let stderr = ''
		let settled = false
		let timedOut = false
		let timer = null
		let killTimer = null

		const clearTimers = () => {
			if (timer) clearTimeout(timer)
			if (killTimer) clearTimeout(killTimer)
			timer = null
			killTimer = null
		}
		const finish = (callback, value) => {
			if (settled) return
			settled = true
			clearTimers()
			callback(value)
		}

		proc.stdout.setEncoding('utf8')
		proc.stderr.setEncoding('utf8')
		proc.stdout.on('data', (chunk) => { stdout += chunk })
		proc.stderr.on('data', (chunk) => { stderr += chunk })

		if (options.timeout > 0) {
			timer = setTimeout(() => {
				timedOut = true
				killProcessGroup(proc, 'SIGTERM')
				killTimer = setTimeout(() => killProcessGroup(proc, 'SIGKILL'), options.killGraceMs || KILL_GRACE_MS)
			}, options.timeout)
		}

		proc.on('error', (err) => {
			finish(reject, Object.assign(err, { stdout, stderr }))
		})
		proc.on('close', (code, signal) => {
			if (timedOut) {
				return finish(reject, Object.assign(new Error(`${command} timed out after ${options.timeout} ms`), {
					code: 'ETIMEDOUT', killed: true, signal, stdout, stderr
				}))
			}
			if (code === 0) return finish(resolve, { stdout, stderr })
			return finish(reject, Object.assign(new Error(`${command} exited with ${signal || code}`), {
				code: code ?? signal, signal, stdout, stderr
			}))
		})
	})
}

module.exports = { execFileGroup, killProcessGroup }
