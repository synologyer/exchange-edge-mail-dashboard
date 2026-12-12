# Exchange Edge Mail Dashboard

Exchange Server 2019 Edge Transport 日志的只读 Web 仪表盘，支持最近 1/7/30 天的收件、发件、拒收、公司外发失败、系统退信、异常发件人和匿名冒充公司域检测。

主要功能：

- 最近 24 小时按小时展示，最近 7/30 天按天展示。
- 将“外部或非可信 IP 使用公司域发件地址”单独标记为“匿名冒充公司域”。
- 自动归类不存在的收件人、内容过滤、SPF/DKIM/DMARC、IP 黑名单和中继限制等拒收原因。
- 显示 SFTP 最近成功同步时间和日志中的最新记录时间。
- 点击记录查看完整详情，并可将当前筛选结果导出为 CSV。
- 使用 SQLite 持久化日志索引，历史文件未改变时不再重复解析。
- “全部日志”分页展示所有已采集原始数据行；无法分类或解析异常的行也会保留。
- 原始事件会结合方向、EdgeSync 连接器、传输代理、SMTP 响应和拒绝原因生成中文结论，避免仅凭 `FAIL` 或 `SENDEXTERNAL` 误判。

## 前提条件

- Docker 主机能访问 Edge 服务器 TCP 22。
- Edge 已启用 Windows OpenSSH Server。
- 准备一个只能读取 Exchange 日志的 Windows 账号。
- 仪表盘含有邮件地址和主题，请勿直接暴露到公网。

## 1. Edge 服务器准备

以管理员身份打开 PowerShell：

```powershell
Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
Start-Service sshd
Set-Service -Name sshd -StartupType Automatic
New-NetFirewallRule -Name OpenSSH-Server-In-TCP -DisplayName 'OpenSSH Server (sshd)' -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22
```

创建专用账号，并仅授予日志目录读取权限（账号名仅为示例）：

```powershell
net user edge_log_reader * /add
Set-LocalUser -Name edge_log_reader -PasswordNeverExpires $true
icacls "C:\Program Files\Microsoft\Exchange Server\V15\TransportRoles\Logs" /grant "edge_log_reader:(OI)(CI)RX"
```

`net user` 会互动询问密码。不要把真实密码写在命令历史中。第二条命令让密码不过期；否则按 Windows 默认策略，密码约 42 天后过期，仪表盘会连不上。

## 2. 创建运行文件

目录结构：

```text
exchange-edge-dashboard/
├── compose.yaml
├── .env
└── secrets/
    └── edge_password.txt
```

`compose.yaml`：

```yaml
services:
  exchange-edge-dashboard:
    image: synologyer/exchange-edge-mail-dashboard:latest
    container_name: exchange-edge-dashboard
    restart: unless-stopped
    ports:
      - "8080:8080"
    environment:
      TZ: ${TZ:-Asia/Shanghai}
      ACCESS_TOKEN: ${ACCESS_TOKEN:-}
      COMPANY_DOMAIN: ${COMPANY_DOMAIN:?set COMPANY_DOMAIN in .env}
      TRUSTED_EXCHANGE_IP: ${TRUSTED_EXCHANGE_IP:?set TRUSTED_EXCHANGE_IP in .env}
      EDGE_HOST: ${EDGE_HOST:?set EDGE_HOST in .env}
      EDGE_PORT: ${EDGE_PORT:-22}
      EDGE_USERNAME: ${EDGE_USERNAME:?set EDGE_USERNAME in .env}
      EDGE_PASSWORD_FILE: /run/secrets/edge_password
      EDGE_LOG_PATH: ${EDGE_LOG_PATH:-/C:/Program Files/Microsoft/Exchange Server/V15/TransportRoles/Logs}
      EDGE_HOST_KEY_SHA256: ${EDGE_HOST_KEY_SHA256:-}
      SFTP_SYNC_SECONDS: ${SFTP_SYNC_SECONDS:-60}
      BACKGROUND_INDEX_SECONDS: ${BACKGROUND_INDEX_SECONDS:-30}
      SFTP_HISTORY_DAYS: ${SFTP_HISTORY_DAYS:-0}
      SNAPSHOT_MAX_AGE_SECONDS: ${SNAPSHOT_MAX_AGE_SECONDS:-300}
      CACHE_SECONDS: ${CACHE_SECONDS:-60}
      MAIL_HOST: ${MAIL_HOST:-}
      MAIL_PORT: ${MAIL_PORT:-22}
      MAIL_USERNAME: ${MAIL_USERNAME:-}
      MAIL_PASSWORD_FILE: ${MAIL_PASSWORD_FILE:-/run/edge-secrets/mail_password.txt}
      MAIL_HOST_KEY_SHA256: ${MAIL_HOST_KEY_SHA256:-}
      MAIL_BACKUP_WARN_DAYS: ${MAIL_BACKUP_WARN_DAYS:-7}
      DATABASE_PATH: ${DATABASE_PATH:-/data/dashboard.db}
    secrets:
      - edge_password
    volumes:
      - ./secrets:/run/edge-secrets:ro
      - ./data:/data

secrets:
  edge_password:
    file: ./secrets/edge_password.txt
```

