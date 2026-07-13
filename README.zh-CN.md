# Offline Compute Node

[English README](README.md)

这是一个面向 Codex 的低 token 消耗 SSH 控制 Skill，同时按单 Skill Plugin 形式打包。它让 D4090 等本地设备上的 Codex 控制仅接入局域网的 POSIX 计算服务器。

远端不需要安装 Codex，不需要登录 ChatGPT，不需要 API key，也不需要访问互联网。远端只需要公钥 SSH、POSIX shell 和常见命令行工具。

## 解决的问题

本地 Codex 可以完成任务设计、失败诊断、脚本修补和最终质量控制；确定性的上传、提交、状态摘要、有限日志提取、备份和断点续跑由本地控制器完成。这样无需人工反复复制日志，也避免每个 SSH 探测动作都触发新的模型推理。

对外只提供六项能力：

| 能力 | 用途 | 是否修改远端状态 |
|---|---|---:|
| `preflight` | 检查 SSH、POSIX 环境、空间、权限和依赖 | 否 |
| `submit` | 打包并启动一个新的唯一任务 | 是，必须先预览 |
| `status` | 返回结构化状态和受限日志尾部 | 否 |
| `debug-bundle` | 在本地生成受限大小的失败证据 ZIP | 否 |
| `patch` | 备份并替换已批准的任务文件 | 是，必须先预览 |
| `resume` | 按 checkpoint 启动下一次 attempt | 是，必须先预览 |

没有任意远端命令执行接口。

## 设计边界

- 远端安装 Codex：不需要
- 远端连接外网：不需要
- SSH 认证：只使用公钥，不保存密码
- 远端系统：POSIX/Linux shell
- 本地依赖：Python 3.10+、OpenSSH 客户端
- Python 依赖：仅标准库
- 远端账户：建议无 sudo 的专用账户
- 原始数据：放在可写任务目录之外，条件允许时只读
- 模型上下文：使用有限 JSON 摘要和失败证据包，不默认读取完整日志

## 安装方式

### 直接安装 Skill

在 Codex 中调用内置安装器：

```text
$skill-installer install https://github.com/Gbighe/offline-compute-node/tree/main/plugins/offline-compute-node/skills/offline-compute-node
```

如果没有立即出现，重启 Codex。使用时显式写 `$offline-compute-node`。

### 手动安装

将以下目录：

```text
plugins/offline-compute-node/skills/offline-compute-node
```

复制到：

- Windows：`%USERPROFILE%\.agents\skills\offline-compute-node`
- Linux、macOS 或 WSL：`~/.agents/skills/offline-compute-node`

### Plugin Marketplace 安装

仓库同时带有单 Skill Plugin 和 marketplace manifest：

```text
codex plugin marketplace add Gbighe/offline-compute-node --ref main
```

然后在 ChatGPT/Codex 桌面端的插件目录中安装 `offline-compute-node`。

## 一次性准备

1. 在 D4090 上配置 SSH 主机别名，例如 `compute-node`。
2. 确认 `ssh compute-node true` 不需要输入密码即可成功。
3. 在服务器上创建一个专用任务根目录，例如 `/srv/remotejob`，并赋予无 sudo 的任务账户写权限。
4. 将 `assets/server.example.json` 复制到本地控制项目并命名为 `server.json`，修改主机别名和远端根目录。
5. 建立包含 `job.json`、`scripts/`、`configs/` 的任务目录。
6. 让 Codex 使用 `$offline-compute-node` 做预检和提交预览。

建议目录：

```text
server-control/
├── server.json
└── jobs/
    └── analysis-001/
        ├── job.json
        ├── scripts/run.sh
        └── configs/
```

## 推荐提示词

```text
使用 $offline-compute-node 对 jobs/analysis-001/job.json 和 server.json 做 preflight，只返回阻断项。
```

```text
使用 $offline-compute-node 预览提交 jobs/analysis-001，不要执行。
```

任务运行中：

```text
使用 $offline-compute-node 查询 analysis-001 一次状态，不要读取完整日志。
```

任务失败时：

```text
使用 $offline-compute-node 为 analysis-001 生成 debug-bundle，并只定位第一个可操作根因。
```

随后按“预览 patch → 人工确认 → 执行 patch → 预览 resume → 人工确认 → 执行 resume”的顺序处理。

## Token 控制逻辑

- 多个 SSH 检查合并成一次结构化调用；
- 限制状态日志的行数和字节数；
- 完整日志保留在远端；
- 只有任务失败后才生成 debug-bundle；
- 使用哈希和文件清单判断变化；
- 状态修改操作必须先预览；
- 不允许 Codex 用大量临时 SSH 命令反复探测。

实际节省比例取决于任务复杂度、模型、会话历史和状态查询频率，本项目不承诺固定百分比。

## 安全模型

该工具不是完整沙盒。提交前仍需审查任务脚本。

控制器会拦截常见系统管理或破坏性顶层命令；不覆盖已有 run ID；不接受上传目录中的符号链接；限制上传和 patch 文件体积；限制 patch 目标；替换前备份旧文件；旧进程存活时拒绝 patch 和 resume。

控制器不会逐行审计上传脚本内部的所有命令。服务器应使用无 sudo 的专用账户，原始数据目录应只读。

安全边界和漏洞报告方式见 [SECURITY.md](SECURITY.md)。

## 许可证

MIT，见 [LICENSE](LICENSE)。
