---
name: inboxpulse-playbook
description: Правила InboxPulse (SaaS холодных B2B рассылок). Use when the user says InboxPulse, рассылки, прогрев, warmup, bounce, доставляемость, SMTP, лиды, кампания, Ofdata.
---

## Где что

- Код: C:\Users\1-PC\Desktop\PROJECT (FastAPI на Amvera, nurislam). Статус и
  правила проекта: PROJECT\AGENTS.md. План разгона: PROJECT\WARMUP_PLAN.md.

## Железные правила доставляемости

- Прогрев доменов: неделя 1 <=8 холодных писем/день с адреса, далее ramp по
  WARMUP_PLAN (16 -> 24). MAX_SEND_PER_DAY поднимать 60->120 ТОЛЬКО при
  bounce<3% и open>15%.
- Self-warmup движок сам шлёт бытовые диалоги (warmup.py): не мешать ему и
  не дублировать вручную.
- Yandex SMTP разбанен (лимит 120/день), основной канал - SMTP.BZ. Отчёты
  по рассылкам присылать не раньше 10:00 утра по Уфе (UTC+5).
- Автоответ идёт строго с нашего From (не от лида!) - спуфинг чинили в
  imap.py, не трогать обратно. Tracking pixel без /track/open НЕ вставлять.
- Лиды: Ofdata ротация ключей. Bounce-лист чистить перед каждой кампанией.

## Edge cases

- 554 SPAM от Yandex - признак перегрева: снизить дневной лимит вдвое,
  включить WARMUP_MODE, не менять DNS без необходимости.
- Новые домены подключать только с SPF include:spf.smtp.bz + DKIM + DMARC.