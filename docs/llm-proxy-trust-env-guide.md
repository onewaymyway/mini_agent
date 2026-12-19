# LLM 代理开关（trust_env）配置指南

## 概述

mini-agent 的 LLM 请求可以决定是否遵循进程环境或系统里的代理设置：

- **走系统代理**（`trust_env: true`）：读取 `HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY` /
  `NO_PROXY`，以及 Windows / macOS 的系统代理设置。
- **直连**（`trust_env: false`）：忽略上述环境变量和系统代理。

该开关只作用于 LLM provider 的 HTTP 请求（openai 兼容系、anthropic、ollama、nvidia 等）。
web_search、webhook 通知、代理池等其它网络调用不受影响。

> 这里的"系统代理"与 `/proxy` 命令管理的代理池（`llm_use_proxy`，socks5 节点）是两套独立机制。

---

## 配置位置

支持两个文件，都可以按 provider 配置：

| 文件 | 写法 | 说明 |
|------|------|------|
| `agent_config.json` | `llm_network.trust_env` | 全局默认 |
| `agent_config.json` | `llm_network.provider_trust_env.<provider>` | 单个 provider 覆盖 |
| `providers.json` | `providers.<provider>.trust_env` | 单个 provider 覆盖（含 API key 的文件） |
| `providers.json` / `agent_config.json` | `llm_fallback_chain[i].trust_env` | 单条链条目覆盖，最高优先级 |

---

## 优先级（从高到低）

1. 链条目（`llm_fallback_chain[i]`）显式写的 `trust_env`
2. `providers.json` 的 `providers.<provider>.trust_env`
3. `agent_config.json` 的 `llm_network.provider_trust_env.<provider>`
4. `llm_network.trust_env`（全局，显式设置时）
5. provider 内置默认值：`nvidia` 为直连，其余为走系统代理

同一 provider 同时出现在 `providers.json` 和 `agent_config.json` 时，以 `providers.json` 为准。

---

## 示例：全部直连，仅 agnes 走系统代理

`agent_config.json`：

```json
"llm_network": {
  "trust_env": false,
  "provider_trust_env": {
    "agnes": true
  }
}
```

或者把 agnes 的开关写进 `providers.json`（优先级更高）：

```json
"providers": {
  "agnes": {
    "api_keys": ["your-agnes-key"],
    "key_rotation": "round_robin",
    "trust_env": true
  }
}
```

两种写法可以同时存在，此时以 `providers.json` 为准。

---

## 注意事项

- 未配置任何项时，除 nvidia 外所有 provider 都走系统代理，与引入本功能之前的行为一致。
  nvidia 历史上硬编码直连，本次改为读取配置，未配置时仍然直连。
- `/provider switch` 运行时切换到某个 provider 时，同样按上面的优先级解析。
- 修改配置后需要重启 agent（或重新加载配置）才会生效。
- 只写 `providers.json` 中的 `trust_env` 而没有对应的 provider 条目时，不会产生效果，
  请确认该 provider 名与链条目的 `provider` 字段一致。