`.env`：

```dotenv
TZ=Asia/Shanghai
COMPANY_DOMAIN=company.example
TRUSTED_EXCHANGE_IP=192.0.2.10
EDGE_HOST=192.0.2.11
EDGE_PORT=22
EDGE_USERNAME=edge_log_reader
EDGE_LOG_PATH=/C:/Program Files/Microsoft/Exchange Server/V15/TransportRoles/Logs
EDGE_HOST_KEY_SHA256=
SFTP_SYNC_SECONDS=10
BACKGROUND_INDEX_SECONDS=30
SFTP_HISTORY_DAYS=0
CACHE_SECONDS=10
```

- `COMPANY_DOMAIN`：公司真实发件域名，不要带 `@`。
- `TRUSTED_EXCHANGE_IP`：向 Edge 提交公司外发邮件的 Mailbox/Mail 服务器 IP，不是 Edge IP。
- `EDGE_HOST`：Edge 服务器 IP。
- `EDGE_USERNAME`：Windows 日志只读账号。

把只读账号密码写入 `secrets/edge_password.txt`，文件中只放一行密码。

## 3. 启动

```bash
mkdir -p data
chmod 777 data
docker compose pull
docker compose up -d
docker compose ps
docker compose logs --tail=100
```

浏览器打开 `http://<Docker主机IP>:8080`。

更新镜像：

```bash
docker compose pull
docker compose up -d
```

## 访问密钥

仪表盘含有邮件地址、主题和服务器状态，建议设置访问密钥。在 `.env` 所在目录生成并写入：

```bash
echo "ACCESS_TOKEN=$(openssl rand -hex 32)" >> .env
docker compose up -d
```

之后用完整链接打开一次：`https://你的域名/?token=密钥`。页面会自动去掉地址中的密钥，并在此浏览器记住 30 天；没有密钥时，页面和接口都不返回数据。`/api/health` 仍可用于健康检查，但只返回是否正常。

链接等同于密码，只发给需要的人；反向代理或 WAF 的访问日志可能记录首次打开的完整链接。更换 `ACCESS_TOKEN` 并重启容器，所有旧链接和已登录的浏览器立即失效。

## 多 MX / Edge 集群模式

同一个面板可以同时通过 SFTP 读取多台 MX。每台 MX 使用独立账号、密码文件、SSH 指纹和日志路径；页面可按节点筛选，并按邮件标识对跨节点记录去重。

## 邮件队列快照（每台 Edge 单独安装）

邮件队列页读取每台 Edge 在日志目录 `Dashboard/queue-snapshot.json` 生成的快照。首次部署后若尚未安装采集任务，页面会提示“尚未找到队列快照”；不会把采集失败解释为队列为空。队列页不执行远程命令，也不提供队列重试或删除。快照含发件人、收件人、主题和原始错误，请只允许指定日志读取账号读取。

在**每台 Edge 服务器**上，把本仓库 `scripts` 目录的 `Collect-QueueSnapshot.ps1` 和 `Install-QueueCollector.bat` 放进同一目录。以管理员身份打开 **命令提示符（cmd.exe）**，运行：

```bat
cd /d C:\Temp\edge-dashboard-scripts
Install-QueueCollector.bat edge_log_reader
```

