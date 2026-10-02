const fs = require('fs')
const path = require('path')

// Point the cache at a fresh folder inside the test directory. Call this
// before any lib module is required, because cache.js reads CACHE_DIR on load.
function useTempCache() {
	const dir = fs.mkdtempSync(path.join(__dirname, '.tmp-'))
	process.env.CACHE_DIR = dir
	process.on('exit', () => fs.rmSync(dir, { recursive: true, force: true }))
	return dir
}

module.exports = { useTempCache }
