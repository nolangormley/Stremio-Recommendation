const cache = require('./cache')
const { FILES } = require('./constants')

// The Picks Lab worker writes questions to this file and reads the answers back.
const QUESTIONS_FILE = FILES.QUESTIONS
const MAX_TEXT = 500

function readAll() {
	return cache.read(QUESTIONS_FILE) || []
}

function openQuestions() {
	return readAll()
		.filter((question) => question.status === 'open')
		.map(({ id, question, context, options }) => ({ id, question, context, options: options || [] }))
}

// An answer is one of the offered options, a short text, or both.
function parseAnswer(body) {
	const option = typeof body?.option === 'string' ? body.option : null
	const text = typeof body?.text === 'string' ? body.text.trim() : ''
	if (!option && !text) return { error: 'answer needs an option or a text' }
	if (text.length > MAX_TEXT) return { error: `text must be at most ${MAX_TEXT} characters` }
	return { answer: { option, text } }
}

function answerQuestion(id, { option, text }, profile) {
	const questions = readAll()
	const question = questions.find((entry) => entry.id === id)
	if (!question || question.status !== 'open') return { error: `no open question: ${id}`, status: 404 }
	if (option && !(question.options || []).includes(option)) return { error: `unknown option: ${option}`, status: 400 }

	Object.assign(question, {
		status: 'answered',
		answer: [option, text].filter(Boolean).join(' — '),
		answer_option: option,
		answer_text: text,
		answered_by: profile || null,
		answered_at: new Date().toISOString()
	})
	cache.write(QUESTIONS_FILE, questions)
	return { question }
}

module.exports = { QUESTIONS_FILE, openQuestions, parseAnswer, answerQuestion }
