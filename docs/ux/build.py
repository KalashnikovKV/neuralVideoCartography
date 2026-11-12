"""Build the NVC Maps UX specification: spec.html and NVC-Maps-UX-Specification.pdf.

    python3 docs/ux/build.py            # needs the `markdown` package and Google Chrome
    python3 docs/ux/build.py diagrams   # also re-render diagrams/*.mmd (npx mermaid-cli)

Sources: research.md (research and personas), diagrams/*.mmd, screens.py (mockups), spec.css.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import markdown

from screens import (
    Mode,
    b0_login,
    b1_confirm,
    b2_jobs,
    b3_upload,
    b4_report,
    b5_walk,
    b6_error,
    m0_onboarding,
    m1_aim,
    m1_permission,
    m1_recording,
    m2_ready,
    m3_recapture,
    m4_maps,
    m5_settings,
)

HERE = Path(__file__).resolve().parent
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
MERMAID_CLI = "@mermaid-js/mermaid-cli@11.12.0"
PDF = HERE / "NVC-Maps-UX-Specification.pdf"
PINS = Mode("pins")
PROTO = Mode("proto")


def notes(rows: list[tuple[str, str, str]]) -> str:
    body = ""
    for number, (element, what, why) in enumerate(rows, 1):
        reason = f"<br><span class='why'>Why: {why}</span>" if why else ""
        body += f'<tr><td><span class="pin">{number}</span></td><td>{element}</td><td>{what}{reason}</td></tr>'

    return f"""<table class="notes"><thead><tr><th>#</th><th>Element</th>
<th>Interaction → result · validation and messages</th></tr></thead><tbody>{body}</tbody></table>"""


def figure(name: str, caption: str, width: str = "100%") -> str:
    return (f'<figure><img src="diagrams/{name}.svg" style="max-width:{width}" alt="{caption}">'
            f"<figcaption>{caption}</figcaption></figure>")


# ------------------------------------------------------------------------------------- 0

COVER = """<section class="cover">
  <div class="brand">NVC Maps</div>
  <div>
    <h1>UX Design Specification</h1>
    <p class="lede">Capture app for iPhone and iPad with LiDAR and web client: research and
    personas, key scenarios, navigation, visual style and components, key screens with errors and
    validation, clickable prototype, accessibility checklist.</p>
  </div>
  <dl>
    <dt>Product</dt><dd>NVC Maps — a system for creating 3D game maps from video</dd>
    <dt>Author</dt><dd>Kirill Kalashnikov</dd>
    <dt>Version</dt><dd>1.0 · 11 November 2026</dd>
    <dt>Interface language</dt><dd>Russian; this document is in English and quotes the interface
    texts in Russian with a translation</dd>
    <dt>Sources</dt><dd>Repository <code>neuralVideoCartography</code>, folder <code>docs/ux/</code>
    (this PDF is built by <code>docs/ux/build.py</code>)</dd>
  </dl>
</section>"""

CONTENTS = """<section class="section toc"><h2>Contents</h2><ol>
<li><span>1</span><a href="#about">About this specification</a></li>
<li><span>2</span><a href="#research">User research and personas</a></li>
<li><span>3</span><a href="#scenarios">Key user scenarios</a></li>
<li><span>4</span><a href="#navigation">Navigation scheme</a></li>
<li><span>5</span><a href="#style">Visual style</a></li>
<li><span>6</span><a href="#components">Component library</a></li>
<li><span>7</span><a href="#screens">Key screens: errors and validation</a></li>
<li><span>8</span><a href="#states">Empty, loading and error states</a></li>
<li><span>9</span><a href="#decisions">UX decisions and their reasons</a></li>
<li><span>10</span><a href="#prototype">Clickable prototype</a></li>
<li><span>11</span><a href="#usability">Usability testing</a></li>
<li><span>12</span><a href="#a11y">Accessibility checklist</a></li>
</ol>
<p class="muted small">Every scenario step names its screen (M = capture app, B = web client); the
navigation scheme shows the same screens and transitions; section 7 shows them with errors and
validation; the prototype in section 10 uses the same IDs and can be clicked through in this PDF.</p>
</section>"""

# ------------------------------------------------------------------------------------- 1

ABOUT = """<section class="section" id="about"><h2>1. About this specification</h2>
<p>NVC Maps turns a short capture of a small real place into a game map package. The user walks
around a 0.8 × 0.8 m patch with an iPhone or iPad that has LiDAR; the server builds a visual mesh and
an invisible collision mesh the character walks on; the browser shows the report and lets the user
walk a character over the map before downloading the package for Godot, Unity or Unreal. A bad
capture gets an honest rejection with a reason instead of a broken map.</p>
<p>The product has two interfaces, both in Russian:</p>
<ul>
  <li><b>Capture app</b> (iPhone/iPad with LiDAR, screens <b>M0–M5</b>): find the zone, record,
  check the capture, send it, open the maps in the browser.</li>
  <li><b>Web client</b> (browser on a computer, screens <b>B0–B6</b>): sign in by a link from the
  phone, see jobs and reports, upload a saved capture, walk the map, download the package.</li>