如果日志目录不在 Exchange 默认位置，先在该 cmd 窗口执行 `set "EDGE_LOG_ROOT=D:\ExchangeLogs"`；必须与该节点的 `<节点>_LOG_PATH` / `EDGE_LOG_PATH` 指向同一目录。BAT 安装器会先手动采集一次，成功后才提示输入当前管理员账号密码，创建任务 `ExchangeEdgeDashboard-QueueSnapshot`。任务每分钟启动一次，在该分钟内采集最多两次；只读使用本地 `Get-Queue` / `Get-Message`，不加载 `exchange.ps1`，不改 Exchange 设置。读取账号仅获得快照目录的读取权限。安装完成后在 Edge 上检查：

```powershell
Get-ScheduledTaskInfo -TaskName 'ExchangeEdgeDashboard-QueueSnapshot' | Format-List LastRunTime,LastTaskResult
Get-Content 'C:\Program Files\Microsoft\Exchange Server\V15\TransportRoles\Logs\Dashboard\queue-snapshot.json' -Raw -Encoding UTF8 | ConvertFrom-Json | Format-List status,collectedAt,error
```

如果 `status` 不是 `ok`，先查看同一文件的 `error`；任务进程的最后一次输出保存在 `%ProgramData%\ExchangeEdgeDashboardCollector\collector-last-run.log`。更新镜像只更新面板；安装采集脚本和确认每台 Edge 上的定时任务，需要在相应 Windows 服务器上操作。采集脚本默认最多收集 200 条邮件概要，且快照有 8 MB 上限。

升级采集脚本时，先核对并删除旧的 `ExchangeEdgeDashboard-QueueSnapshot` 任务，再把新版 `.ps1` 与 `.bat` 放在同一目录运行安装器；安装器发现同名任务时会停止，不会覆盖。仅更新 Docker 镜像不会替换 Edge 上的脚本。

在 `.env` 中配置：

```dotenv
COMPANY_DOMAIN=company.example
TRUSTED_EXCHANGE_IPS=192.0.2.10,192.0.2.12
EDGE_NODES=mx1,mx2

MX1_HOST=192.0.2.11
MX1_PORT=22
MX1_USERNAME=edge_log_reader
MX1_PASSWORD_FILE=/run/edge-secrets/mx1_password.txt
MX1_HOST_KEY_SHA256=

MX2_HOST=192.0.2.21
MX2_PORT=22
MX2_USERNAME=edge_log_reader
MX2_PASSWORD_FILE=/run/edge-secrets/mx2_password.txt
MX2_HOST_KEY_SHA256=
```

密码分别保存为：

```text
secrets/mx1_password.txt
secrets/mx2_password.txt
```

节点名称会转成大写环境变量前缀，例如 `mx-01` 对应 `MX_01_HOST`。现有单节点 `EDGE_HOST` 配置继续兼容。

## 本地日志挂载模式

如果日志已经通过 SMB 或定时复制到 Docker 主机，可以不设置 `EDGE_HOST`，直接只读挂载：

```bash
docker run -d \
  --name exchange-edge-dashboard \
  --restart unless-stopped \
  -p 8080:8080 \
  -e TZ=Asia/Shanghai \
  -e COMPANY_DOMAIN=company.example \
  -e TRUSTED_EXCHANGE_IP=192.0.2.10 \
  -v /path/to/TransportRoles/Logs:/logs:ro \
  synologyer/exchange-edge-mail-dashboard:latest
```

## Edge 与 Mail 状态（可选，连接 Mail 服务器）

“运行总览”顶部显示三项状态：Edge 能否连接、Mail 能否连接，以及 `Test-EdgeSynchronization` 返回的订阅同步结果。该命令需要在 Mailbox 服务器上运行，因此由 Mail 上的计划任务每 5 分钟运行一次并保存结果，面板再通过 OpenSSH（SFTP）只读取这个文件。面板不在 Mail 上执行命令，专用账号也不需要任何 Exchange 权限。

“连接正常”表示面板能登录该服务器；订阅同步（TCP 50636）正常不代表邮件收发（TCP 25）正常。

