"""Screen mockups of the capture app (M*) and the web client (B*) as HTML.

Texts are the real Russian strings of nvc-capture (src/i18n/ru.ts) and nvc-walk. Every screen
renders in three modes: ``plain``, ``pins`` (numbered markers for the annotation tables) and
``proto`` (buttons are links to other prototype pages of the PDF).
"""

from __future__ import annotations

from html import escape


class Mode:
    def __init__(self, name: str = "plain") -> None:
        self.name = name

    def pin(self, number: int) -> str:
        return f'<span class="pin">{number}</span>' if self.name == "pins" else ""

    def act(self, cls: str, label: str, target: str = "", extra: str = "") -> str:
        """A button or link; in prototype mode it jumps to the page of ``target``."""
        if self.name == "proto" and target:
            return f'<a class="{cls} hot" href="#p-{target}">{label}{extra}</a>'
        return f'<span class="{cls}">{label}{extra}</span>'


PLAIN = Mode()


def phone(body: str, cls: str = "") -> str:
    return f'<div class="phone"><div class="scr {cls}">{body}</div></div>'


STATUS = '<div class="status-bar"><span>14:20</span><span>5G ▮▮▮</span></div>'


def tabbar(active: str, m: Mode) -> str:
    tabs = [("m1", "◎", "Сканировать"), ("m4", "▤", "Мои карты"), ("m5", "⚙", "Настройки")]
    items = []
    for target, icon, label in tabs:
        cls = "on" if target == active else ""
        if m.name == "proto":
            dest = "m1a" if target == "m1" else target
            items.append(f'<a class="{cls}" href="#p-{dest}"><b>{icon}</b>{label}</a>')
        else:
            items.append(f'<span class="{cls}"><b>{icon}</b>{label}</span>')
    return f'<div class="tabbar">{"".join(items)}</div>'


def wizard(now: int) -> str:
    steps = ["Зона", "Запись", "Обход", "Проверка"]
    out = []
    for index, name in enumerate(steps):
        cls = "now" if index == now else ("done" if index < now else "")
        out.append(f'<span class="{cls}">{name}</span>')
    return f'<div class="wizard">{"".join(out)}</div>'


# ---------------------------------------------------------------- capture app (M)


def m0_onboarding(m: Mode = PLAIN) -> str:
    body = f"""{STATUS}
<div style="text-align:right;padding:4px 14px 0">{m.act('', 'Пропустить', 'm1a')}</div>
<div class="slide">
  <div class="art"><div></div></div>
  <h5>Найдите участок 80×80 см</h5>
  <p>Наведите камеру на небольшой участок пола (~80×80 см). AR покажет зону съёмки.</p>
  <div class="dots"><b>●</b>○○</div>
</div>
<div style="padding:0 14px 14px">{m.act('pbtn', 'Далее', 'm1a')}</div>"""
    return phone(body)


def m1_permission(m: Mode = PLAIN) -> str:
    body = f"""{STATUS}{wizard(0)}
<div class="perm">
  <h5>Нужен доступ к камере</h5>
  <p>Для AR-сканирования приложению нужен доступ к камере. Разрешите его в настройках или
  нажмите кнопку ниже.</p>
  {m.act('pbtn', 'Разрешить камеру', 'm1a')}
</div>{tabbar('m1', m)}"""
    return phone(body, "cam")


def m1_aim(m: Mode = PLAIN) -> str:
    body = f"""{STATUS}{wizard(1)}
<div class="track"><i></i>AR готов</div>
<div class="zone-wrap"><div class="zone"></div></div>
<div class="hint">Наведите камеру на участок ~80×80 см</div>
<div class="checklist">
  <div class="todo"><span>Запись 10–30 сек</span><span>0 с</span></div>
  <div class="todo"><span>Обойдите зону по кругу</span><span>Идите медленно вокруг участка</span></div>
  <div class="todo"><span>Покажите разные ракурсы</span><span>Нужно ≥ 90°</span></div>
</div>
<div class="controls">{m.act('rec', '', 'm1b')}</div>
<div class="rec-label">Запись</div>
{tabbar('m1', m)}"""
    return phone(body, "cam")


