"""Викторина: сервер сам присылает правильный ответ, бот только кликает."""

import time

from common import BASE, human_click, log, open_page
from config import CFG as cfg

QUIZ_URL = BASE + "/quiz"
QUIZ_PAUSE = float(cfg.quiz.pause_seconds)
QUIZ_WAIT = float(cfg.quiz.wait_next)

FIND_ANSWER_JS = r"""
(answer) => {
    const norm = s => (s || '').trim().toLowerCase().replace(/\s+/g, ' ');
    const target = norm(answer);
    const items = Array.from(document.querySelectorAll('.quiz__answer-item'));
    return items.findIndex(e => norm(e.textContent) === target);
}
"""

QUIZ_STATE_JS = r"""
() => {
    const txt = e => (e ? (e.innerText || '').replace(/\s+/g, ' ').trim() : '');
    return {
        question: txt(document.querySelector('.quiz__question')),
        header: txt(document.querySelector('.quiz__header')),
        answers: Array.from(document.querySelectorAll('.quiz__answer-item')).map(txt)
    };
}
"""


def _extract_question(data):
    if not isinstance(data, dict):
        return None
    question = data.get("question")
    if not isinstance(question, dict):
        return None
    if not question.get("question") or not question.get("correct_text"):
        return None
    return question


def open_quiz(page):
    if open_page(page, QUIZ_URL) == 0:
        return False
    try:
        page.wait_for_selector(".quiz__question, .quiz", timeout=20000)
    except Exception:
        log("Страница викторины не загрузилась.")
        return False
    return True


def quiz_state(page):
    try:
        return page.evaluate(QUIZ_STATE_JS)
    except Exception:
        return {"question": "", "header": "", "answers": []}


def run_quiz(page, target, should_stop=None, say=None):
    """Отвечает на `target` вопросов. Возвращает сводку."""
    target = int(target or 0)
    summary = {"answered": 0, "target": target, "stopped": False, "error": None, "header": ""}
    if target <= 0:
        summary["error"] = "не задано число вопросов"
        return summary

    questions = []

    def on_response(response):
        url = response.url
        if "/quiz/start" not in url and "/quiz/answer" not in url:
            return
        try:
            data = response.json()
        except Exception:
            return
        question = _extract_question(data)
        if question:
            questions.append(question)

    # подписываемся ДО перехода, иначе пропустим первый /quiz/start
    page.on("response", on_response)
    try:
        if not open_quiz(page):
            summary["error"] = "страница квиза не открылась"
            return summary

        deadline = time.time() + 12
        while time.time() < deadline and not questions:
            page.wait_for_timeout(500)
        if not questions:
            summary["error"] = "сервер не прислал вопрос"
            return summary

        answered = 0
        while answered < target:
            if should_stop and should_stop():
                summary["stopped"] = True
                break

            question = questions[-1]
            correct = question["correct_text"]
            state = quiz_state(page)
            summary["header"] = state.get("header", "")
            before_question = state.get("question", "")

            index = page.evaluate(FIND_ANSWER_JS, correct)
            if index is None or index < 0:
                log(f"Ответ {correct!r} не найден среди вариантов")
                summary["error"] = f"вариант {correct!r} не найден"
                break

            before = len(questions)
            human_click(page.locator(".quiz__answer-item").nth(index))

            # сайт не любит частые клики: держим паузу как в расширении
            page.wait_for_timeout(int(QUIZ_PAUSE * 1000))

            deadline = time.time() + QUIZ_WAIT
            while time.time() < deadline and len(questions) <= before:
                if should_stop and should_stop():
                    break
                page.wait_for_timeout(300)
            if len(questions) <= before:
                # клик мог не зарегистрироваться — пробуем ещё раз один раз
                now_question = quiz_state(page).get("question", "")
                if now_question and now_question == before_question:
                    log("Вопрос не сменился — повторяю клик")
                    index = page.evaluate(FIND_ANSWER_JS, correct)
                    if index is not None and index >= 0:
                        human_click(page.locator(".quiz__answer-item").nth(index))
                    page.wait_for_timeout(int(QUIZ_PAUSE * 1000))
                    deadline = time.time() + QUIZ_WAIT
                    while time.time() < deadline and len(questions) <= before:
                        if should_stop and should_stop():
                            break
                        page.wait_for_timeout(300)
            if len(questions) <= before:
                log("Следующий вопрос не пришёл — останавливаюсь.")
                summary["error"] = "следующий вопрос не пришёл"
                break

            answered += 1
            summary["answered"] = answered
            log(f"Квиз {answered}/{target}: {correct!r}")
            page.wait_for_timeout(300)
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass

    return summary


def quiz_summary_text(summary):
    if summary.get("error"):
        return f"🧠 Квиз: {summary.get('answered', 0)} ответов, стоп: {summary['error']}"
    text = f"🧠 Квиз: {summary.get('answered', 0)} из {summary.get('target', 0)} ответов"
    if summary.get("stopped"):
        text += " (остановлен)"
    return text