1. 在 Mail 服务器以管理员身份打开 PowerShell，启用 OpenSSH，只允许 Docker 主机连接，并创建专用账号：

   ```powershell
   Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
   Start-Service sshd
   Set-Service -Name sshd -StartupType Automatic
   Set-NetFirewallRule -Name OpenSSH-Server-In-TCP -RemoteAddress 192.0.2.50
   net user mail_status_reader * /add
   Set-LocalUser -Name mail_status_reader -PasswordNeverExpires $true
   ```

   `192.0.2.50` 换成 Docker 主机 IP。

2. 把 `scripts` 目录的 `Collect-EdgeSyncStatus.ps1` 和 `Install-EdgeSyncCollector.bat` 放进 Mail 上的同一目录。使用能运行 `Test-EdgeSynchronization` 的域管理员账号，以管理员身份打开 **命令提示符（cmd.exe）** 运行：

   ```bat
   Install-EdgeSyncCollector.bat mail_status_reader
   ```

   安装器先实际检查一次，成功后才创建任务 `ExchangeEdgeDashboard-EdgeSyncStatus`。结果保存在 `%ProgramData%\ExchangeEdgeDashboardStatus\edge-sync.json`。

3. 在 Docker 主机把该账号密码写入 `secrets/mail_password.txt`，在 `.env` 中填写：

   ```dotenv
   MAIL_HOST=192.0.2.10
   MAIL_PORT=22
   MAIL_USERNAME=mail_status_reader
   MAIL_HOST_KEY_SHA256=
   ```

   自己编写的 `compose.yaml` 还需要加入上文示例中的 `MAIL_*` 变量和 `./secrets:/run/edge-secrets:ro` 挂载。

超过 `MAIL_STALE_SECONDS` 没有新结果时显示“数据过期”，不会继续显示“同步正常”。

### Mail 健康状态

同一个采集任务还会检查以下内容，显示在“Mail 健康”页，全部只读：

| 检查 | 命令 | 需要注意 | 异常 |
|---|---|---|---|
| Exchange 服务 | `Test-ServiceHealth` | — | 必需服务未运行 |
| 数据库和备份 | `Get-MailboxDatabase -Status` | 没有完整备份记录，或超过 `MAIL_BACKUP_WARN_DAYS` 天 | 未挂载 |
| 磁盘空间 | `Win32_LogicalDisk` | 剩余低于 15% | 剩余低于 5% |
| Mail 队列 | `Get-Queue` | 有邮件等待重试，或队列已暂停 | — |
| 证书 | `Get-ExchangeCertificate` | 30 天内到期 | 已过期 |

备份时间由 Exchange 记录，只有支持 Exchange 的备份软件才会更新；整机快照之类的备份可能一直显示没有记录，可设 `MAIL_BACKUP_WARN_DAYS=0` 关闭提醒。

从只有订阅同步的版本升级时，以管理员身份在 Mail 上用新版脚本覆盖旧文件即可，不用重建任务：

```powershell
Copy-Item .\Collect-EdgeSyncStatus.ps1 C:\ProgramData\ExchangeEdgeDashboardEdgeSync\Collect-EdgeSyncStatus.ps1 -Force
```

