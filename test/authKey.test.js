const { test } = require('node:test')
const assert = require('node:assert/strict')
const stremioApi = require('../lib/stremioApi')
const { getAuthKey } = require('../lib/refresh')

test('getAuthKey memoizes the email/password login until it rejects', async () => {
	const realLogin = stremioApi.login
	const saved = { key: process.env.STREMIO_AUTH_KEY, email: process.env.STREMIO_EMAIL, password: process.env.STREMIO_PASSWORD }
	delete process.env.STREMIO_AUTH_KEY
	process.env.STREMIO_EMAIL = 'me@example.com'
	process.env.STREMIO_PASSWORD = 'secret'
	try {
		let attempts = 0
		stremioApi.login = async () => { attempts += 1; throw new Error('bad password') }
		await assert.rejects(getAuthKey(), /bad password/)
		await assert.rejects(getAuthKey(), /bad password/)
		assert.equal(attempts, 2)

		let release
		attempts = 0
		const gate = new Promise((resolve) => { release = resolve })
		stremioApi.login = async () => { attempts += 1; await gate; return 'auth-key' }
		const first = getAuthKey()
		const second = getAuthKey()
		release()
		assert.deepEqual(await Promise.all([first, second]), ['auth-key', 'auth-key'])
		assert.equal(attempts, 1)
		assert.equal(await getAuthKey(), 'auth-key')
		assert.equal(attempts, 1)
	} finally {
		stremioApi.login = realLogin
		for (const [name, value] of [['STREMIO_AUTH_KEY', saved.key], ['STREMIO_EMAIL', saved.email], ['STREMIO_PASSWORD', saved.password]]) {
			if (value === undefined) delete process.env[name]
			else process.env[name] = value
		}
	}
})
