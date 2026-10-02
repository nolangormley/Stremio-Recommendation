const fs = require('fs')
const path = require('path')

const CACHE_DIR = process.env.CACHE_DIR || path.join(__dirname, '..', '.cache')

function read(name) {
	const file = path.join(CACHE_DIR, name)
	if (!fs.existsSync(file)) return null
	return JSON.parse(fs.readFileSync(file, 'utf8'))
}

function write(name, data) {
	fs.mkdirSync(CACHE_DIR, { recursive: true })
	fs.writeFileSync(path.join(CACHE_DIR, name), JSON.stringify(data, null, 2))
}

module.exports = { read, write, CACHE_DIR }
