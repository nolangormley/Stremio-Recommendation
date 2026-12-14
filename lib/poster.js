const fs = require('fs')
const path = require('path')
const { AsyncLocalStorage } = require('async_hooks')
const sharp = require('sharp')
const cache = require('./cache')
const { isImdbId } = require('./ids')
const { EMBLEMS, emblemSvg } = require('../public/emblems')

// Stremio shows a catalog poster on every tile, so a flagged title gets its
// poster through this server, with the warning emblem drawn in the top left
// corner (as RPDB does with ratings). Each poster is made once and kept in
// .cache/posters. The level is part of the URL, so a new level is a new image
// for the Stremio clients too.
const DIR = path.join(cache.CACHE_DIR, 'posters')
// Most severe first: a title with several warnings shows the first.
const LEVELS = Object.keys(EMBLEMS)
const BADGE_TEXT = { rape: 'RAPE', sexual_assault: 'SEXUAL ASSAULT', implied: 'IMPLIED' }
// The overlay is drawn for a 500 px wide poster (metahub "medium") and scaled to the real width.
const DESIGN_WIDTH = 500
const FETCH_TIMEOUT_MS = 15 * 1000

const metahubPoster = (id) => `https://images.metahub.space/poster/medium/${id}/img`
const requestOrigin = new AsyncLocalStorage()

// Express middleware: keeps the origin that the client used (for example
// http://192.168.1.162:7070) for the catalog request, so poster URLs point to
// an address that the client can reach.
function trackOrigin(req, res, next) {
	requestOrigin.run(`${req.protocol}://${req.get('host')}`, next)
}

function mostSevere(warnings) {
	return LEVELS.find((level) => warnings.some((warning) => warning.level === level)) || null
}

// The emblem poster for a flagged title during a request, else the metahub poster.
function posterUrl(id, warnings) {
	const origin = requestOrigin.getStore()
	const level = mostSevere(warnings)
	return origin && level ? `${origin}/poster/${level}/${id}.jpg` : metahubPoster(id)
}

function overlaySvg(level, width) {
	const scale = width / DESIGN_WIDTH
	const text = BADGE_TEXT[level]
	const emblem = 64
	const fontSize = 34
	// Bold sans capitals are about 0.68 em wide.
	const pillWidth = 16 + emblem + 12 + Math.ceil(text.length * fontSize * 0.68) + 20
	const pillHeight = emblem + 16
	const inner = emblemSvg(level, emblem).replace('<svg ', `<svg x="24" y="20" `)
	return `<svg xmlns="http://www.w3.org/2000/svg" width="${Math.ceil((pillWidth + 32) * scale)}" height="${Math.ceil((pillHeight + 32) * scale)}">
		<g transform="scale(${scale})">
			<rect x="16" y="12" rx="${pillHeight / 2}" width="${pillWidth}" height="${pillHeight}" fill="rgb(12 12 16 / 0.82)" stroke="rgb(255 255 255 / 0.35)" stroke-width="2"/>
			${inner}
			<text x="${24 + emblem + 12}" y="${12 + pillHeight / 2}" dominant-baseline="central" font-family="Helvetica Neue, Helvetica, Arial, sans-serif"
				font-size="${fontSize}" font-weight="700" fill="#fff" letter-spacing="1">${text}</text>
		</g>
	</svg>`
}

const inFlight = new Map()
let tempCounter = 0

async function renderPosterFile(file, level, id, fetchImpl) {
	const res = await fetchImpl(metahubPoster(id), { signal: AbortSignal.timeout(FETCH_TIMEOUT_MS) })
	if (!res.ok) throw new Error(`metahub poster: HTTP ${res.status}`)
	const image = sharp(Buffer.from(await res.arrayBuffer()))
	const { width } = await image.metadata()
	const jpeg = await image.composite([{ input: Buffer.from(overlaySvg(level, width)), top: 0, left: 0 }]).jpeg({ quality: 85 }).toBuffer()
	fs.mkdirSync(DIR, { recursive: true })
	const partial = `${file}.${process.pid}.${++tempCounter}.tmp`
	fs.writeFileSync(partial, jpeg)
	fs.renameSync(partial, file)
	return jpeg
}

async function renderPoster(level, id, fetchImpl = fetch) {
	const file = path.join(DIR, `${level}-${id}.jpg`)
	if (fs.existsSync(file)) return fs.readFileSync(file)
	const key = `${level}-${id}`
	if (inFlight.has(key)) return inFlight.get(key)
	const run = renderPosterFile(file, level, id, fetchImpl).finally(() => inFlight.delete(key))
	inFlight.set(key, run)
	return run
}

// GET /poster/:level/:id.jpg
function posterHandler(req, res) {
	const { level, id } = req.params
	if (!LEVELS.includes(level) || !isImdbId(id)) return res.status(404).end()
	renderPoster(level, id)
		.then((jpeg) => res.type('jpeg').set('Cache-Control', 'public, max-age=604800').send(jpeg))
		.catch((err) => {
			console.error(`poster ${level}/${id} failed:`, err.message)
			res.status(502).end()
		})
}

module.exports = { trackOrigin, posterUrl, renderPoster, posterHandler, overlaySvg, metahubPoster }