</ul>
<table><caption>Table 1.1. Screen inventory</caption>
<thead><tr><th>ID</th><th>Screen (interface title)</th><th>Purpose</th><th>Shown in</th></tr></thead><tbody>
<tr><td>M0</td><td>Onboarding · <span class="ru">«Найдите участок 80×80 см»</span></td><td>Three rules of a usable capture before the camera opens</td><td>3, 10</td></tr>
<tr><td>M1</td><td>Scan · <span class="ru">«Сканирование»</span></td><td>Camera permission, zone, recording with live checklist</td><td>3, 7, 10</td></tr>
<tr><td>M2</td><td>Check passed · <span class="ru">«Карта готова»</span></td><td>Summary of the capture, send it, open the browser</td><td>3, 10</td></tr>
<tr><td>M3</td><td>Check failed · <span class="ru">«Лучше переснять»</span></td><td>Reason in one phrase, recapture</td><td>3, 7, 10</td></tr>
<tr><td>M4</td><td>My maps · <span class="ru">«Мои карты»</span></td><td>Saved captures, send again, open the browser, delete</td><td>3, 8, 10</td></tr>
<tr><td>M5</td><td>Settings · <span class="ru">«Настройки»</span></td><td>White safety square under the map</td><td>4, 10</td></tr>
<tr><td>B0</td><td>Sign in · <span class="ru">«Вход по ссылке с телефона»</span></td><td>No session or a spent link</td><td>3, 8, 10</td></tr>
<tr><td>B1</td><td>Confirm sign-in · <span class="ru">«Войти в NVC Maps»</span></td><td>Turn a one-time link into a browser session</td><td>3, 10</td></tr>
<tr><td>B2</td><td>Jobs · <span class="ru">«Мои задания»</span></td><td>Builds with status filter</td><td>3, 8, 10</td></tr>
<tr><td>B3</td><td>Upload · <span class="ru">«Загрузить съёмку»</span></td><td>Send a saved capture zip, checked before upload</td><td>3, 7, 10</td></tr>
<tr><td>B4</td><td>Report · <span class="ru">«Отчёт»</span></td><td>Status, rejection reason or metrics against budgets, download</td><td>3, 7, 10</td></tr>
<tr><td>B5</td><td>Map view · <span class="ru">«Карта · проверка опоры»</span></td><td>Walk check on the collision mesh next to the capture photo</td><td>3, 7, 10</td></tr>
<tr><td>B6</td><td>Error page</td><td>A broken page with a way back</td><td>8</td></tr>
</tbody></table>
<div class="note warn"><b>Implementation status.</b> The screens describe the designed release.
The web client (B0–B6) and the server work as designed. In the current build of the capture app,
<span class="ru">«Отправить бандл»</span> (send the bundle) opens the iOS share sheet with the capture
zip, and <span class="ru">«Открыть в браузере»</span> opens the service address; sending straight to
the server and one-time sign-in links already exist on the server and are planned for the app. Until
then a capture reaches the server through the upload screen B3.</div>
</section>"""

# ------------------------------------------------------------------------------------- 2


def research() -> str:
    text = (HERE / "research.md").read_text(encoding="utf-8")
    html = markdown.markdown(text, extensions=["tables", "footnotes"])
    html = html.split("</h1>", 1)[1]
    for level in (3, 2):
        html = html.replace(f"<h{level}", f"<h{level + 1}").replace(f"</h{level}>", f"</h{level + 1}>")
    return f'<section class="section" id="research"><h2>2. User research and personas</h2>{html}</section>'


# ------------------------------------------------------------------------------------- 3

S1_STEPS = [
    ("1", "Opens the app for the first time", "Onboarding: find a ~80×80 cm patch, walk around it for 10–30 s, get the map", "M0",
     "The three rules of a usable capture are learned before the camera opens (research, findings 2 and 3)."),
    ("2", "Allows the camera", "The camera view opens on the step <span class='ru'>«Зона»</span> (zone)", "M1",
     "Without the camera nothing works; a denial leads to a fix, not a dead end (A1)."),
    ("3", "Aims at the floor", "AR finds the surface; tracking shows <span class='ru'>«AR готов»</span>; a 0.8 × 0.8 m zone frame lies on the floor", "M1",
     "A fixed small zone avoids the failures of large spaces, glass and long walls (finding 3)."),
    ("4", "Taps <span class='ru'>«Запись»</span> and walks slowly around the zone", "Timer and checklist: duration 10–30 s, path around the zone ≥ 0.28 m, angles ≥ 90°, zone ≤ 0.8 m; one hint at a time", "M1",
     "Live feedback while recording is what users value (finding 2); the user corrects the capture while it is still going."),
    ("5", "Taps <span class='ru'>«Стоп»</span> or reaches 30 s", "The phone checks duration, poses, path, angles, zone, depth and floor", "M1",
     "Problems are found on the phone in seconds, not after upload and server processing (finding 2)."),
    ("6", "Reads <span class='ru'>«Карта готова»</span>", "Duration, pose frames, LiDAR depth frames, floor found", "M2",
     "The summary shows what was checked, so the user trusts the result."),
    ("7", "Taps <span class='ru'>«Отправить бандл»</span>", "The capture is uploaded; the server creates a job <span class='ru'>«в очереди»</span> (queued)", "M2 → M4",
     "Result: the job is queued. The next step is scenario 2."),
]
S1_ALT = [
    ("A1", "Camera denied", "M1: <span class='ru'>«Нужен доступ к камере»</span> (camera access needed) and the button <span class='ru'>«Разрешить камеру»</span> (allow camera)."),
    ("A2", "AR not ready (step 3)", "Tracking text and hint: <span class='ru'>«Замедлитесь»</span> / <span class='ru'>«Двигаете слишком быстро — замедлитесь»</span> (slow down), <span class='ru'>«Нужна текстура»</span> / <span class='ru'>«Наведите на участок с текстурой (не на гладкую стену)»</span> (aim at a textured patch), <span class='ru'>«AR восстанавливается»</span> (recovering)."),
    ("A3", "Drifting while recording (step 4)", "Warning hint, recording continues: <span class='ru'>«Вы слишком далеко от зоны — подойдите ближе к квадрату»</span> (too far from the zone), <span class='ru'>«Снимаете слишком большую область…»</span> (area too large), <span class='ru'>«Не стойте на месте — медленно обойдите круг вокруг зоны»</span> (do not stand still), <span class='ru'>«Покажите зону с разных сторон…»</span> (show the zone from all sides)."),
    ("A4", "Check failed (step 5)", "M3 <span class='ru'>«Лучше переснять»</span> with one reason, e.g. <span class='ru'>«Запись должна длиться от 10 до 30 секунд»</span>, <span class='ru'>«Нужен обход зоны: пройдите вокруг участка»</span>, <span class='ru'>«Слишком одинаковые ракурсы — пройдите вокруг и покажите все стороны.»</span>, <span class='ru'>«Зона слишком большая — снимите участок около 80×80 см»</span>, <span class='ru'>«Слишком мало кадров позы — двигайтесь медленнее и переснимите.»</span> The only action is <span class='ru'>«Переснять»</span> (recapture) → step 3; this capture cannot be sent."),
    ("A5", "Connection lost while sending (step 7)", "The capture stays in M4; <span class='ru'>«Отправить»</span> again. The server recognises the same capture and returns the existing job: no second build."),
]

S2_STEPS = [
    ("1", "Taps <span class='ru'>«Открыть в браузере»</span> on the phone", "The phone gets a one-time link (works once, for 10 minutes) and opens the browser", "M2/M4 → B1",
     "No accounts and passwords: the phone that made the capture is the key (research: users avoid sign-up steps; business analysis, no accounts)."),
    ("2", "Reads the warning and taps <span class='ru'>«Войти»</span>", "A session cookie is set; the jobs list opens", "B1 → B2",
     "Signing in needs a click, not just opening the link, so a link sent by someone else cannot sign the browser in by itself."),
    ("3", "Opens a job with status <span class='ru'>«готово»</span>", "Report: method, five metrics against budgets, actions", "B2 → B4",
     "Numbers are shown next to their limits, so the user sees that the map fits a game (finding 4)."),
    ("4", "Taps <span class='ru'>«Открыть карту»</span>", "Map view: character on the collision mesh, capture photo beside it, walk checklist", "B4 → B5",
     "The user proves the collision works before importing anything (finding 5)."),
    ("5", "Walks with WASD or arrows", "Checklist closes: stand 5 s ✓, cross edge to edge ✓, do not fall through ✓; <span class='ru'>«Проверка пройдена…»</span>", "B5",
     "Pass/fail is stated in words, not left to the user's judgement."),
    ("6", "<span class='ru'>«Назад к отчёту»</span> → <span class='ru'>«Скачать пакет (5 файлов)»</span>", "package.zip downloads; <span class='ru'>«Как открыть в Godot»</span> explains the import", "B5 → B4",
     "Result: the package is on the computer, ready for the engine; no paywall (finding 6)."),
]
S2_ALT = [
    ("B-A1", "Link already used or older than 10 minutes (step 2)", "B0 with <span class='ru'>«Ссылка уже открыта или истекла. Нажмите «Открыть в браузере» на телефоне ещё раз.»</span> (link used or expired; tap the button on the phone again)."),
    ("B-A2", "Job still queued or building (step 3)", "B4: <span class='ru'>«Статус: собирается. Страница обновится сама.»</span> (status: building; the page updates by itself) — no reload needed."),
    ("B-A3", "Job rejected because of the capture (step 3)", "B4: <span class='ru'>«Отказ: …»</span> with the reason, e.g. <span class='ru'>«Зона 80×80 см не найдена в съёмке: обойди участок ещё раз.»</span>; no map, no download; next step is scenario 1."),
    ("B-A4", "Job rejected because of the service", "B4: <span class='ru'>«Сборка прервалась из-за ошибки сервиса. Отправь съёмку ещё раз позже.»</span>; sending the same capture again rebuilds it."),
    ("B-A5", "Map does not load (step 4)", "B5: <span class='ru'>«Карта не загрузилась.»</span>; HUD says <span class='ru'>«карта не загрузилась»</span>; the report stays available."),
    ("B-A6", "Character falls through (step 5)", "B5: <span class='ru'>«Персонаж провалился сквозь опору — карта не проходит проверку.»</span>; checklist item ✕."),
    ("B-A7", "Session expired or no session", "Any page → B0; the service answers 401 <span class='ru'>«Нужна ссылка с телефона или тестовая ссылка.»</span>"),
]

S3_STEPS = [
    ("1", "Opens <span class='ru'>«Загрузка»</span>", "Upload form: drop zone, consent checkbox, disabled submit", "B3",
     "The capture may come from a share sheet or from a teammate; the browser is the second way in."),
    ("2", "Drops the zip or picks it", "The browser reads the zip's file list (no upload yet) and checks the parts", "B3",
     "A wrong file is caught in a second, before a 100 MB upload (finding 2)."),
    ("3", "Ticks the consent", "<span class='ru'>«Снимаю своё место или место с разрешения владельца; лиц крупным планом в кадре нет»</span>", "B3",
     "Privacy rule of the product (business analysis 2.8) made explicit at the moment of upload."),
    ("4", "Taps <span class='ru'>«Отправить в очередь»</span>", "Progress bar <span class='ru'>«Отправка съёмки»</span>; the job is created", "B3 → B4",
     "Result: the report of the new job opens and updates by itself."),
]
S3_ALT = [
    ("C-A1", "Not a zip (step 2)", "<span class='ru'>«Файл не похож на zip.»</span>; submit stays disabled."),
    ("C-A2", "Parts missing (step 2)", "<span class='ru'>«Не хватает: позы, глубина LiDAR.»</span> — names exactly what is missing; submit stays disabled; <span class='ru'>«Проверить ещё раз»</span> re-checks."),
    ("C-A3", "Consent not ticked (step 3)", "Submit stays disabled until the box is ticked."),
    ("C-A4", "File over 400 MB (step 4)", "413 <span class='ru'>«Файл съёмки больше 400 МБ.»</span>"),
    ("C-A5", "Three builds already running", "429 <span class='ru'>«Дождитесь окончания текущих сборок: их уже три.»</span>"),
    ("C-A6", "Same zip sent before", "The existing job opens instead of a new one (200)."),
    ("C-A7", "Connection drops", "<span class='ru'>«Связь оборвалась. Отправьте съёмку ещё раз.»</span>"),
    ("C-A8", "Signed in by the test link", "<span class='ru'>«Загрузка»</span> is not in the menu; a direct request answers 403 <span class='ru'>«По тестовой ссылке можно только смотреть эталоны.»</span>"),
]


def step_table(rows: list[tuple[str, str, str, str, str]], caption: str) -> str:
    body = "".join(
        f"<tr><td>{n}</td><td>{user}</td><td>{system}</td><td>{screen}</td><td class='why'>{why}</td></tr>"
        for n, user, system, screen, why in rows
    )
    return f"""<table><caption>{caption}</caption><thead><tr><th>#</th><th>User does</th>
