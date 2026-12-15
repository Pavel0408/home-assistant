# Источники: Home Assistant, Zigbee и установка

Проверено 15.12.2026. Ниже — первичная документация проектов. Ссылки подтверждают возможности платформы; конкретная установленная прошивка и электрическая схема проверяются отдельно. Проектные решения из основного ТЗ, например интервалы отопления и последовательность пуска, не являются обещаниями этих производителей.

<a id="p01"></a>
## P01. Raspberry Pi и Home Assistant OS

Источник: [официальная установка Home Assistant на Raspberry Pi](https://www.home-assistant.io/installation/raspberrypi/).

Подтверждено: для новой установки рекомендованы HAOS, Raspberry Pi 4/5 от 2 GB RAM и носитель от 32 GB. Это не полный список поддерживаемых плат: Pi 3 64-bit рассмотрен в [P20](#p20). Ethernet к самому Pi рекомендован как более надёжный вариант, но не обязателен: при наличии поддерживаемого Wi-Fi его можно настроить при первоначальной установке через Home Assistant Installer. Запись образа перезаписывает выбранный носитель. Фотографии платы владельца и неизвестные параметры разобраны в [raspberry-pi.md](raspberry-pi.md).

<a id="p02"></a>
## P02. SONOFF BASIC-ZB1GSP в Zigbee2MQTT

Источник: [карта устройства BASIC-ZB1GSP](https://www.zigbee2mqtt.io/devices/BASIC-ZB1GSP.html).

Подтверждены: управление/чтение `state`, `power_on_behavior` со значениями `off`, `on`, `toggle`, `previous`; `inching_control_set` и возможность `DISABLE`; телеметрия `power`, `current`, `voltage`. Для проекта проверяются `power_on_behavior=off` и отключённый inching. Поле `on_time` имеет оговорку о зависимости поддержки от прошивки и не принимается за гарантированный watchdog.

<a id="p03"></a>
## P03. Zigbee2MQTT на Home Assistant OS

Источник: [официальная инструкция Zigbee2MQTT для HA](https://www.zigbee2mqtt.io/guide/installation/03_ha_addon.html).

Описан путь установки через приложение/add-on; на странице указан 64-битный вариант и рекомендация не менее Raspberry Pi 4. Отдельно предупреждается о возможной нестабильности Pi 3 из-за ограниченных ресурсов. Это существенное ограничение выбранного состава HA + MQTT + Z2M, даже если HAOS поддерживает плату. Выбор Z2M в проекте предпочтительный, но существующая интеграция пользователя пока неизвестна.

<a id="p04"></a>
## P04. Резервные копии и восстановление

Источник: [Home Assistant Backups](https://www.home-assistant.io/common-tasks/general/backups/).

Подтверждены создание, перенос и восстановление резервных копий, хранение копии вне самого HA и использование ключа восстановления для зашифрованных копий. Полное восстановление перезаписывает выбранные части текущей установки. Backup может содержать секреты и не предназначен для публичного GitHub.

<a id="p05"></a>
## P05. Проверка конфигурации и CLI HA OS

Источник: [Common tasks — Home Assistant Operating System](https://www.home-assistant.io/common-tasks/os/).

Подтверждены проверка перед перезапуском и команда `ha core check`, а также `ha core info`, обслуживание и создание backup через CLI. Эти команды не являются универсальной процедурой для любого Linux или Home Assistant Container.

<a id="p06"></a>
## P06. Доступность Zigbee-устройств

Источник: [Zigbee2MQTT Device Availability](https://www.zigbee2mqtt.io/guide/configuration/device-availability.html).

Доступность определяется поступлением Zigbee-сообщений; активные и батарейные устройства обрабатываются по-разному. По умолчанию используются разные тайм-ауты, в том числе 25 часов для пассивных устройств. Значение `online` не доказывает свежий температурный отчёт или поток воды.

<a id="p07"></a>
## P07. Последнее сообщение и кэш Zigbee2MQTT

Источник: [Zigbee2MQTT All settings](https://www.zigbee2mqtt.io/guide/configuration/all-settings.html), параметры `advanced.last_seen`, `cache_state`, `cache_state_persistent`, `cache_state_send_on_startup`.

`last_seen` относится к последнему Zigbee-сообщению, а не обязательно к измерению температуры. Публикация может включать сохранённые атрибуты, в том числе при старте. Вывод для реализации: свежесть значения должна подтверждаться контрактом источника данных; получение пакета с кэшированной температурой не обновляет достоверный возраст измерения.

<a id="p08"></a>
## P08. HA `last_reported`

Источник: [New state timestamp State.last_reported](https://contributors.home-assistant.io/blog/2024/03/20/state_reported_timestamp/).

Метка обновляется, когда интеграция записывает состояние, даже если его значение не изменилось. Это помогает отличать обновление от изменения, но не подтверждает само по себе новое физическое измерение: интеграция могла обработать кэш. Ограничения подписки на `state_reported` следует учитывать при реализации собственного компонента.

<a id="p09"></a>
## P09. Режимы и прерывание автоматизаций

Источник: [Home Assistant Automation modes](https://www.home-assistant.io/docs/automation/modes/).

Подтверждены различия `single`, `restart`, `queued`, `parallel`, а также прекращение выполняемых сценариев, ожиданий и выдержек при перезапуске HA. Проекту нужен единый владелец выходов и восстановление из актуального состояния; выбор `restart` без анализа может отменить незавершённый выбег.

<a id="p10"></a>
## P10. Таймеры при перезапуске

Источник: [Home Assistant Timer](https://www.home-assistant.io/integrations/timer/).

Параметр `restore` восстанавливает таймер, однако событие `timer.finished` не воспроизводится после загрузки, если срок истёк во время остановки HA. Для проекта из этого следует необходимость сохранённых абсолютных сроков и проверки просроченных действий при запуске и reconnect.

<a id="p11"></a>
## P11. Восстановление helpers

Источники: [Input boolean](https://www.home-assistant.io/integrations/input_boolean/) и [Input Datetime](https://www.home-assistant.io/integrations/input_datetime/).

Оба типа helpers могут восстанавливать прежние значения; `initial` меняет это поведение. Восстановленный флаг не является подтверждением исправности оборудования после перезапуска. В проекте состояние готовности и сохранённые настройки/сроки должны иметь разные правила восстановления.

<a id="p12"></a>
## P12. Триггеры реагируют на события

Источник: [Home Assistant Automation triggers](https://www.home-assistant.io/docs/automation/trigger/).

Триггер срабатывает на событие или изменение, а не непрерывно пока условие истинно. Поэтому для расписания проекта недостаточно только событий 07:00 и 23:00: после запуска контроллера требуется вычисление текущего интервала и сверка состояния.

<a id="p13"></a>
## P13. Пакеты конфигурации

Источник: [Home Assistant Configuration packages](https://www.home-assistant.io/docs/configuration/packages/).

Пакеты позволяют сгруппировать настройки проекта и подключить их к существующему HA. При объединении конфигурации действуют ограничения уникальности ключей; существующий `configuration.yaml` нельзя заменять шаблоном проекта целиком.

<a id="p14"></a>
## P14. Альтернативный Zigbee-стек ZHA

Источник: [Home Assistant Zigbee Home Automation](https://www.home-assistant.io/integrations/zha/).

ZHA — штатная Zigbee-интеграция HA. Выбор между ней и Z2M делается с учётом уже установленной сети и фактических возможностей устройств. Сведения о поддержке конкретных настроек из каталога Z2M нельзя автоматически переносить на ZHA.

<a id="p15"></a>
## P15. Хранение секретов

Источник: [Home Assistant Storing secrets in YAML](https://www.home-assistant.io/docs/configuration/secrets/).

`!secret` переносит значения в отдельный файл. Это механизм разделения конфигурации, не шифрование. Репозиторий содержит только примеры; настоящие токены, пароли и локальные файлы не публикуются.

<a id="p16"></a>
## P16. MQTT в HA и Zigbee2MQTT

Источники: [Home Assistant MQTT](https://www.home-assistant.io/integrations/mqtt/) и [Zigbee2MQTT MQTT configuration](https://www.zigbee2mqtt.io/guide/configuration/mqtt.html).

Описаны брокер, настройка подключения и обмен MQTT. Для этого проекта отказ от retained-команд управления — требование к реализации: сохранённая команда ON не должна повторно включать котёл при восстановлении соединения. Retained-телеметрия и discovery не считаются свежим подтверждением состояния исполнительного устройства.

<a id="p17"></a>
## P17. Optimistic state и обратное чтение

Источники: [Zigbee2MQTT Devices and Groups](https://www.zigbee2mqtt.io/guide/configuration/devices-groups.html), параметры `optimistic`, `filtered_cache`; [MQTT Topics and Messages](https://www.zigbee2mqtt.io/guide/usage/mqtt_topics_and_messages.html), раздел `/get`.

При `optimistic: true` состояние может обновиться сразу после успешно отправленной команды, без подтверждения самим устройством. При `false` Z2M ждёт отчёт устройства. `/get` позволяет запросить поддерживаемое поле, но возможность чтения определяется конкретной моделью. В проекте optimistic-публикация не считается ACK; подтверждения заново получают после запуска/восстановления связи. Проверка не доказывает механическую циркуляцию насоса.

<a id="p18"></a>
## P18. Сопоставление Raspberry Pi по внешнему виду

Источники: [официальный обзор классических плат](https://www.raspberrypi.com/documentation/computers/sbcs.html),
[Pi 2 Model B](https://www.raspberrypi.com/products/raspberry-pi-2-model-b/),
[Pi 3 Model B](https://www.raspberrypi.com/products/raspberry-pi-3-model-b/).

У старых B-плат есть общие разъёмы: четыре USB, Ethernet, полноразмерный HDMI,
microSD и 40 GPIO. Общий набор не доказывает именно Pi 3. Паспортные 1 GB RAM
Pi 2/3 не являются измерением неизвестного экземпляра на фото. У Pi 2 встречаются
как BCM2836, так и 64-битные BCM2837/BCM2837B0 в разных ревизиях.

<a id="p19"></a>
## P19. Определение модели и ревизии без переустановки

Источник: [Raspberry Pi — revision codes и идентификация через Device Tree](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#raspberry-pi-revision-codes).

Модель проверяют через Device Tree; код `Revision` доступен в `/proc/cpuinfo`.
Для публичного результата достаточно модели/ревизии, без поля `Serial`.
Строка `Hardware: BCM2835` не является надёжным определением фактического процессора.
Команды чтения и различие хоста/контейнера описаны в [профиле Pi](raspberry-pi.md).

<a id="p20"></a>
## P20. Поддерживаемые платы и фактический образ HAOS

Источники: [HAOS — Raspberry Pi](https://contributors.home-assistant.io/os/operating-system/raspberry-pi/),
[список поддерживаемых плат](https://contributors.home-assistant.io/os/operating-system/boards/),
[релиз HAOS 18.5](https://github.com/home-assistant/operating-system/releases/tag/18.5),
[метаданные релиза с именами файлов](https://api.github.com/repos/home-assistant/operating-system/releases/tags/18.5).

Pi 3 Model B/B+ поддерживается как `rpi3_64` / machine `raspberrypi3-64`.
По состоянию на 15.12.2026 стабильный HAOS 18.5 от 06.11.2026 содержит образ
`haos_rpi3-64-18.5.img.xz`; `.raucb` — отдельный пакет обновления.
С HAOS 17 цели сборки только 64-битные; цель Pi 2 удалена, Pi 1 исключена ещё раньше.
Наличие аппаратно 64-битного процессора у отдельных Pi 2 не означает официальную
поддержку платы. Перед развёртыванием повторно проверить релиз и целевой образ.

<a id="p21"></a>
## P21. Прекращение поддержки 32-битных установок HA

Источники: [System architecture](https://www.home-assistant.io/more-info/unsupported/system_architecture/),
[Home Assistant 2025.12](https://www.home-assistant.io/blog/2025/12/03/release-202512/).

Поддержка `armhf`, `armv7` и `i386` окончательно прекращена с 2025.12. Для Pi 3
нужна 64-битная установка; выбор старого 32-битного образа ради экономии памяти
не является поддерживаемым решением. Миграция существующей системы требует резервной копии.

<a id="p22"></a>
## P22. Питание Raspberry Pi

Источник: [Raspberry Pi — Power supply](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#power-supply).

Для Pi 3 официальный ориентир — micro-USB источник 5,1 V / 2,5 A.
Нагрузка зависит от подключённой периферии. Тип гнезда на фото не подтверждает
характеристики блока питания и качество кабеля владельца.

<a id="p23"></a>
## P23. Устройство Raspberry Pi 3 Model B

Источник: [официальный Raspberry Pi Magazine — Raspberry Pi 3: Specs, benchmarks & testing](https://magazine.raspberrypi.com/articles/raspberry-pi-3-specs-benchmarks).

Описаны 64-битный четырёхъядерный процессор 1,2 GHz, 1 GB RAM, радиочасть BCM43438
с Wi-Fi 2,4 GHz и Bluetooth; приведена крупная фотография радиочипа.
Эти сведения помогают сопоставить компоновку на уточняющем снимке владельца,
но не заменяют чтение названия и ревизии его платы. В документации проекта Pi 3 B
записана как предполагаемая модель, паспортная RAM — как условная характеристика этой модели.

<a id="p24"></a>
## P24. Запись локального образа и первое подключение Raspberry Pi

Источники: [официальное руководство Raspberry Pi Imager](https://www.raspberrypi.com/documentation/computers/imager.html#write-an-image-file-from-your-computer),
[Getting started Raspberry Pi](https://www.raspberrypi.com/documentation/computers/getting-started.html).

Подтверждены **OS → Use custom**, поддержка `.img.xz`, выбор накопителя, полное стирание
выбранного носителя, запись с проверкой и безопасное извлечение. Настройки Customisation
доступны только поддерживающим их образам; для локального HAOS не обещать применение
Wi-Fi/SSH-настроек Raspberry Pi OS. Носитель готовят до первого старта, питание подключают
последним. Pi 3 Model B поддерживает Wi-Fi 2,4 GHz; встроенная сетевая установка Imager
относится к более новым моделям и не является выбранным способом для Pi 3.

<a id="p25"></a>
## P25. Первый вход в Home Assistant

Источник: [официальный onboarding Home Assistant](https://www.home-assistant.io/getting-started/onboarding/).

Подтверждены адрес `http://homeassistant.local/`, запасной порт `8123` и доступ по
адресу из роутера; подготовка при первом запуске может занять 20 минут или больше.
В браузере можно создать владельца новой установки либо восстановить резервную копию,
задать местоположение и часовой пояс. Для проекта применяется Europe/Moscow.

<a id="p26"></a>
## P26. Проверенный каталог Home Assistant Installer

Источник: [bundled_manifest() в Home Assistant Installer 1.0.0-beta.3](https://github.com/home-assistant/installer/blob/1.0.0-beta.3/crates/hai-core/src/manifest.rs).

В проверенном исходнике перечислены Raspberry Pi 4 и 5, но нет Pi 3. Это результат
проверки конкретной версии, не обещание неизменности будущего интерфейса. Поддержка
Pi 3 в HAOS отдельно подтверждена [P20](#p20). Поэтому [инструкция владельца](first-start.md)
для подтверждённой Pi 3 использует официальный образ и Raspberry Pi Imager.

<a id="p27"></a>
## P27. Сеть и Wi-Fi после установки HAOS

Источник: [официальная настройка сети Home Assistant](https://www.home-assistant.io/docs/configuration/network/).

В HAOS имя хоста, IP-настройки и Wi-Fi изменяются через **Настройки → Система → Сеть**.
Для первого ввода владельцу предложено сохранить Ethernet до настройки беспроводного
соединения, затем проверить доступ без кабеля. Это не требует Ethernet в щит.

## Использование источников Codex

Перед установкой повторно сверить совместимость с фактическими версиями и прошивками. В отчёте записать протестированные версии, а не бессрочно фиксировать «последнюю» версию по этой странице. Документальные возможности устройства проверить на реальном экземпляре; отсутствие данных о модели розетки или датчика не заполнять предположением.


## Дополнение по полученным устройствам SONOFF — 15.12.2026

Точные модели, источники производителя, карты Zigbee2MQTT и фиксированный снимок
конвертера собраны в [sonoff-device-profiles.md](sonoff-device-profiles.md).
Это дополнение охватывает ZBDongle-E, SNZB-02B и S60ZBTPF, включая различие
между стандартной отчётностью и проектными требованиями к свежести.
