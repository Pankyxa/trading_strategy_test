# Блокировки Ozon

Кратко: с чем столкнулся на живых запросах и как отличил одно от другого.

## Симптомы

Вместо JSON:

```
ozon_parser: Ozon blocked the request with HTTP 403 after 3 attempts.
```

или challenge-страница без товаров. В HTML часто «Похоже, нет соединения» и «Выключите VPN» — даже когда VPN выключен.

## Две причины под одной маской

**Гео.** VPN или не-RU IP → 403, challenge, нет `/product/`. Лечится выключением VPN или RU proxy. Stealth не поможет.

**Headless.** RU IP, VPN выкл, но headless Chromium → тот же 403 или та же заглушка. Лечится видимым Chrome (`headless=False`, `channel=chrome`).

Я долго путал второе с первым из-за текста «выключите VPN» на странице.

## Что проверял

С VPN (NL) — всё мертво.

Без VPN, RU IP:

- `requests` — 403
- headless chromium shell — 403
- headless + `channel=chrome` — 403
- **headed + chrome** — 200, товары в HTML

## Рабочий рецепт для локалки

VPN выкл, видимый Chrome, playwright-stealth, ru locale, прогрев через главную, одна сессия на `--repeat`. `--headless` только для мока.

## Почему так не масштабировать

Окно Chrome ~300–800 MB, нужен дисплей. На 10k/день — очередь, воркеры, RU residential proxy.

**Headless+proxy в проде — гипотеза, не проверена в POC.** Локально headless падает даже с RU IP; предполагаю, что residential proxy на сервере снимет и гео, и часть антибот-сигналов. Spike до продакшена — в `architecture.md`.