<th>System answers</th><th>Screen</th><th>Why this step</th></tr></thead><tbody>{body}</tbody></table>"""


def alt_table(rows: list[tuple[str, str, str]], caption: str) -> str:
    body = "".join(f"<tr><td>{code}</td><td>{when}</td><td>{what}</td></tr>" for code, when, what in rows)
    return f"""<table><caption>{caption}</caption><thead><tr><th>Code</th><th>When</th>
<th>What the user sees and does</th></tr></thead><tbody>{body}</tbody></table>"""


SCENARIOS = f"""<section class="section" id="scenarios"><h2>3. Key user scenarios</h2>
<p>Three scenarios cover the product from the first launch to a package in the engine. Each has a
start, a main flow, alternative flows with the exact error texts, and a result. The screen column
links every step to the navigation scheme (section 4) and the screens (sections 7 and 10).</p>

<h3>Scenario 1. Capture a zone and send it</h3>
<p><b>Persona:</b> Max, capture operator. <b>Goal:</b> a capture the server can build, at the first
attempt. <b>Start:</b> iPhone with LiDAR, the app installed. <b>Result:</b> a job is queued on the
server.</p>
{figure('s1-capture', 'Figure 3.1. Scenario 1 flow: screens (green), decisions (orange), errors and warnings (red)', '82%')}
{step_table(S1_STEPS, 'Table 3.1. Scenario 1, main flow')}
{alt_table(S1_ALT, 'Table 3.2. Scenario 1, alternative flows and errors')}

<h3 class="section">Scenario 2. Check the map in the browser and take the package</h3>
<p><b>Persona:</b> Anya, map builder. <b>Goal:</b> know the map works for a character before
importing it, then download it. <b>Start:</b> at least one job sent from her phone. <b>Result:</b>
the package is downloaded and the guide says how to open it in Godot.</p>
{figure('s2-browser', 'Figure 3.2. Scenario 2 flow', '70%')}
{step_table(S2_STEPS, 'Table 3.3. Scenario 2, main flow')}
{alt_table(S2_ALT, 'Table 3.4. Scenario 2, alternative flows and errors')}

