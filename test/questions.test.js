const { test, beforeEach } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const path = require('path')
const { useTempCache } = require('./tempCache')

const cacheDir = useTempCache()
const { QUESTIONS_FILE, openQuestions, parseAnswer, answerQuestion } = require('../lib/questions')

const stored = () => JSON.parse(fs.readFileSync(path.join(cacheDir, QUESTIONS_FILE), 'utf8'))

beforeEach(() => {
	fs.writeFileSync(path.join(cacheDir, QUESTIONS_FILE), JSON.stringify([
		{ id: 'q-1', status: 'open', asked_at: '2026-10-28T20:00:00-04:00', question: 'Which?', context: 'Why.', options: ['A', 'B'] },
		{ id: 'q-2', status: 'answered', question: 'Old?', options: ['C'], answer: 'C' },
		{ id: 'q-3', status: 'open', question: 'Free text only?' }
	]))
})

test('a missing file has no questions', () => {
	fs.rmSync(path.join(cacheDir, QUESTIONS_FILE))
	assert.deepEqual(openQuestions(), [])
})

test('only open questions are listed, with the fields the card needs', () => {
	assert.deepEqual(openQuestions(), [
		{ id: 'q-1', question: 'Which?', context: 'Why.', options: ['A', 'B'] },
		{ id: 'q-3', question: 'Free text only?', context: undefined, options: [] }
	])
})

test('an answer needs an option or a text of limited length', () => {
	assert.match(parseAnswer({}).error, /option or a text/)
	assert.match(parseAnswer({ text: '   ' }).error, /option or a text/)
	assert.match(parseAnswer({ text: 'x'.repeat(501) }).error, /at most 500/)
	assert.deepEqual(parseAnswer({ option: 'A', text: ' more ' }).answer, { option: 'A', text: 'more' })
})

test('answering stores the answer and closes the question for the card', () => {
	const { question } = answerQuestion('q-1', { option: 'A', text: 'and also this' }, 'alex')
	assert.equal(question.status, 'answered')
	assert.equal(question.answer, 'A — and also this')
	assert.equal(question.answered_by, 'alex')

	const saved = stored().find((entry) => entry.id === 'q-1')
	assert.equal(saved.answer_option, 'A')
	assert.equal(saved.asked_at, '2026-10-28T20:00:00-04:00')
	assert.deepEqual(openQuestions().map((entry) => entry.id), ['q-3'])
})

test('an unknown option, an unknown id, or a closed question is refused', () => {
	assert.deepEqual(answerQuestion('q-1', { option: 'Z', text: '' }), { error: 'unknown option: Z', status: 400 })
	assert.equal(answerQuestion('q-9', { option: null, text: 'hi' }).status, 404)
	assert.equal(answerQuestion('q-2', { option: 'C', text: '' }).status, 404)
	assert.equal(stored().find((entry) => entry.id === 'q-1').status, 'open')
})

test('each page that loads the inbox script has the inbox button and dialog', () => {
	const publicDir = path.join(__dirname, '..', 'public')
	const pages = fs.readdirSync(publicDir)
		.filter((name) => name.endsWith('.html'))
		.map((name) => ({ name, html: fs.readFileSync(path.join(publicDir, name), 'utf8') }))
		.filter(({ html }) => html.includes('src="questions.js"'))
	assert.deepEqual(pages.map(({ name }) => name).sort(), ['live.html', 'rate.html'])
	for (const { name, html } of pages) {
		for (const id of ['inboxBtn', 'inbox', 'questions']) assert.ok(html.includes(`id="${id}"`), `${name} has #${id}`)
		const source = name === 'rate.html' ? html + fs.readFileSync(path.join(publicDir, 'rate.js'), 'utf8') : html
		assert.match(source, /loadQuestions\(\(\) =>/, `${name} tells the inbox who answers`)
	}
})
