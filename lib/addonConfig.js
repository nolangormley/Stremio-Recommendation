const { CATEGORIES, SOURCES, DEFAULT_SETTINGS } = require('./warningSettings')

// Settings that a Stremio install can choose on the addon's /configure page:
// whether each warning source is used, and the level of each warning category.
// Stremio keeps them in the install URL and sends them with each request.
const USE = 'Use'
const IGNORE = 'Ignore'
const LEVEL_CHOICES = { Rape: 'rape', 'Sexual assault': 'sexual_assault', Implied: 'implied', 'No warning': null }
const choiceOf = (level) => Object.keys(LEVEL_CHOICES).find((choice) => LEVEL_CHOICES[choice] === level)

const MANIFEST_CONFIG = [
	...SOURCES.map(({ key, title }) => ({ key: `use_${key}`, type: 'select', title: `Use ${title}`, options: [USE, IGNORE], default: USE })),
	...CATEGORIES.map(({ key, title, level }) => ({ key, type: 'select', title, options: Object.keys(LEVEL_CHOICES), default: choiceOf(level) }))
]

// The warning settings (warningSettings.js) for one request. A missing or unknown value gives the default.
function warningSettings(config) {
	const choose = (key, fallback, choices) => (Object.hasOwn(choices, config?.[key]) ? choices[config[key]] : fallback)
	return {
		levels: Object.fromEntries(CATEGORIES.map(({ key }) => [key, choose(key, DEFAULT_SETTINGS.levels[key], LEVEL_CHOICES)])),
		sources: Object.fromEntries(SOURCES.map(({ key }) => [key, choose(`use_${key}`, true, { [USE]: true, [IGNORE]: false })]))
	}
}

module.exports = { MANIFEST_CONFIG, warningSettings }