<h3 class="section">Scenario 3. Upload a saved capture from the computer</h3>
<p><b>Persona:</b> Anya. <b>Goal:</b> send a capture zip that reached her computer (share sheet,
AirDrop, a teammate). <b>Start:</b> signed in on a phone link; the zip on disk. <b>Result:</b> a
job is queued and its report is open.</p>
{figure('s3-upload', 'Figure 3.3. Scenario 3 flow with validation before and after upload', '74%')}
{step_table(S3_STEPS, 'Table 3.5. Scenario 3, main flow')}
{alt_table(S3_ALT, 'Table 3.6. Scenario 3, validation and errors')}
</section>"""

# ------------------------------------------------------------------------------------- 4

NAVIGATION = f"""<section class="section" id="navigation"><h2>4. Navigation scheme</h2>
{figure('navigation', 'Figure 4.1. Screens and transitions of the capture app (top) and the web client (bottom); error screens in red', '100%')}
<h3>Navigation patterns</h3>
<table><thead><tr><th>Interface</th><th>Main way to move</th><th>Secondary</th><th>Why</th></tr></thead><tbody>
<tr><td>Capture app</td><td>Bottom tabs: <span class="ru">«Сканировать» · «Мои карты» · «Настройки»</span></td>
<td>Bottom sheet for the check result (M2/M3); system alerts for confirmations (send, delete)</td>
<td class="why">Standard iOS pattern, one-hand use while holding the phone over the floor; the result sheet keeps the camera context behind it.</td></tr>
<tr><td>Web client</td><td>Top navigation: <span class="ru">«Загрузка» · «Задания»</span>; list → detail</td>
<td>Row links <span class="ru">«Отчёт» · «Карта» · «Причина» · «Статус»</span>; back buttons on detail pages</td>
<td class="why">Two sections only; every job is two clicks from the list; the URL of each page can be bookmarked and reloaded.</td></tr>
</tbody></table>
<h3>Depth of key actions</h3>
<table><thead><tr><th>Key action</th><th>Path</th><th>Steps</th></tr></thead><tbody>
<tr><td>Record a zone</td><td>M1 → <span class="ru">«Запись»</span> → <span class="ru">«Стоп»</span></td><td>2 taps</td></tr>
<tr><td>Send a checked capture</td><td>M2 → <span class="ru">«Отправить бандл»</span></td><td>1 tap (+ confirmation)</td></tr>
<tr><td>See why a job failed</td><td>B2 → <span class="ru">«Причина»</span></td><td>1 click from the list</td></tr>
<tr><td>Walk the map</td><td>B2 → <span class="ru">«Карта»</span></td><td>1 click from the list</td></tr>
<tr><td>Download the package</td><td>B2 → <span class="ru">«Отчёт»</span> → <span class="ru">«Скачать пакет (5 файлов)»</span></td><td>2 clicks</td></tr>
</tbody></table>
<h3>Visibility by state and role</h3>
<table><thead><tr><th>State</th><th>What the user sees</th></tr></thead><tbody>
<tr><td>No session (guest)</td><td>Only B0, B1 and the error page; the top navigation has no sections; any other address leads to B0.</td></tr>
<tr><td>Signed in from a phone</td><td>Sections <span class="ru">«Загрузка»</span> and <span class="ru">«Задания»</span>; only this phone's jobs (a job of another owner answers «not found»).</td></tr>
<tr><td>Signed in by the test link</td><td>Title <span class="ru">«Эталонные задания»</span>; only the reference jobs; <span class="ru">«Загрузка»</span> is hidden and the upload page redirects to the list.</td></tr>
<tr><td>Loading</td><td>Text with a spinner, announced to screen readers: <span class="ru">«Проверяем вход…»</span>, <span class="ru">«Загружаем задания…»</span>, <span class="ru">«Загружаем отчёт…»</span>.</td></tr>
<tr><td>Empty</td><td>B2: <span class="ru">«Заданий пока нет.»</span> + link to upload; with a filter: <span class="ru">«Заданий с этим статусом нет.»</span> M4: <span class="ru">«Пока нет карт»</span> + where to start.</td></tr>
<tr><td>Error</td><td>Message in place of the content (section 8); a broken page shows B6 with <span class="ru">«К заданиям»</span>.</td></tr>
<tr><td>Job not finished / rejected</td><td>B4 shows the status or the reason; <span class="ru">«Открыть карту»</span> and download appear only for <span class="ru">«готово»</span>; B5 of an unfinished job says <span class="ru">«Просмотр доступен только у готовой карты.»</span></td></tr>
</tbody></table>
<p><b>Naming.</b> The same words in both interfaces and in the business analysis: <span class="ru">съёмка</span>
(capture), <span class="ru">задание</span> (job), <span class="ru">видимая модель</span> (visual mesh),
<span class="ru">опора</span> (collision mesh), <span class="ru">отказ</span> (rejection).</p>
</section>"""

# ------------------------------------------------------------------------------------- 5

SWATCHES = [
    ("#00bfa5", "Accent", "Primary buttons, active filter, zone frame, focus"),
    ("#0f766e", "Accent strong", "Links and accent text on light (5.5:1)"),
    ("#042f2e", "On accent", "Text on accent buttons (6.2:1)"),
    ("#111827", "Text", "Body text (16.7:1 on page)"),
    ("#5b6472", "Text muted", "Secondary text (5.6:1 on page)"),
    ("#f7f8fa", "Page", "Web page background"),
    ("#ffffff", "Surface", "Cards, tables, inputs"),
    ("#e5e7eb", "Border", "Card and table borders"),
    ("#ecfdf5", "Success bg", "With #065f46 text (7.3:1)"),
    ("#fef2f2", "Error bg", "With #991b1b text (7.6:1)"),
    ("#eff6ff", "Info bg", "With #1d4ed8 text (6.2:1)"),
    ("#fff7ed", "Pending bg", "With #c2410c text (4.9:1)"),
    ("#000000", "Camera overlay", "72% black under texts on the camera"),
    ("#4caf50", "Phone success", "Checklist done, on dark"),
    ("#ff9800", "Phone warning", "Warning hints, on dark (9.7:1)"),
    ("#ef5350", "Phone error / record", "Record button, rejection, on dark (6.0:1)"),
]


def style() -> str:
    swatches = "".join(
        f'<div class="swatch"><div style="background:{c}"></div><p><b>{n}</b> <code>{c}</code><br>{u}</p></div>'
        for c, n, u in SWATCHES
    )
    return f"""<section class="section" id="style"><h2>5. Visual style</h2>
