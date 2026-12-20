# Civitas на VPS с Ubuntu

Подойдёт обычный VPS с Ubuntu Server 24.04 LTS, доступом по SSH и правами `sudo`. Стартовый ориентир для бота и PostgreSQL на время беты — 2 виртуальных ядра, 2–4 ГБ памяти и 25 ГБ SSD. Проверьте, что хостинг разрешает постоянный процесс и исходящие соединения с Discord. Домен, веб-сервер и отдельная услуга базы данных не требуются.

Используйте чистый VPS. В сетевом экране хостинга оставьте входящий SSH с доверенных адресов. Доступ к PostgreSQL извне не нужен. Файл `compose.vps.yaml` [убирает публикацию порта](https://docs.docker.com/reference/compose-file/merge/#reset-value) и задаёт [автоперезапуск контейнеров](https://docs.docker.com/engine/containers/start-containers-automatically/) после перезагрузки сервера. Обычный запуск на Windows остаётся прежним.

**Сначала определитесь с данными.** Для новой игры нужна пустая база. Чтобы продолжить игру с ПК, перенесите архив PostgreSQL по шагу 4. Файлы проекта и токен не содержат балансы и гражданство. Никогда не запускайте две копии одного бота одновременно.

## 1. Подготовьте VPS

В локальном PowerShell замените `ubuntu` и `203.0.113.10` на имя пользователя и IP из панели хостинга. При первом входе сверьте отпечаток SSH-ключа сервера с данными провайдера.

```powershell
$server = 'ubuntu@203.0.113.10'
ssh $server
```

Дальше команды выполняются **на VPS в Bash**. Если провайдер уже установил Docker Engine и `docker compose version` работает, пропустите установку. Для чистой Ubuntu 24.04 подключите [официальный репозиторий Docker](https://docs.docker.com/engine/install/ubuntu/#install-using-the-apt-repository).

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl openssl nano
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: noble
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
```

Проверьте движок и создайте приватные каталоги. Оставьте окно SSH открытым.

```bash
sudo docker version
sudo docker compose version
install -d -m 700 "$HOME/civitas" "$HOME/civitas-backups"
```

## 2. Передайте проект с ПК

В **новом PowerShell на ПК** задайте адрес VPS ещё раз. Если у вас уже есть готовый архив текущей версии, задайте `$archive` с полным путём к нему и выполните только строку `scp` после настройки `$server`. В архив попадут текущие исходники, в том числе изменения, ещё не отправленные в Git. Реальные файлы `.env`, виртуальное окружение и база данных в него не входят.

```powershell
Set-Location C:\DevProjects\civitas_bot
$server = 'ubuntu@203.0.113.10'
$archive = Join-Path $env:TEMP 'civitas-vps.tar.gz'
tar.exe -czf $archive --exclude=__pycache__ --exclude=*.pyc Dockerfile .dockerignore compose.yaml compose.vps.yaml .env.example config/season1.env pyproject.toml alembic.ini README.md src/civitas migrations docs
if ($LASTEXITCODE -ne 0) { throw 'Не удалось создать архив' }
scp $archive "${server}:civitas/source.tar.gz"
```

На **VPS** распакуйте архив. Создайте `.env` только один раз. Для стандартных имени пользователя и имени БД в шаблоне команды ниже создают случайный пароль и подставляют его в обе нужные строки.

```bash
cd "$HOME/civitas"
umask 077
tar -xzf source.tar.gz
if [ ! -e .env ]; then
  password=$(openssl rand -hex 24) && sed "s/civitas-local/$password/g" .env.example > .env
  unset password
fi
chmod 600 .env
nano .env
```

Заполните токен, ID сервера и назначения участников из [таблицы настроек](13_WINDOWS.md#2-выберите-файл-настроек). При переезде сохраните те же ID игрового сервера и ответственных. Реквизиты БД на новом VPS могут отличаться от домашних. Не меняйте `db:5432` на IP хостинга. Сохраните файл сочетанием `Ctrl+O`, нажмите Enter и выйдите через `Ctrl+X`. Секреты не отправляйте в чат и не добавляйте в Git.

## 3. Подготовьте контейнеры

В **Bash на VPS** объявите функцию для команд проекта. Повторяйте этот блок после каждого нового входа по SSH. Имя проекта `civitas` и набор файлов остаются постоянными.

```bash
cd "$HOME/civitas"
civitas_compose() {
  sudo docker compose -p civitas -f compose.yaml -f compose.vps.yaml \
    --env-file .env --env-file config/season1.env --profile bot "$@"
}
```

Запускайте команды по очереди и при ошибке не продолжайте.

```bash
civitas_compose config --quiet
civitas_compose run --build --rm --no-deps bot python -m civitas --check-config
civitas_compose up -d --wait db
civitas_compose ps
```

Дождитесь `Конфигурация Civitas валидна.` и состояния `healthy` у `db`. Пока запущена только БД. **Для новой игры перейдите к шагу 5**. Убедитесь, что локальный бот остановлен.

## 4. Перенос сохранённой игры с ПК

На ПК выполните [резервное копирование](13_WINDOWS.md#резервная-копия) с прежним проектом и остановленным ботом. В том же PowerShell передайте свежий архив. При необходимости снова задайте `$server`.

```powershell
scp $backup "${server}:civitas-backups/from-pc.dump"
docker compose @civitas exec -T db sh -ec 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT count(*) FROM citizens"'
```

На **VPS** восстановите только собственный архив в **пустую БД до первого запуска миграций**. Посмотрите перечень таблиц. Если есть таблицы приложения, остановитесь и проверьте, какой проект выбрали. Не очищайте существующую базу.

```bash
chmod 600 "$HOME/civitas-backups/from-pc.dump"
civitas_compose exec -T db sh -ec 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "\dt"'
```

Для пустой базы выполните [восстановление одной транзакцией](https://www.postgresql.org/docs/16/app-pgrestore.html). Затем сравните число граждан с результатом на ПК.

```bash
civitas_compose exec -T db sh -ec 'pg_restore --single-transaction --exit-on-error --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < "$HOME/civitas-backups/from-pc.dump"
civitas_compose exec -T db sh -ec 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT count(*) FROM citizens"'
```

При ошибке восстановления не запускайте бота. Сохраните исходную БД и копию на ПК до проверки переноса. Если игроки уже начали играть на VPS, для возврата на ПК потребуется свежая копия с VPS.

## 5. Запуск и проверка

```bash
civitas_compose run --rm bot alembic upgrade head
civitas_compose up -d bot
civitas_compose ps
civitas_compose logs --tail 50 bot
```

Проверьте `/menu` на игровом сервере и [первые действия в Discord](13_WINDOWS.md#4-первые-действия-в-discord). После переноса сверьте ограничения доступа, роли, казну, остатки, имущество и действующие мандаты. Теперь можно закрыть SSH и выключить домашний ПК.

## Обслуживание

После нового подключения объявите `civitas_compose` из шага 3. Для просмотра живого журнала используйте `civitas_compose logs -f --tail 50 bot`. `Ctrl+C` завершает просмотр. Для паузы используйте `civitas_compose stop bot`, для возобновления — `civitas_compose up -d bot`.

## Как обновить бота

Откройте прежнюю папку проекта и объявите `civitas_compose` из шага 3. Сначала сохраните копию на VPS. Выполняйте команды по одной и при ошибке остановитесь. Вынесите защищённую копию за пределы этого сервера. Настройте регулярные резервные копии по [правилам сопровождения](10_OPERATIONS.md#резервные-копии).

```bash
civitas_compose stop bot
umask 077
backup="$HOME/civitas-backups/civitas-$(date -u +%Y%m%d-%H%M%S).dump"
civitas_compose exec -T db sh -ec 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$backup"
civitas_compose exec -T db pg_restore -l < "$backup" > /dev/null
```

Загрузите и распакуйте новую версию по шагу 2, сохранив `.env`. Повторите шаги 3 и 5. Шаг 4 нужен только при переносе. Не удаляйте том `db_data` и не выполняйте `down -v`.
