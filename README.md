# Курсы банков Минска

Запрос `GET https://exrate.magicalpoof.by/` возвращает курсы покупки и продажи валют в банках Минска в формате JSON. Ответ имеет тип `application/json`.

`updatedAt` — время успешного получения основной таблицы в миллисекундах Unix. В `banks` для каждого банка указаны идентификатор `id`, название `name` и котировки `rates`. Банк с отдельной выгрузкой также имеет свой `updatedAt`. Поле `buy` обозначает покупку валюты банком, `sell` — продажу. Все значения выражены в BYN за **одну** единицу валюты. Для BYN оба значения равны 1. Состав валют зависит от банка.

## Обновление

В **Settings → Secrets and variables → Actions** задайте секреты `BANK_RATES_URL` (HTTPS-адрес таблицы) и `BANK_RATES_LAYOUT` (JSON с полями `table_class`, `currency_attr`, `side_attr`, `bank_attr`, `row_attr`, `row_value`). Первый задаёт адрес загрузки, второй описывает разметку таблицы для парсера. Для дополнительных котировок задайте `BANK_EXTRA_FEEDS` (JSON с HTTPS-адресами выгрузок по ключам `belarusbank` и `rrb-bank`). Если основная таблица недоступна, успешные отдельные выгрузки обновляют только свои банки. При нескольких разных котировках в Минске используется меньший курс покупки и больший курс продажи этого банка.

GitHub Actions запрашивает таблицу каждый час на 17-й минуте UTC. Время запуска зависит от очереди GitHub. После успешной проверки workflow записывает JSON в `public/index.html`, который GitHub Pages выдаёт по корневому адресу. При ошибке загрузки или проверки останется последняя успешная публикация с исходным `updatedAt`. Ручной запуск доступен в **Actions → Курсы банков Минска → Run workflow**.

## Настройка домена

1. В **Settings → Pages → Build and deployment → Source** выберите **GitHub Actions**.
2. Укажите `exrate.magicalpoof.by` в поле **Custom domain**. В Cloudflare создайте CNAME `exrate` со значением `themagicalpoof.github.io`.
3. После выпуска сертификата GitHub включите **Enforce HTTPS**. Для обработки ответов в Cloudflare у записи должен быть включён режим **Proxied**.
4. Настройте в Cloudflare правило для корневого пути `/` на хосте `exrate.magicalpoof.by`. Для ответа с кодом `200` оно должно устанавливать HTTP-заголовок `Content-Type` в `application/json; charset=utf-8`.

## Локальный запуск

Понадобится Python 3.10 или новее. Тесты используют встроенную таблицу. Для второй команды задайте переменные окружения `BANK_RATES_URL` и `BANK_RATES_LAYOUT`.

```sh
python -m unittest -v
python update_rates.py
```