def m1_recording(m: Mode = PLAIN, warn: bool = True) -> str:
    hint = (
        f'<div class="hint warn"><b>!</b> Вы слишком далеко от зоны — подойдите ближе '
        f"к квадрату{m.pin(6)}</div>"
        if warn
        else '<div class="hint">Медленно обойдите зону по кругу, покажите все углы.</div>'
    )
    body = f"""{STATUS}{wizard(2)}{m.pin(1)}
<div class="track">{m.pin(2)}<i></i>AR готов</div>
<div class="zone-wrap"><div class="timer">● Обход · 0:14 / 0:30{m.pin(4)}</div>
  <div class="zone"></div>{m.pin(3)}</div>
{hint}
<div class="checklist">{m.pin(5)}
  <div class="ok"><span>✓ Запись 10–30 сек</span><span>14 с</span></div>
  <div class="todo"><span>○ Обойдите зону по кругу</span><span>0,21 / 0,28 м — идите вокруг</span></div>
  <div class="todo"><span>○ Покажите разные ракурсы</span><span>64 / 90°</span></div>
  <div class="ok"><span>✓ Оставайтесь в зоне 80×80 см</span><span>0,74 м</span></div>
</div>
<div class="controls">{m.act('rec stop', '', 'm2')}{m.pin(7)}</div>
<div class="rec-label">Стоп</div>
{tabbar('m1', m)}"""
    return phone(body, "cam")


def m2_ready(m: Mode = PLAIN) -> str:
    body = f"""<div class="sheet-dim cam">{STATUS}</div>
<div class="sheet">
  <h5><span style="color:#2e7d32">✓</span> Карта готова{m.pin(1)}</h5>
  <div class="sub">Съёмка прошла проверку. Бандл уходит на сервер, карты открываются в браузере.</div>
  <div class="row"><span>Длительность</span><b>30 с</b></div>
  <div class="row"><span>Кадры позы</span><b>900</b></div>
  <div class="row"><span>Глубина</span><b class="ok">LiDAR · 302</b></div>
  <div class="row"><span>Пол</span><b class="ok">найден</b>{m.pin(2)}</div>
  {m.act('pbtn', 'Отправить бандл', 'm4', m.pin(3))}
  {m.act('sbtn', 'Открыть в браузере', 'b1', m.pin(4))}
  {m.act('dbtn', 'Переснять', 'm1a', m.pin(5))}
</div>"""
    return phone(body)


def m3_recapture(m: Mode = PLAIN, reason: str = "Нужен обход зоны: пройдите вокруг участка") -> str:
    body = f"""<div class="sheet-dim cam">{STATUS}</div>
<div class="sheet">
  <h5><span style="color:#b45309">⚠</span> Лучше переснять{m.pin(1)}</h5>
  <div class="sub">Запись не годится для сборки карты.</div>
  <div class="errbox">{escape(reason)}{m.pin(2)}</div>
  <div style="height:70px"></div>
  {m.act('dbtn solid', 'Переснять', 'm1a', m.pin(3))}
</div>"""
    return phone(body)


def m4_maps(m: Mode = PLAIN, empty: bool = False) -> str:
    if empty:
        content = """<div class="empty"><b>Пока нет карт</b>Перейдите на вкладку «Сканировать»,
        снимите участок и вернитесь сюда.</div>"""
    else:
        content = f"""
<div class="card"><div class="t"><span>Карта · 11 нояб., 14:20</span><span class="badge-ok">Готова</span></div>
  <div class="m">30 с · 900 кадров · LiDAR · пол найден</div>
  <div class="acts">{m.act('pbtn', 'Отправить', 'b2', m.pin(1))}{m.act('sbtn', 'Открыть в браузере', 'b1', m.pin(2))}</div>
  <div class="acts">{m.act('dbtn', 'Удалить', '', m.pin(3))}</div></div>
<div class="card"><div class="t"><span>Карта · 11 нояб., 14:05</span><span class="badge-warn">Переснять</span></div>
  <div class="m">8 с · 240 кадров · LiDAR · пол найден</div>
  <div class="acts">{m.act('dbtn', 'Удалить', '')}</div></div>"""
    body = f"""{STATUS}<div class="phead">Мои карты</div>{content}<div style="flex:1"></div>{tabbar('m4', m)}"""
    return phone(body)