<p>Both interfaces share one accent (teal <code>#00bfa5</code>) and the same status colours, so a
job looks the same on the phone and in the browser. The web client follows the system light or dark
theme; the capture app draws its texts on a dark overlay above the camera picture.</p>
<h3>Colour palette</h3><div class="swatches">{swatches}</div>
<p class="small muted">Contrast ratios are WCAG 2.1 values computed for the pair named. In the dark
web theme every text pair is above 6.9:1 (section 12).</p>
<h3>Typography</h3>
<table><thead><tr><th>Role</th><th>Web client (IBM Plex Sans / Mono)</th><th>Capture app (iOS system font, SF)</th></tr></thead><tbody>
<tr><td>Page / screen title</td><td>1.4 rem (22 px), bold</td><td>Result sheet title 28 pt, bold</td></tr>
<tr><td>Body</td><td>1 rem (16 px)</td><td>16 pt (sheet text), 15 pt (facts)</td></tr>
<tr><td>Buttons</td><td>1 rem, bold</td><td>17 pt, bold</td></tr>
<tr><td>Timer during recording</td><td>—</td><td>18 pt, bold, tabular figures</td></tr>
<tr><td>Secondary, table, badge</td><td>0.78–0.92 rem</td><td>14 pt (hints)</td></tr>
<tr><td>Code: job IDs, file names</td><td>IBM Plex Mono 0.9 em</td><td>—</td></tr>
</tbody></table>
<h3>Grid and spacing</h3>
<ul>
<li>Spacing scale 4 · 8 · 16 · 24 · 32 · 64 px (phone constants <code>Spacing</code>; web uses the same steps).</li>
<li>Web: one column, content up to 1180 px wide, paragraphs up to 72 characters; report metrics in a 2-column grid; map view in two columns (scene 1.7 fr, panel 1 fr), one column on narrow screens.</li>
<li>Phone: full-bleed camera, 12–16 px side margins, controls in the bottom third for one-hand use.</li>
<li>Radius 8 px (buttons, alerts), 12 px (cards), pill for badges and filters. Touch targets at least 44 px.</li>
</ul>
<h3>Visual hierarchy rules</h3>
<ul>
<li>One primary (accent) button per screen: the next step of the scenario.</li>
<li>The outcome of a job comes first on the report, before metrics: success, rejection or status.</li>
<li>Errors are red boxes with the reason in words, placed where the problem is (under the drop zone, on the report), never only a colour.</li>
<li>On the camera, one hint at a time; warnings have an orange border and an exclamation mark.</li>
</ul>
</section>"""


# ------------------------------------------------------------------------------------- 6

COMPONENTS = """<section class="section" id="components"><h2>6. Component library</h2>
<p>Components of the web client live in <code>nvc-walk/src/shared/ui</code> and
<code>src/entities</code>; the capture app components in <code>nvc-capture/src/components</code>.
Each component is shown in its states; the same component is never redrawn differently on another
screen.</p>

<div class="comp"><div>Button</div><div class="demo">
<span><span class="btn primary">Отправить в очередь</span><span class="cap">primary</span></span>
<span><span class="btn primary hover">Отправить в очередь</span><span class="cap">hover</span></span>
<span><span class="btn primary focus">Отправить в очередь</span><span class="cap">focus</span></span>
<span><span class="btn primary disabled">Отправить в очередь</span><span class="cap">disabled</span></span>
<span><span class="btn secondary">К списку</span><span class="cap">secondary</span></span>
<span><span class="btn secondary hover">К списку</span><span class="cap">hover</span></span>
</div></div>

<div class="comp"><div>Status badge</div><div class="demo">
<span class="badge queued">в очереди</span><span class="badge running">собирается</span>
<span class="badge success">готово</span><span class="badge fail">отказ</span>
<span class="muted small">text + colour; never colour alone</span></div></div>

<div class="comp"><div>Alert</div><div class="demo" style="display:block">
<div class="alert error">Отказ: Зона 80×80 см не найдена в съёмке: обойди участок ещё раз.</div>
<div class="alert success">Карта собрана · способ построения: слияние глубины LiDAR</div>
<div class="alert info">Статус: собирается. Страница обновится сама.</div>
<span class="cap" style="text-align:left">error = role="alert" (read at once); success and info = role="status"</span></div></div>

<div class="comp"><div>Drop zone</div><div class="demo" style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:6px">
<div><div class="dropzone"><b>Перетащите zip или выберите файл съёмки</b>zip с video.mp4, poses.json…</div><span class="cap">empty</span></div>
<div><div class="dropzone drag"><b>Перетащите zip или выберите файл съёмки</b>zip с video.mp4, poses.json…</div><span class="cap">file dragged over</span></div>
<div><div class="dropzone"><b>Перетащите zip или выберите файл съёмки</b>capture.zip · 90,7 МБ</div><span class="cap">file chosen</span></div>
</div></div>

<div class="comp"><div>Checkbox and progress</div><div class="demo">
<span class="check"><i></i>unchecked</span><span class="check"><i class="on"></i>checked</span>
<span style="width:140px"><span class="progress" style="display:block"><div></div></span><span class="cap">upload progress</span></span>
<span><span class="spinner"></span>Загружаем задания…<span class="cap">loading (role="status")</span></span></div></div>

<div class="comp"><div>Status filter</div><div class="demo"><span class="filters" style="margin:0">
<span class="on">Все</span><span>В очереди</span><span>Собирается</span><span>Готово</span><span>Отказ</span></span>
<span class="muted small">group with label «Фильтр по статусу»; selected = accent</span></div></div>

<div class="comp"><div>Metric tile</div><div class="demo"><span class="metrics" style="margin:0;width:260px">
<div><small>Видимая модель</small><b>10 298</b><small>до 50 000 треугольников</small></div>
<div><small>Опора</small><b>2 557</b><small>25% от видимой модели · до 25%</small></div></span>
<span class="muted small">value with its limit, so the user sees the budget</span></div></div>

<div class="comp"><div>Walk checklist</div><div class="demo"><ul class="steps" style="margin:0">
<li class="done"><i>✓</i>Простоять на опоре 5 с</li><li><i></i>Пройти карту от края до края</li>
<li class="failed"><i>✕</i>Не провалиться сквозь опору</li></ul>
<span class="muted small">todo · done · failed; mark + hidden spoken state («выполнено», «не пройдено»)</span></div></div>

<div class="comp"><div>Phone: record button</div><div class="demo dark">
<span><span class="rec" style="display:inline-flex"></span><span class="cap" style="color:#ddd">«Запись» idle</span></span>
<span><span class="rec stop" style="display:inline-flex"></span><span class="cap" style="color:#ddd">«Стоп» recording</span></span>
<span class="small" style="color:#ddd">accessibility label «Начать или остановить запись AR-съёмки»</span></div></div>

<div class="comp"><div>Phone: checklist and hint</div><div class="demo dark" style="display:grid;grid-template-columns:1fr 1fr;gap:6px">
<div class="checklist" style="margin:0"><div class="ok"><span>✓ Запись 10–30 сек</span><span>14 с</span></div>
<div class="todo"><span>○ Обойдите зону по кругу</span><span>0,21 / 0,28 м</span></div>
<div class="bad"><span>! Оставайтесь в зоне 80×80 см</span><span>0,95 м — слишком широко</span></div></div>
<div><div class="hint" style="margin:0 0 4px">Медленно обойдите зону по кругу, покажите все углы.</div>
<div class="hint warn" style="margin:0"><b>!</b> Вы слишком далеко от зоны — подойдите ближе к квадрату</div></div>
</div></div>

<div class="comp"><div>Phone: result sheet</div><div class="demo" style="background:#f0f0f3">
<span class="muted small">Bottom sheet over the camera: title with icon, one line of explanation,
facts or the reason box, then actions from strongest to weakest: <b>success</b> — «Отправить бандл»
(accent), «Открыть в браузере» (grey), «Переснять» (outlined red); <b>failure</b> — reason box and the
single action «Переснять» (solid red). See M2 and M3.</span></div></div>

<div class="comp"><div>Phone: capture card</div><div class="demo" style="background:#f0f0f3">
<span class="muted small">Title with date, badge «Готова» (green) or «Переснять» (orange), facts line
(duration, frames, LiDAR, floor), actions; «Удалить» asks for confirmation «Удалить «…»? Это нельзя
отменить.» See M4.</span></div></div>
</section>"""

# ------------------------------------------------------------------------------------- 7


def screens() -> str:
    m1 = notes([
        ("Step progress <span class='ru'>Зона · Запись · Обход · Проверка</span>", "Read only. Shows the current of four steps.", "the user always knows how far the capture is from done."),
        ("Tracking <span class='ru'>«AR готов»</span>", "Read only. Changes to <span class='ru'>«Замедлитесь»</span>, <span class='ru'>«Нужна текстура»</span>, <span class='ru'>«AR восстанавливается»</span> with an orange dot.", "explains why the zone frame may jump or vanish."),
        ("Zone frame 0.8 × 0.8 m", "Stays on the floor; the user walks around it.", "a fixed small zone is what makes a capture buildable (research, finding 3)."),
        ("Timer <span class='ru'>«Обход · 0:14 / 0:30»</span>", "Recording stops by itself at 30 s.", "the upper limit is enforced, not just advised."),
        ("Checklist", "Validation while recording: duration 10–30 s; path around the zone ≥ 0.28 m (<span class='ru'>«0,21 / 0,28 м — идите вокруг»</span>); angles ≥ 90° (<span class='ru'>«64 / 90°»</span>); zone ≤ 0.8 m (<span class='ru'>«0,95 м — слишком широко, сузьте зону»</span>). A row turns green with <span class='ru'>«— отлично»</span> when met.", "the same thresholds as the check after recording, so nothing surprises the user."),
        ("Hint", "One hint at a time, the most important. Warning (orange border, «!»): <span class='ru'>«Вы слишком далеко от зоны — подойдите ближе к квадрату»</span>. Recording continues.", "a warning helps to fix the capture without starting over."),
        ("<span class='ru'>«Стоп»</span>", "Stops recording and runs the check: M2 if passed, M3 if not. Label for VoiceOver: <span class='ru'>«Начать или остановить запись AR-съёмки»</span>.", ""),
    ])
    m3 = notes([
        ("Title <span class='ru'>«Лучше переснять»</span>", "Orange icon and the line <span class='ru'>«Запись не годится для сборки карты.»</span> (the recording cannot be built).", "says the outcome first, in words."),
        ("Reason box", "One phrase that names what to do: <span class='ru'>«Нужен обход зоны: пройдите вокруг участка»</span>. Other reasons are listed in table 3.2, A4.", "users of other scanners complain that a failure has no reason (finding 2)."),
        ("<span class='ru'>«Переснять»</span>", "The only action: back to the zone step. Sending is not offered for a failed capture.", "a capture that cannot be built must not waste a server build and the user's time."),
    ])
    b3 = notes([
        ("<span class='ru'>«Загрузка»</span>", "Visible only for a phone session; hidden for the test link.", ""),
        ("Drop zone", "Click opens the file picker (.zip only) or drop a file; shows <span class='ru'>«name · size»</span>.", ""),
        ("Check result", "Before upload the browser reads the zip's list of files: <span class='ru'>«Не хватает: глубина LiDAR.»</span> (parts missing, named), <span class='ru'>«Файл не похож на zip.»</span>, or green <span class='ru'>«Все файлы на месте…»</span>.", "a wrong file is caught in a second instead of after a long upload."),
        ("Consent", "Required: own place or owner's permission, no close-up faces.", "the privacy rule is confirmed where the data is sent."),
        ("<span class='ru'>«Отправить в очередь»</span>", "Disabled until the check passes and the consent is ticked. During upload a progress bar <span class='ru'>«Отправка съёмки»</span>. Server errors appear here: 413 <span class='ru'>«Файл съёмки больше 400 МБ.»</span>, 429 <span class='ru'>«Дождитесь окончания текущих сборок: их уже три.»</span>, network <span class='ru'>«Связь оборвалась. Отправьте съёмку ещё раз.»</span>", "a disabled button with a visible reason prevents an error instead of reporting it."),
        ("<span class='ru'>«Проверить ещё раз»</span>", "Re-runs the check on the chosen file.", ""),
    ])
    b4 = notes([
        ("Title", "Job number, creation time, zone and the note that the size is the sensor's, not rescaled.", ""),
        ("Outcome", "Rejection: red box <span class='ru'>«Отказ: …»</span> with the reason (role=alert). Building: <span class='ru'>«Статус: собирается. Страница обновится сама.»</span> Success: <span class='ru'>«Карта собрана · способ построения: …»</span>.", "the outcome is the first thing on the page."),
        ("No metrics, no map, no download", "A rejected job has no package; a direct file request answers 409 <span class='ru'>«Пакет есть только у готового задания.»</span>", "a broken map is never handed out."),
        ("<span class='ru'>«К списку»</span>", "Back to B2.", ""),
    ])
    b5 = notes([
        ("Scene", "Focusable canvas (Tab); WASD or arrows move the character. Label: <span class='ru'>«Карта с персонажем. Управление клавишами WASD или стрелками.»</span>", ""),
        ("HUD", "Live text (aria-live): <span class='ru'>«на поверхности · 6,4 с»</span>, <span class='ru'>«провалился ниже опоры»</span>, <span class='ru'>«от края до края ✓»</span>.", ""),
        ("Walk checklist", "Stand 5 s, cross edge to edge, do not fall through; each item todo / ✓ / ✕ with a spoken state.", "acceptance is shown as steps the user closes, not as a hidden test."),
        ("Verdict", "Failure: <span class='ru'>«Персонаж провалился сквозь опору — карта не проходит проверку.»</span> Success: <span class='ru'>«Проверка пройдена…»</span>", ""),
        ("Comparison with the place", "Panel <span class='ru'>«Сравнение с местом съёмки»</span>, switch <span class='ru'>«Фото» / «Карта»</span>: the map is drawn from the same camera as the capture photo; <span class='ru'>«Совпадают очертания — карта собрана верно.»</span> (matching outlines mean the map is right).", "users trust a map that they can compare with the real place."),
        ("Character height", "Slider 4–30 cm, only for the view; the package is not changed.", "game scale is chosen by the developer (research, finding 7)."),
        ("<span class='ru'>«Назад к отчёту»</span>", "Back to B4, where the package is downloaded.", ""),
    ])
    return f"""<section class="section" id="screens"><h2>7. Key screens: errors and validation</h2>
<p>Five key screens with mock content, numbered markers and what each interactive element does.
Error texts are quoted as the interface shows them; validation rules are the ones the code applies.</p>
<h3>M1 · Recording (capture app)</h3>
<div class="annotated">{m1_recording(PINS)}{m1}</div>
<h3 class="section">M3 · Capture check failed</h3>
<div class="annotated">{m3_recapture(PINS)}{m3}</div>
<h3>B3 · Upload: parts missing</h3>
<div class="annotated wide">{b3_upload(PINS, 'missing')}{b3}</div>
<h3 class="section">B4 · Report: rejected job</h3>
<div class="annotated wide">{b4_report(PINS, 'fail')}{b4}</div>
<h3>B5 · Map view: walk check failed</h3>
<div class="annotated wide">{b5_walk(PINS, 'fell')}{b5}</div>
</section>"""


# ------------------------------------------------------------------------------------- 8

STATES = f"""<section class="section" id="states"><h2>8. Empty, loading and error states</h2>
<div class="states">
<div><div class="label">B2 · loading</div>{b2_jobs(state='loading')}</div>
<div><div class="label">B2 · empty</div>{b2_jobs(state='empty')}</div>
</div>
<div class="states" style="margin-top:8pt">
<div><div class="label">B2 · no connection</div>{b2_jobs(state='error')}</div>
<div><div class="label">B3 · server refused (three builds running)</div>{b3_upload(state='quota')}</div>
</div>
<div class="states" style="margin-top:8pt">
<div><div class="label">B6 · broken page</div>{b6_error()}</div>
<div><div class="label">M4 · no maps yet</div>{m4_maps(empty=True)}</div>
</div>
<table style="margin-top:10pt"><caption>Table 8.1. States of every screen</caption>
<thead><tr><th>Screen</th><th>Loading</th><th>Empty</th><th>Network / server error</th></tr></thead><tbody>
<tr><td>M1 Scan</td><td><span class="ru">«Запуск AR-камеры…»</span>, <span class="ru">«AR инициализируется — медленно поводите камерой над полом»</span></td><td>—</td><td>AR unavailable: <span class="ru">«AR недоступен»</span>; capture failure: <span class="ru">«Съёмка не удалась.»</span></td></tr>
<tr><td>M2/M3 Check</td><td><span class="ru">«Проверяем качество съёмки…»</span></td><td>—</td><td>Share failed: <span class="ru">«Не удалось поделиться. Попробуйте ещё раз.»</span></td></tr>
<tr><td>M4 My maps</td><td>—</td><td><span class="ru">«Пока нет карт»</span> + <span class="ru">«Перейдите на вкладку «Сканировать», снимите участок и вернитесь сюда.»</span></td><td>Delete failed: <span class="ru">«Не удалось удалить.»</span>; no server address: <span class="ru">«Адрес сервера ещё не записан в приложении.»</span></td></tr>
<tr><td>B1 Confirm</td><td>Button busy while signing in</td><td>—</td><td>Spent link: <span class="ru">«Ссылка уже открыта или истекла…»</span></td></tr>
<tr><td>B2 Jobs</td><td><span class="ru">«Загружаем задания…»</span></td><td><span class="ru">«Заданий пока нет.»</span> / <span class="ru">«Заданий с этим статусом нет.»</span></td><td><span class="ru">«Нет связи с сервисом.»</span>; other: <span class="ru">«Сервис не ответил. Попробуйте ещё раз.»</span></td></tr>
<tr><td>B3 Upload</td><td>Progress bar</td><td>Drop zone hint</td><td>413, 429, 400 texts; <span class="ru">«Связь оборвалась. Отправьте съёмку ещё раз.»</span></td></tr>
<tr><td>B4 Report</td><td><span class="ru">«Загружаем отчёт…»</span>; building jobs update by themselves</td><td>—</td><td><span class="ru">«Задание не найдено.»</span> (404, also for another owner's job)</td></tr>
<tr><td>B5 Map view</td><td>HUD <span class="ru">«загрузка карты»</span></td><td>No photo: <span class="ru">«Кадр съёмки недоступен»</span>; no camera data: photo only</td><td><span class="ru">«Карта не загрузилась.»</span>; unfinished job: <span class="ru">«Просмотр доступен только у готовой карты.»</span></td></tr>
<tr><td>Any page</td><td><span class="ru">«Проверяем вход…»</span></td><td>—</td><td>B6: <span class="ru">«Страница сломалась. Обновите её или вернитесь к списку заданий.»</span></td></tr>
</tbody></table>
</section>"""

# ------------------------------------------------------------------------------------- 9

DECISIONS = """<section class="section" id="decisions"><h2>9. UX decisions and their reasons</h2>
<table><thead><tr><th>#</th><th>Decision</th><th>Why this approach</th><th>Alternative rejected</th></tr></thead><tbody>
<tr><td>D1</td><td>Capture check on the phone before sending</td><td>Users of other scanners learn about a failure after processing and without a reason (finding 2).</td><td>Check only on the server: minutes lost per failed capture.</td></tr>
<tr><td>D2</td><td>Fixed 0.8 × 0.8 m zone frame</td><td>Large spaces, glass and long walls break scans (finding 3); a small zone fits the game-jam use (persona Anya).</td><td>Free-form room scan: more failures, heavy meshes.</td></tr>
<tr><td>D3</td><td>Live checklist with numbers and one hint at a time</td><td>Live feedback is the most praised capture feature (finding 2); several hints at once compete for attention while walking.</td><td>Only a timer: the user cannot see why the capture will fail.</td></tr>
<tr><td>D4</td><td>Every rejection is one phrase that names the next step</td><td>"Unclear why it failed" is the main complaint (finding 2).</td><td>Error codes or technical messages.</td></tr>
<tr><td>D5</td><td>No accounts; the phone issues a one-time browser link; sign-in needs a click</td><td>No registration step; a link sent by someone else cannot sign the browser in by itself.</td><td>E-mail and password: extra step and personal data to store.</td></tr>
<tr><td>D6</td><td>The same capture sent again returns its job</td><td>A dropped connection makes users resend; a second build would waste time and confuse the list.</td><td>Every upload makes a new job.</td></tr>
<tr><td>D7</td><td>Walk check in the browser before download</td><td>Collision is a recurring stumbling block in engines (finding 5); the user sees the map work before importing it.</td><td>Download only; problems found in the engine.</td></tr>
<tr><td>D8</td><td>Metrics shown next to their limits</td><td>Users fight heavy scans (finding 4); a number without its budget does not tell if it is good.</td><td>Raw numbers only.</td></tr>
<tr><td>D9</td><td>Zip checked in the browser before upload; submit disabled until it passes</td><td>Prevents an error instead of reporting it after a 100 MB upload.</td><td>Validate only on the server.</td></tr>
<tr><td>D10</td><td>Consent checkbox at upload</td><td>Privacy rule of the product (no other people's places, no close-up faces) confirmed where data is sent.</td><td>Terms hidden in a footer.</td></tr>
<tr><td>D11</td><td>Character height changes only the view</td><td>Game scale belongs to the developer; the map stays in sensor meters (finding 7).</td><td>Rescaling the map in the service.</td></tr>
<tr><td>D12</td><td>Test link for reference jobs, read only</td><td>Anyone can see the product without a LiDAR phone; upload is hidden so the reference set stays clean.</td><td>Demo account with a password.</td></tr>
</tbody></table>
</section>"""

# ------------------------------------------------------------------------------------ 10

PROTO_PAGES = [
    ("m0", "M0 · Onboarding", m0_onboarding, "First launch. Slides 2–3 («Обойдите по кругу», «Получите карту») are skipped in this prototype.",
     [("Далее / Пропустить", "m1a")]),
    ("m1p", "M1 · Camera access needed", m1_permission, "Alternative A1: the camera was denied.", [("Разрешить камеру", "m1a")]),
    ("m1a", "M1 · Zone found, ready to record", m1_aim, "The zone frame lies on the floor; tap the record button.",
     [("Record button «Запись»", "m1b"), ("Tab «Мои карты»", "m4"), ("Tab «Настройки»", "m5"), ("Camera denied (A1)", "m1p")]),
    ("m1b", "M1 · Recording with a warning", lambda m: m1_recording(m), "Walk around the zone; the hint warns about the distance.",
     [("«Стоп» → check passed", "m2"), ("Check failed (A4)", "m3")]),
    ("m2", "M2 · «Карта готова»", m2_ready, "Check passed.",
     [("«Отправить бандл»", "m4"), ("«Открыть в браузере»", "b1"), ("«Переснять»", "m1a")]),
    ("m3", "M3 · «Лучше переснять»", m3_recapture, "Check failed: the reason and the only action.", [("«Переснять»", "m1a")]),
    ("m4", "M4 · «Мои карты»", m4_maps, "The sent capture is listed.",
     [("«Открыть в браузере»", "b1"), ("«Отправить» (sent before → same job)", "b2"), ("Tab «Сканировать»", "m1a")]),
    ("m5", "M5 · «Настройки»", m5_settings, "White safety square under the map.", [("Tab «Сканировать»", "m1a"), ("Tab «Мои карты»", "m4")]),
    ("b1", "B1 · «Войти в NVC Maps»", b1_confirm, "Opened by the one-time link from the phone.",
     [("«Войти»", "b2"), ("Link already used (B-A1)", "b0")]),
    ("b0", "B0 · Link used or expired", b0_login, "Alternative B-A1.", [("Get a new link on the phone", "m4")]),
    ("b2", "B2 · «Мои задания»", b2_jobs, "Row links open the report, the map, the reason or the status.",
     [("«Отчёт»", "b4"), ("«Карта»", "b5"), ("«Причина»", "b4f"), ("«Статус»", "b4r"), ("«Загрузка»", "b3")]),
    ("b3", "B3 · Upload: parts missing", lambda m: b3_upload(m, "missing"), "The zip lacks the depth frames; submit is disabled.",
     [("«Проверить ещё раз» (with a fixed zip)", "b3ok")]),
    ("b3ok", "B3 · Upload: ready", lambda m: b3_upload(m, "ready"), "Check passed and consent ticked.", [("«Отправить в очередь»", "b4r")]),
    ("b4r", "B4 · Report: building", lambda m: b4_report(m, "running"), "The page updates by itself.",
     [("Build finished", "b4"), ("«К списку»", "b2")]),
    ("b4", "B4 · Report: map built", b4_report, "Metrics against budgets.",
     [("«Открыть карту»", "b5"), ("«К списку»", "b2")]),
    ("b4f", "B4 · Report: rejected", lambda m: b4_report(m, "fail"), "Rejected because of the capture: recapture on the phone.",
     [("«К списку»", "b2"), ("Recapture (scenario 1)", "m1a")]),
    ("b5", "B5 · Walk check passed", lambda m: b5_walk(m, "passed"), "Stood 5 s and crossed the map.",
     [("«Назад к отчёту» → download", "b4"), ("Character falls through (B-A6)", "b5f")]),
    ("b5f", "B5 · Walk check failed", lambda m: b5_walk(m, "fell"), "Alternative B-A6.", [("«Назад к отчёту»", "b4")]),
]


def prototype() -> str:
    pages = [
        """<section class="section" id="prototype"><h2>10. Clickable prototype</h2>
<p>The following pages are a prototype of scenarios 1 and 2 inside this PDF. Buttons and links with
a <span style="outline:2px dashed #6d28d9;outline-offset:1px">dashed violet outline</span> are
clickable and open the next screen; the list beside each screen names every hotspot and the
alternative flows. Open the PDF in a viewer that follows links (Acrobat, Preview, a browser).</p>
<ul>
<li><a href="#p-m0">Start scenario 1: first launch of the capture app (M0)</a></li>
<li><a href="#p-b1">Start scenario 2: sign in from the phone link (B1)</a></li>
<li><a href="#p-b3">Start scenario 3: upload a saved capture (B3)</a></li>
</ul></section>"""
    ]
    for key, title, render, note, hotspots in PROTO_PAGES:
        links = "".join(f'<li><a href="#p-{target}">{label}</a></li>' for label, target in hotspots)
        screen = render(PROTO)
        wide = key.startswith("b")
        layout = (
            f'<div class="browser-proto">{screen}</div><div><p>{note}</p><b>Hotspots</b><ul>{links}</ul>'
            f'<div class="proto-nav"><a href="#prototype">↑ Prototype start</a></div></div>'
        )
        style = ' style="grid-template-columns:1fr"' if wide else ""
        pages.append(f'<section class="proto" id="p-{key}"{style}><div><h3>{title}</h3>{layout if wide else screen}</div>'
                     + ("" if wide else f'<div><p>{note}</p><b>Hotspots</b><ul>{links}</ul>'
                        f'<div class="proto-nav"><a href="#prototype">↑ Prototype start</a></div></div>')
                     + "</section>")
    return "".join(pages)


# ------------------------------------------------------------------------------------ 11

USABILITY = """<section class="section" id="usability"><h2>11. Usability testing</h2>
<p><b>Status: not carried out.</b> The product is not yet ready for a test: there is no build that a
participant could install and use from capture to walk check without the developer's help (section 1,
implementation status). The test is planned for the first build a participant can go through alone;
its results will be added to this section.</p>
<table><caption>Table 11.1. Test plan</caption><tbody>
<tr><th>Goal</th><td>Find where people who match the personas get stuck between the first launch and a downloaded package.</td></tr>
<tr><th>Participants</th><td>5 people: indie developers (persona Anya) and hobbyist world builders (persona Max), each with an iPhone or iPad with LiDAR.</td></tr>
<tr><th>Tasks</th><td>1) Capture the zone and send it (scenario 1). 2) A capture was rejected: find out why and recapture (A4, B-A3). 3) Open the map in the browser, walk it and download the package (scenario 2).</td></tr>
<tr><th>Hypotheses</th><td>H1: participants understand the zone frame without extra explanation. H2: after a rejection they know what to change from the reason text alone. H3: they find the download on the report screen without help.</td></tr>
<tr><th>Metrics</th><td>Task success rate, time on task, number of errors, number of recaptures; problems ranked by how many participants met them and how badly they were blocked.</td></tr>
<tr><th>After the test</th><td>Fix the highest-ranked problems in the prototype and the apps; repeat the failed tasks with new participants.</td></tr>
</tbody></table>
</section>"""

# ------------------------------------------------------------------------------------ 12

A11Y = [
    ("Text contrast ≥ 4.5:1 (WCAG 1.4.3)", "All text pairs of the web palette: 4.9:1 (pending badge) to 17.7:1; dark theme ≥ 6.9:1; phone overlay texts 6.0–21:1.", "met"),
    ("Contrast of controls and focus ≥ 3:1 (1.4.11)", "Buttons and badges pass. The focus ring uses the accent #00bfa5: 7.6:1 on the dark theme, but only 2.3:1 on white. Fix: draw the focus ring with #0f766e (5.5:1) in the light theme.", "partly"),
    ("Not by colour alone (1.4.1)", "Statuses are words in badges (<span class='ru'>«готово», «отказ»</span>); checklist marks ✓ / ✕ plus a spoken state; warnings have «!» and text.", "met"),
    ("Readable fonts and sizes (1.4.4)", "IBM Plex Sans, 16 px body, sizes in rem, so browser zoom and font settings scale the text; the capture app uses the iOS system font, and React Native scales text with the iOS text size setting.", "met"),
    ("Touch target ≥ 44 × 44 px (2.5.5 / Apple HIG; 2.5.8 minimum 24 px)", "Web buttons use <code>--tap-target: 44px</code>; status filter chips and small toggles are 32–36 px (above the 24 px minimum, below 44 px). Phone: cards and sheet buttons at least 44 pt high; record button 88 pt.", "partly"),
    ("Keyboard operation (2.1.1)", "All web forms, links and buttons are native elements; the map canvas takes focus (Tab) and moves with WASD or arrows; the file picker opens from the drop zone label.", "met"),
    ("Visible focus (2.4.7)", "<code>:focus-visible</code> outline 2 px with 2 px offset on every control (contrast fix above).", "met"),
    ("Labels and names (1.3.1, 4.1.2)", "Form controls have labels; groups have names (<span class='ru'>«Фильтр по статусу», «Разделы», «Что показать»</span>); the canvas has a description; 26 accessibility labels in the capture app (record, send, open browser, delete, reshoot).", "met"),
    ("Status messages (4.1.3)", "Loading uses role=status; errors role=alert; walk HUD and checklist are aria-live=polite, so screen readers hear progress without moving focus.", "met"),
    ("Errors identified and described (3.3.1, 3.3.3)", "Every error is a sentence that names the problem and the next step (sections 3 and 8); the upload names the missing parts.", "met"),
    ("Error prevention (3.3.4)", "Submit disabled until the zip check and the consent pass; delete asks for confirmation; sending a capture asks for confirmation.", "met"),
    ("Empty, loading and network states", "Every screen has them (table 8.1).", "met"),
    ("Language of page (3.1.1)", "The web client declares Russian (<code>lang=\"ru\"</code>).", "met"),
    ("Motion (2.3.3)", "No auto-playing animation in the web client; the 3D scene moves only on key presses. <code>prefers-reduced-motion</code> is not handled yet for the onboarding animation of the capture app.", "partly"),
    ("Dark and light themes", "The web client follows the system theme; the phone overlay is always dark for the camera picture.", "met"),
    ("Sound", "The product uses no sound; nothing depends on hearing.", "met"),
]


def a11y() -> str:
    label = {"met": "Met", "partly": "Partly", "no": "Not yet"}
    rows = "".join(
        f'<tr><td>{c}</td><td>{h}</td><td><span class="tag {s}">{label[s]}</span></td></tr>' for c, h, s in A11Y
    )
    return f"""<section class="section" id="a11y"><h2>12. Accessibility checklist</h2>
