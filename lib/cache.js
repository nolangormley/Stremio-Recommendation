const fs = require('fs')
const path = require('path')

const CACHE_DIR = process.env.CACHE_DIR || path.join(__dirname, '..', '.cache')

function read(name) {
	const file = path.join(CACHE_DIR, name)
	if (!fs.existsSync(file)) return null
	return JSON.parse(fs.readFileSync(file, 'utf8'))
}

// The data goes to a temporary file that then replaces the old file in one
// step. Thus a crash during the write, or the engine reading at the same
// time, never finds half a file.
function write(name, data) {
	fs.mkdirSync(CACHE_DIR, { recursive: true })
	const file = path.join(CACHE_DIR, name)
	const partial = `${file}.${process.pid}.tmp`
	fs.writeFileSync(partial, JSON.stringify(data, null, 2))
	fs.renameSync(partial, file)
}

module.exports = { read, write, CACHE_DIR }