def m5_settings(m: Mode = PLAIN) -> str:
    body = f"""{STATUS}<div class="phead">Настройки</div>
<div style="padding:4px 14px;color:#60646c;font-size:9px;text-transform:uppercase">Карта</div>
<div class="card"><div class="t"><span>Белый квадрат</span><span style="color:#00bfa5">● вкл</span></div>
  <div class="m">Страховка под картой, чтобы персонаж не проваливался в пустоту.</div></div>
<div style="flex:1"></div>{tabbar('m5', m)}"""
    return phone(body)


# ---------------------------------------------------------------- web client (B)


def browser(url: str, body: str, m: Mode, active: str = "", signed: bool = True,
            upload: bool = True, cls: str = "") -> str:
    links = ""
    if signed:
        items = []
        if upload:
            marker = m.pin(1) if active == "upload" else ""
            items.append(m.act("on" if active == "upload" else "", "Загрузка", "b3", marker))
        items.append(m.act("on" if active == "jobs" else "", "Задания", "b2"))
        links = f'<div class="links">{"".join(items)}</div>'
    return f"""<div class="browser {cls}"><div class="bar"><i></i><i></i><i></i>
<span class="url">localhost:8000{escape(url)}</span></div>
<div class="bnav"><span class="brand">NVC <span>Maps</span></span>{links}</div>
<div class="bmain">{body}</div>
<div class="bfoot">Съёмки и пакеты хранятся 90 дней с последнего открытия, затем удаляются.
Звук для сборки не нужен и не хранится.</div></div>"""


def b0_login(m: Mode = PLAIN, expired: bool = True) -> str:
    alert = (
        f'<div class="alert error">{m.pin(2)}Ссылка уже открыта или истекла. Нажмите «Открыть в '
        "браузере» на телефоне ещё раз.</div>"
        if expired
        else ""
    )
    body = f"""<h6>Вход по ссылке с телефона{m.pin(1)}</h6>
<div class="lead">В приложении NVC Maps откройте «Мои карты» и нажмите «Открыть в браузере». Ссылка
действует один раз в течение 10 минут. Без телефона продукт можно посмотреть по тестовой ссылке на
эталонные задания.</div>{alert}
{m.act('btn secondary', 'Получить новую ссылку на телефоне', 'm4') if m.name == 'proto' else ''}"""
    return browser("/login?expired=1" if expired else "/login", body, m, signed=False)


def b1_confirm(m: Mode = PLAIN) -> str:
    body = f"""<h6>Войти в NVC Maps</h6>
<div class="lead">Браузер откроет задания телефона, с которого пришла ссылка.</div>
<div class="alert info">{m.pin(1)}Входите, только если эту ссылку открыла кнопка «Открыть в браузере»
на вашем телефоне. Ссылка, присланная кем-то другим, откроет чужие задания, и ваши съёмки уйдут
к нему.</div>
{m.act('btn primary', 'Войти', 'b2', m.pin(2))}"""
    return browser("/auth/Xk3…", body, m, signed=False)


JOB_ROWS = [
    ("job_6b06cc3e7106", "11.11, 14:37", "success", "готово", "слияние глубины LiDAR"),
    ("job_9c41e2a07b15", "11.11, 14:52", "running", "собирается", "—"),
    ("job_51f0a3c8d2e6", "10.11, 18:03", "fail", "отказ", "—"),
    ("job_d27e90b4a1c3", "11.11, 14:55", "queued", "в очереди", "—"),
]