## 主要环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `ACCESS_TOKEN` | 空 | 网站访问密钥，至少 32 个字符；为空时不限制访问，过短时锁定网站 |
| `COMPANY_DOMAIN` | 必填 | 公司发件域名 |
| `TRUSTED_EXCHANGE_IP` | 必填 | 向 Edge 提交外发邮件的 Mail 服务器 IP |
| `TRUSTED_EXCHANGE_IPS` | 多节点时必填 | 可信 Mail 服务器 IP，多个用逗号分隔 |
| `EDGE_NODES` | 空 | MX 节点名称，多个用逗号分隔；为空时使用原单节点配置 |
| `<节点>_HOST` | 多节点时必填 | 对应 MX 的 SFTP 地址，例如 `MX1_HOST` |
| `<节点>_PORT` | `22` | 对应 MX 的 OpenSSH 端口 |
| `<节点>_USERNAME` | 多节点时必填 | 对应 MX 的日志只读账号 |
| `<节点>_PASSWORD_FILE` | 建议设置 | 对应 MX 的密码文件 |
| `<节点>_HOST_KEY_SHA256` | 空 | 对应 MX 的 SSH 主机密钥指纹 |
| `EDGE_HOST` | 空 | Edge SFTP IP；设置后启用 SFTP 模式 |
| `EDGE_PORT` | `22` | Edge OpenSSH 端口 |
| `EDGE_USERNAME` | 空 | Windows 日志只读账号 |
| `EDGE_PASSWORD` | 空 | SFTP 密码；建议使用密码文件 |
| `EDGE_PASSWORD_FILE` | 空 | Docker Secret 密码文件 |
| `EDGE_LOG_PATH` | `/C:/Program Files/.../Logs` | Windows OpenSSH 中的日志路径 |
| `EDGE_HOST_KEY_SHA256` | 空 | 可选的 SSH 主机密钥指纹 |
| `LOG_ROOT` | `/logs` | 本地挂载模式的日志根目录 |
| `SFTP_SYNC_SECONDS` | `60` | 从 Edge 重新检查日志的最小间隔秒数 |
| `BACKGROUND_INDEX_SECONDS` | `30` | 后台检查并更新 SQLite 索引的间隔秒数 |
| `SFTP_HISTORY_DAYS` | `0` | 首次同步历史天数；`0` 表示当前保留的全部日志 |
| `QUEUE_SYNC_SECONDS` | `30` | Docker 从每台 Edge 检查队列快照的间隔秒数 |
| `QUEUE_STALE_SECONDS` | `120` | 超过该秒数的快照显示为过期 |
| `SNAPSHOT_MAX_AGE_SECONDS` | `300` | 没有新日志时，重新计算 1/7/30 天统计的最长间隔秒数 |
| `CACHE_SECONDS` | `60` | 后端缓存秒数 |
| `MAIL_HOST` | 空 | Mail 服务器 IP；为空时不连接 Mail |
| `MAIL_PORT` | `22` | Mail 的 OpenSSH 端口 |
| `MAIL_USERNAME` | 空 | Mail 上只读取同步结果的账号 |
| `MAIL_PASSWORD_FILE` | 空 | Mail 账号密码文件；Compose 示例默认为 `/run/edge-secrets/mail_password.txt` |
| `MAIL_HOST_KEY_SHA256` | 空 | Mail 的 SSH 主机密钥指纹，建议首次连接后填写 |
| `MAIL_STATUS_PATH` | `/C:/ProgramData/ExchangeEdgeDashboardStatus/edge-sync.json` | Mail 上的结果文件 |
| `MAIL_SYNC_SECONDS` | `60` | 读取 Mail 结果的间隔秒数 |
| `MAIL_STALE_SECONDS` | `900` | 超过该秒数没有新结果时标记为数据过期 |
| `MAIL_BACKUP_WARN_DAYS` | `7` | 超过该天数没有完整备份时提醒；`0` 表示不检查备份 |
| `MAX_ROWS` | `10000` | API 最大记录数 |
| `DATABASE_PATH` | `/data/dashboard.db` | SQLite 持久化日志索引路径 |

## 历史日志索引

容器启动后会在后台静默同步所有节点当前保留的日志，把原始索引、统计摘要和已经分类、关联、去重的邮件事件分别保存到 `/data/dashboard.db`。网页读取轻量统计摘要，原始日志和分类事件均按每页 200 条查询，不会在点击 30 天时重新分析或一次传输全部明细。Compose 使用 `./data:/data` 保存数据库：

- 文件未改变时直接查询 SQLite，不重新解析原始日志。
- 当天仍在增长的日志文件发生变化时，只重新索引这些文件。
- 历史日志不变时持续复用数据库索引。
- 后台更新完成后一次性替换页面快照，查询期间不会读到半成品。
- 容器更新或重建后 `./data/dashboard.db` 继续保留。
- “全部日志”直接分页查询原始索引；分类标签显示后台整理后的邮件事件。
- 字段数量不一致、时间无法识别或缺少字段定义的数据行仍会以“解析异常”保存，可在详情中查看原文。

首次启动时数据会随着后台索引逐步出现。`SFTP_HISTORY_DAYS=0` 会同步 Edge 当前仍保留的全部日志；如果历史日志很多，也可以设置具体天数限制首次同步范围。

## 安全说明

- 镜像不内置真实域名、IP、账号或密码。
- 容器只需日志读取权限，不应获得日志写入权限。
- 建议在 Edge 防火墙中将 TCP 22 限制为仅 Docker 主机 IP 可访问。
