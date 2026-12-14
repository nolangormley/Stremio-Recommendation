const { test } = require('node:test')
const assert = require('node:assert/strict')
const { COMMON_GENRES, visibleGenres } = require('../public/genres')
const GENRE_OPTIONS = require('../engine/src/engine/genre_options.json')

const ALL = ['Action', 'Biography', 'Comedy', 'Drama', 'Film-Noir', 'Short', 'Thriller']

test('the manifest genre options start with the common genres', () => {
	assert.deepEqual(GENRE_OPTIONS.slice(0, COMMON_GENRES.length), COMMON_GENRES)
	assert.equal(new Set(GENRE_OPTIONS).size, GENRE_OPTIONS.length)
	assert.ok(GENRE_OPTIONS.every((genre) => typeof genre === 'string' && genre))
})

test('collapsed, only the common genres show, in the common order', () => {
	const { shown, hidden, hasMore } = visibleGenres(ALL, new Set(), false)
	assert.deepEqual(shown, ['Comedy', 'Drama', 'Thriller', 'Action'])
	assert.equal(hidden, 3)
	assert.equal(hasMore, true)
})

test('expanded, the rare genres follow the common ones', () => {
	const { shown, hidden } = visibleGenres(ALL, new Set(), true)
	assert.deepEqual(shown, ['Comedy', 'Drama', 'Thriller', 'Action', 'Biography', 'Film-Noir', 'Short'])
	assert.equal(hidden, 0)
})

test('a selected rare genre stays visible when collapsed', () => {
	const { shown, hidden } = visibleGenres(ALL, new Set(['Short']), false)
	assert.deepEqual(shown, ['Comedy', 'Drama', 'Thriller', 'Action', 'Short'])
	assert.equal(hidden, 2)
})

test('no toggle when every genre is common', () => {
	assert.equal(visibleGenres(COMMON_GENRES.slice(0, 3), new Set(), false).hasMore, false)
})
