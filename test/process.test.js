const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const path = require('path')
const { execFileGroup } = require('../lib/process')

test('execFileGroup collects stdout and stderr', async () => {
	const result = await execFileGroup(process.execPath, ['-e', 'console.log("out"); console.error("err")'])
	assert.equal(result.stdout.trim(), 'out')
	assert.equal(result.stderr.trim(), 'err')
})

test('execFileGroup rejects a failed command with its exit code and output', async () => {
	await assert.rejects(
		execFileGroup(process.execPath, ['-e', 'console.error("bad"); process.exit(3)']),
		(err) => err.code === 3 && err.stderr.includes('bad')
	)
})

test('execFileGroup rejects a missing command', async () => {
	await assert.rejects(execFileGroup('definitely-no-such-command-xyz', []), (err) => err.code === 'ENOENT')
})

test('execFileGroup stops the process and rejects on timeout', async () => {
	const started = Date.now()
	await assert.rejects(
		execFileGroup(process.execPath, ['-e', 'setTimeout(() => {}, 30000)'], { timeout: 100 }),
		(err) => err.code === 'ETIMEDOUT' && err.killed
	)
	assert.ok(Date.now() - started < 5000)
})

test('execFileGroup timeout ends child processes in the same group', async () => {
	const dir = fs.mkdtempSync(path.join(__dirname, '.tmp-process-'))
	const pidFile = path.join(dir, 'pid')
	try {
		const command = `sleep 30 & echo $! > ${JSON.stringify(pidFile)}; wait`
		await assert.rejects(execFileGroup('sh', ['-c', command], { timeout: 500 }), (err) => err.code === 'ETIMEDOUT')
		const pid = Number(fs.readFileSync(pidFile, 'utf8').trim())
		let alive = true
		for (let attempt = 0; attempt < 20 && alive; attempt++) {
			try {
				process.kill(pid, 0)
				await new Promise((resolve) => setTimeout(resolve, 50))
			} catch {
				alive = false
			}
		}
		assert.equal(alive, false)
	} finally {
		fs.rmSync(dir, { recursive: true, force: true })
	}
})
