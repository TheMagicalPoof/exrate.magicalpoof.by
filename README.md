# Курсы банков Минска

[Курсы в JSON](https://exrate.magicalpoof.by/rates.json) для расширения «Конвертер цен BY». Источник — таблица покупки и продажи валют банков в Минске на [Myfin.by](https://myfin.by/currency/minsk).

`updatedAt` — время успешного получения таблицы в миллисекундах Unix. В `banks` для каждого банка указаны идентификатор `id`, название `name` и котировки `rates`. Поле `buy` обозначает покупку валюты банком, `sell` — продажу. Все значения выражены в BYN за **одну** единицу валюты. Котировки Myfin за 100 RUB уже разделены на 100. Для BYN оба значения равны 1.

## Обновление

GitHub Actions запрашивает таблицу каждый час на 17-й минуте UTC. Время запуска зависит от очереди GitHub. После успешной проверки workflow записывает снимок в `public/rates.json` в ветке `main` и публикует содержимое `public/` в GitHub Pages. При ошибке загрузки или проверки предыдущая публикация продолжает обслуживать запросы с исходным `updatedAt`. Ручное обновление доступно в **Actions → Курсы банков Минска → Run workflow**.

## Настройка GitHub Pages

1. В **Settings → Pages → Build and deployment → Source** выберите **GitHub Actions**.
2. Укажите `exrate.magicalpoof.by` в поле **Custom domain**. У DNS-провайдера добавьте CNAME для `exrate` со значением `themagicalpoof.github.io`.
3. Когда GitHub подтвердит DNS и выпустит сертификат, включите **Enforce HTTPS**.

До подключения домена актуальный снимок также доступен [в репозитории](https://raw.githubusercontent.com/TheMagicalPoof/exrate.magicalpoof.by/main/public/rates.json). [Инструкция GitHub по собственным доменам](https://docs.github.com/en/pages/configuring-a-custom-domain-for-your-github-pages-site/managing-a-custom-domain-for-your-github-pages-site)

## Локальный запуск

Понадобится Python 3.10 или новее. Тесты работают на встроенной таблице. Вторая команда загружает реальные данные и обновляет файл.

```sh
python -m unittest -v
python update_rates.py
```
