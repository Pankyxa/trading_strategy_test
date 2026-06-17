# Парсер позиции SKU в поиске Ozon

Небольшой CLI на Python 3.10+: по запросу и артикулу ищет товар в первых 100 карточках выдачи и печатает JSON.

## Установка

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[test]'
python3 -m playwright install chromium chromium-headless-shell
```

Если Playwright ругается на `Executable doesn't exist` — бинарники ставятся отдельно, команда выше решает.

Для живого Ozon: **VPN выключен**, обычный RU IP. Headless Ozon режет — по умолчанию открывается видимый Chrome. Флаг `--headless` — только для тестов и мока.

### Режим CDP (если Playwright-launch ловит капчу)

Подключение к **обычному Chrome** без баннера `--no-sandbox`.

```bash
/Applications/Google\ Chrome.app/Contents/MacOS/Google\ Chrome \
  --remote-debugging-port=9222 \
  --user-data-dir="$HOME/.ozon-chrome-profile"
```


## Запуск

Один поиск:

```bash
python3 -m ozon_parser --query "свеча зажигания impuls" --sku "1907918869" --cdp
```

Три прогона с паузой 30 сек (часть 2):

```bash
python3 -m ozon_parser --query "провода зажигания ваз 2107" --sku "3927544842" --repeat 3 --interval 30 --cdp
```

Без сети — через свой `--base-url` и `--headless` (см. `tests/fixtures`).

Тесты: `python3 -m pytest`

## Формат JSON

```json
{
  "query": "нож туристический",
  "sku": "123456789",
  "status": "found",
  "position": 17,
  "page": 1,
  "total_checked": 100,
  "timestamp": "2026-03-20T14:30:00"
}
```

`status` добавил сам — по одному `position` не всегда понятно, found это или нет. `timestamp` — локальное время без таймзоны.


## Ограничения

- только топ-100;
- разметка Ozon меняется;
- live = видимый Chrome, без VPN;
- при 403 — короткая ошибка в stderr, код 1.

## Остальные файлы

- [`approach.md`](approach.md) — что пробовал и почему
- [`problem.md`](problem.md) — разбор блокировок Ozon
- [`architecture.md`](architecture.md) — как бы масштабировал до 10k/день