<p>Based on WCAG 2.1 level AA (the business analysis requires AA for the web client) and Apple's
Human Interface Guidelines for the capture app. Status describes the current code of both apps;
"Partly" items have a named fix.</p>
<table><thead><tr><th>Criterion</th><th>How it is met / evidence</th><th>Status</th></tr></thead><tbody>{rows}</tbody></table>
</section>"""


# ------------------------------------------------------------------------------------- build


def render_diagrams() -> None:
    conf = Path(tempfile.mkdtemp()) / "puppeteer.json"
    conf.write_text(json.dumps({"executablePath": str(CHROME), "args": ["--no-sandbox"]}))
    env = dict(os.environ, PUPPETEER_SKIP_DOWNLOAD="1")
    for source in sorted((HERE / "diagrams").glob("*.mmd")):
        subprocess.run(
            ["npx", "-y", MERMAID_CLI, "-p", str(conf), "-i", str(source),
             "-o", str(source.with_suffix(".svg")), "-b", "white"],
            check=True, env=env, capture_output=True,
        )


def build_html() -> Path:
    parts = [COVER, CONTENTS, ABOUT, research(), SCENARIOS, NAVIGATION, style(), COMPONENTS,
             screens(), STATES, DECISIONS, prototype(), USABILITY, a11y()]
    html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>NVC Maps · UX Design Specification</title><link rel="stylesheet" href="spec.css"></head>
<body>{''.join(parts)}</body></html>"""
    out = HERE / "spec.html"
    out.write_text(html, encoding="utf-8")
    return out


def build_pdf(html: Path) -> None:
    subprocess.run(
        [str(CHROME), "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
         "--virtual-time-budget=15000", f"--print-to-pdf={PDF}", html.as_uri()],
        check=True, capture_output=True,
    )


if __name__ == "__main__":
    if "diagrams" in sys.argv[1:]:
        render_diagrams()
    page = build_html()
    build_pdf(page)
    print(f"{PDF.relative_to(HERE.parents[1])}: {PDF.stat().st_size // 1024} KB")
