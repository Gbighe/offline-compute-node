# 使用说明

## 适用范围

`offline-compute-node` 让本地 Codex 通过 SSH 控制一台仅接入局域网的 POSIX 计算节点。远端不需要安装 Codex，也不需要访问互联网。对外只提供六项能力：

1. `preflight`：预检
2. `submit`：提交
3. `status`：状态查询
4. `debug-bundle`：失败证据包
5. `patch`：带备份的文件修补
6. `resume`：断点续跑

该 Skill 故意不提供任意远端命令执行接口。

## 环境要求

本地设备：

- Python 3.10 或更高版本
- OpenSSH 客户端，即 `ssh` 和 `scp`
- 已配置 SSH 密钥和主机别名
- 已安装本 Skill 的 Codex CLI、IDE 扩展或桌面端

远端设备：

- Ubuntu、Debian、Rocky Linux、AlmaLinux 等 POSIX 系统
- 局域网内可访问的 `sshd`
- `sh`、`tar`、`nohup`、`date`、`tail`、`wc`、`df`、`du`、`find`、`mkdir`、`mv`、`cp`、`cat`、`kill`
- 预先创建且 SSH 用户可写的任务根目录，例如 `/srv/remotejob`
- 不需要安装 Codex
- 不需要连接互联网

原生 Windows 远端 shell 不属于当前支持范围。Windows 设备只有在 SSH 登录后进入 WSL 或其他 POSIX 环境时才适合使用。

## SSH 配置要求

先在本地配置并测试 SSH 主机别名。Skill 不保存密码、私钥口令或 API 凭据。

建议：

- 主机别名：`compute-node`
- 远端用户：无 sudo 权限的专用账户，例如 `remotejob`
- 身份文件：本地私钥
- 认证方式：公钥认证

本地终端执行 `ssh compute-node true` 时必须直接成功，不能等待输入密码。

## 远端目录边界

远端管理员只需进行一次初始化：创建 `remote_root`，并赋予 SSH 用户写权限。控制器只在其中使用：

- `incoming/`
- `jobs/<run_id>/`
- 每个任务内的 `.ocn/`、`logs/`、`status/`、`work/`、`outputs/`、`checkpoints/`

原始数据应放在该目录之外，条件允许时设为只读。任务上传包只放脚本、配置和小型清单，不放 FASTQ、BAM、大矩阵或完整数据库。

## 本地目录建议

```text
server-control/
├── server.json
└── jobs/
    └── analysis-001/
        ├── job.json
        ├── scripts/
        │   └── run.sh
        └── configs/
```

将 `assets/server.example.json` 复制为 `server.json`；将 `assets/job.example.json` 复制到任务目录并命名为 `job.json`。

## 服务器配置

必须设置：

- `host`：SSH 别名或 `user@host`
- `remote_root`：远端绝对 POSIX 路径

建议按服务器资源修改：

- `min_free_gb`：预检要求的最小剩余空间
- `max_upload_mb`：任务上传包的未压缩总量上限
- `max_patch_mb`：单个修补文件上限
- `max_status_tail_lines`：状态日志最多返回多少行
- `max_status_log_bytes`：状态查询中每份日志的字节上限
- `max_debug_log_bytes`：失败证据包中每份日志的字节上限
- `max_manifest_files`：证据包中文件清单的数量上限
- `patch_allowed_prefixes`：允许修补的任务内路径

`ssh_options` 中应保留 `BatchMode=yes`。密钥或认证失败时会直接报错，不会卡在密码输入。

## 任务定义

必须设置：

- `run_id`：唯一任务编号，只使用字母、数字、点、下划线和连字符
- `command`：单行启动命令，建议仅调用经过审查的脚本，例如 `bash scripts/run.sh`

建议设置：

- `resume_command`：支持 checkpoint 的续跑命令
- `upload_paths`：需要上传的小型目录或文件
- `required_commands`：预检时确认的远端命令
- `expected_outputs`：预期结果的相对路径
- `environment_probes`：环境版本记录命令

控制器会拦截顶层命令中的常见破坏性或系统管理命令。真正的分析逻辑应写进可审查脚本，不要拼成长行 shell 命令。

## 六项能力的调用逻辑

### `preflight`

用于新服务器首次运行、环境变化后复查，或提交任务前确认依赖。结果为一份 JSON，包括密钥认证、系统类型、任务根目录权限、剩余空间和依赖命令。该能力不安装软件、不自动创建特权目录。

### `submit`

先预览，再执行。预览会显示任务编号、实际命令、远端目录、上传文件清单和体积。确认后增加 `--execute`。已有 `run_id` 不会被覆盖。

### `status`

返回结构化状态、进程是否存活、心跳、磁盘摘要、结果文件数量/体积，以及受限长度的 stdout/stderr。不要为了观察进度反复拉取完整日志。

### `debug-bundle`

只在任务失败、状态矛盾或状态摘要不足时使用。它会在本地生成目录和 ZIP。建议依次读取：

1. `summary.json`
2. `stderr.tail.log`
3. `remote-diagnostics.txt`
4. `stdout.tail.log`
5. 必要时再看 `job.redacted.json`

不要把整个 ZIP 内容一次性塞入模型上下文。

### `patch`

只替换 allowlist 中的文件，默认是 `scripts/`、`configs/` 和 `job.json`。先预览本地与远端哈希、文件大小和备份位置，确认后增加 `--execute`。旧文件会保存在 `.ocn/backups/<timestamp>/`。进程仍存活时拒绝修补。

Windows 本地路径中有盘符冒号，因此本地路径和远端相对路径之间使用双冒号：

`D:\work\run.sh::scripts/run.sh`

### `resume`

只有 `job.json` 定义了 `resume_command` 且旧进程不再存活时才执行。先预览下一次 attempt 和续跑命令，确认 checkpoint 后增加 `--execute`。每次 attempt 使用独立日志。

## 推荐的 Codex 提示词

- `使用 $offline-compute-node 对 jobs/analysis-001/job.json 做 preflight，只返回阻断项和处理建议。`
- `使用 $offline-compute-node 预览提交 jobs/analysis-001，不要执行。`
- `使用 $offline-compute-node 查询 analysis-001 一次状态，不要读取完整日志。`
- `使用 $offline-compute-node 为 analysis-001 生成 debug-bundle，并只定位第一个可操作根因。`
- `使用 $offline-compute-node 预览将本地 run.sh 修补到 analysis-001 的 scripts/run.sh，显示哈希和备份位置，不要执行。`
- `使用 $offline-compute-node 预览 analysis-001 的 checkpoint 续跑，先确认旧进程已经停止。`

## Token 控制原则

- 一次结构化调用替代多次探索性 SSH 命令。
- 日常只使用 `status`；失败后才生成 `debug-bundle`。
- 完整日志留在服务器，仅把有限证据交给 Codex。
- 修补相关文件后只进行一次续跑，不反复试探。
- 长时间 debug 后开启新线程，只传递当前任务定义、错误摘要、已接受补丁和下一步。

## 安全边界

控制器不会：

- 提供任意远端 exec；
- 保存 SSH 密码；
- 使用 sudo；
- 安装软件；
- 修改系统服务；
- 挂载磁盘；
- 重启主机；
- 删除远端文件或原始数据；
- 修补 allowlist 之外的路径；
- 覆盖已有 run ID。

顶层命令安全不代表脚本内容一定安全。提交前仍需审查任务脚本。
