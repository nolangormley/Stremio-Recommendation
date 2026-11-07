// Settings that a Stremio install can choose on the addon's /configure page.
// Stremio keeps them in the install URL and sends them with each request.
const HARASSMENT_CHOICES = { "Don't flag": null, Implied: 'implied', 'Sexual assault': 'sexual_assault' }
const DEFAULT_HARASSMENT = "Don't flag"

const MANIFEST_CONFIG = [{
	key: 'harassment',
	type: 'select',
	title: 'Titles with sexual harassment only (Unconsenting Media)',
	options: Object.keys(HARASSMENT_CHOICES),
	default: DEFAULT_HARASSMENT
}]

// The warning options for one request. A missing or unknown value gives the default.
function warningOptions(config) {
	return { harassment: HARASSMENT_CHOICES[config?.harassment] ?? null }
}

module.exports = { MANIFEST_CONFIG, warningOptions }