def b2_jobs(m: Mode = PLAIN, state: str = "filled") -> str:
    filters = "".join(
        m.act("on" if name == "Все" else "", name, "")
        for name in ("Все", "В очереди", "Собирается", "Готово", "Отказ")
    )
    if state == "empty":
        content = '<p>Заданий пока нет. <a href="#">Загрузить съёмку</a></p>'
    elif state == "loading":
        content = '<p><span class="spinner"></span>Загружаем задания…</p>'
    elif state == "error":
        content = '<div class="alert error">Нет связи с сервисом.</div>'
    else:
        rows = []
        for job, created, status, label, method in JOB_ROWS:
            if status == "success":
                links = f"{m.act('', 'Отчёт', 'b4')} · {m.act('', 'Карта', 'b5')}"
            elif status == "fail":
                links = m.act("", "Причина", "b4f")
            else:
                links = m.act("", "Статус", "b4r")
            rows.append(
                f"<tr><td><code>{job}</code></td><td>{created}</td>"
                f'<td><span class="badge {status}">{label}</span></td><td>{method}</td>'
                f'<td style="color:#0f766e">{links}</td></tr>'
            )
        content = f"""<table class="btable"><thead><tr><th>ID</th><th>Создано</th><th>Статус{m.pin(3)}</th>
<th>Способ построения</th><th>Действия{m.pin(4)}</th></tr></thead><tbody>{''.join(rows)}</tbody></table>"""
    body = f"""<h6>Мои задания{m.pin(1)}</h6>
<div class="lead">Та же съёмка, отправленная ещё раз, возвращает своё задание, а не новую сборку.</div>
<div class="filters" role="group">{filters}{m.pin(2)}</div>{content}"""
    return browser("/jobs", body, m, active="jobs")


def b3_upload(m: Mode = PLAIN, state: str = "missing") -> str:
    file_line = "capture-11-14-20.zip · 90,7 МБ"
    alert = {
        "missing": f'<div class="alert error">{m.pin(3)}Не хватает: глубина LiDAR.</div>',
        "ready": '<div class="alert success">Все файлы на месте: видео, позы, метаданные, глубина</div>',
        "uploading": '<div class="alert success">Все файлы на месте: видео, позы, метаданные, глубина</div>',
        "quota": '<div class="alert success">Все файлы на месте: видео, позы, метаданные, глубина</div>'
        '<div class="alert error">Дождитесь окончания текущих сборок: их уже три.</div>',
        "empty": "",
    }[state]
    consent_on = state in ("ready", "uploading", "quota")
    disabled = state in ("missing", "empty", "uploading")
    zone_cls = "dropzone"
    zone_text = "zip с video.mp4, poses.json, metadata.json и depth/" if state == "empty" else file_line
    progress = '<div class="progress" aria-label="Отправка съёмки"><div></div></div>' if state == "uploading" else ""
    submit = m.act(
        "btn primary" + (" disabled" if disabled else ""),
        "Отправить в очередь",
        "" if disabled else "b4r",
        m.pin(5),
    )
    body = f"""<h6>Загрузить съёмку</h6>
<div class="lead">В съёмке должны быть видео, позы камеры, служебные данные и глубина LiDAR. Состав
проверяется до отправки.</div>
<div class="{zone_cls}">{m.pin(2)}<b>Перетащите zip или выберите файл съёмки</b>{zone_text}</div>
{alert}
<div class="check"><i class="{'on' if consent_on else ''}"></i><span>{m.pin(4)}Снимаю своё место или место
с разрешения владельца; лиц крупным планом в кадре нет</span></div>{progress}
{submit}{m.act('btn secondary', 'Проверить ещё раз', 'b3ok' if state == 'missing' else '', m.pin(6))}"""
    return browser("/upload", body, m, active="upload")


def b4_report(m: Mode = PLAIN, state: str = "success") -> str:
    head = f"""<h6>Отчёт · job_6b06cc3e7106{m.pin(1)}</h6>
<div class="lead">Создано 11.11, 14:37 · зона по умолчанию 80×80 см · размеры датчика, масштаб
не менялся</div>"""
    if state == "fail":
        head = head.replace("job_6b06cc3e7106", "job_51f0a3c8d2e6")
        body = f"""{head}<div class="alert error">{m.pin(2)}Отказ: Зона 80×80 см не найдена в съёмке:
обойди участок ещё раз.</div>{m.pin(3)}
<div>{m.act('btn secondary', 'К списку', 'b2', m.pin(4))}</div>"""
    elif state == "running":
        head = head.replace("job_6b06cc3e7106", "job_9c41e2a07b15")
        body = f"""{head}<div class="alert info">Статус: собирается. Страница обновится сама.</div>
<div>{m.act('btn secondary', 'К списку', 'b2')}{m.act('btn secondary', '→ сборка закончилась', 'b4')}</div>"""
    else:
        body = f"""{head}<div class="alert success">{m.pin(2)}Карта собрана · способ построения: слияние глубины LiDAR</div>
<div class="metrics">{m.pin(3)}
  <div><small>Видимая модель</small><b>10 298</b><small>до 50 000 треугольников</small></div>
  <div><small>Опора</small><b>2 557</b><small>25% от видимой модели · до 25%, от 100 граней</small></div>
  <div><small>Файл видимой модели</small><b>206 КБ</b><small>до 25 МБ</small></div>
  <div><small>Файл опоры</small><b>46 КБ</b><small>до 8 МБ</small></div>
  <div><small>Зона</small><b>0,80 × 0,80 м</b><small>как снял датчик</small></div>
</div>
<div>{m.act('btn primary', 'Открыть карту', 'b5', m.pin(4))}{m.act('btn secondary', 'Скачать пакет (5 файлов)', '', m.pin(5))}{m.act('btn secondary', 'К списку', 'b2')}</div>
<div style="margin-top:5px;color:#0f766e">▸ Как открыть в Godot{m.pin(6)}</div>"""
    return browser("/jobs/job_…", body, m, active="jobs")


def b5_walk(m: Mode = PLAIN, state: str = "fell") -> str:
    fell = state == "fell"
    hud = "провалился ниже опоры" if fell else "на поверхности · 6,4 с"
    steps = [
        ("done", "✓", "Простоять на опоре 5 с"),
        ("" if fell else "done", "" if fell else "✓", "Пройти карту от края до края"),
        ("failed" if fell else "done", "✕" if fell else "✓", "Не провалиться сквозь опору"),
    ]
    step_html = "".join(f'<li class="{c}"><i>{mark}</i>{label}</li>' for c, mark, label in steps)
    verdict = (
        f'<div class="alert error">{m.pin(4)}Персонаж провалился сквозь опору — карта не проходит проверку.</div>'
        if fell
        else '<div class="alert success">Проверка пройдена: персонаж простоял больше 5 с и прошёл карту '
        "от края до края.</div>"
    )
    body = f"""<h6>Карта · проверка опоры</h6>
<div class="lead">Управление — WASD или стрелки, обзор — мышью. Персонаж должен простоять на
поверхности не меньше 5 секунд и пройти карту от края до края.</div>
<div class="walk"><div>
  <div class="scene">{m.pin(1)}<div class="map"></div><div class="hero {'fell' if fell else ''}"></div>
    <ul class="hud">{m.pin(2)}<li>опора</li><li>{hud}</li>{'' if fell else '<li>от края до края ✓</li>'}<li>размер только для показа</li></ul></div>
  <b style="display:block;margin-top:5px">Проверка ходьбой{m.pin(3)}</b><ul class="steps">{step_html}</ul>{verdict}
</div>
<div class="panel"><b>Сравнение с местом съёмки</b>{m.pin(5)}
  <div class="seg" role="group"><span class="on">Фото</span><span>Карта</span></div>
  <div class="photo"></div>
  <div style="font-size:8px;color:#5b6472">Карта показана с той же камеры, что и фото. Совпадают
  очертания — карта собрана верно.</div>
  <div style="margin-top:4px">Рост персонажа (показ): 11 см{m.pin(6)}</div><div class="range"></div>
  <div style="font-size:8px;color:#5b6472">Масштаб под игру выбирает разработчик, который импортирует пакет.</div>
  {m.act('btn secondary', 'Назад к отчёту', 'b4', m.pin(7))}
</div></div>"""
    return browser("/jobs/job_6b06cc3e7106/view", body, m, active="jobs")


def b6_error(m: Mode = PLAIN) -> str:
    body = f"""<h6>Что-то пошло не так.</h6>
<div class="lead">Страница сломалась. Обновите её или вернитесь к списку заданий.</div>
{m.act('btn secondary', 'К заданиям', 'b2')}"""
    return browser("/jobs/…", body, m, active="jobs")
