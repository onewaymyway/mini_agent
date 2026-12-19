# LLM provider 级代理开关（trust_env）改进计划

- **版本**: v1.0
- **状态**: 已完成（见 `llm_provider_trust_env_implementation_record.md`）
- **前置**: 全局开关 `llm_network.trust_env` 已存在（见 `config/models.py` 的 `LLMNetworkConfig`）

---

## 0. 背景

全局开关 `llm_network.trust_env` 只能"全部走系统代理"或"全部直连"。实际需求是：
`agnes` 需要走系统代理，其它 provider（openai / anthropic / openrouter / ollama 等）
直连。现状的缺口：

1. `agent_config.json` 中没有按 provider 指定的位置。
2. 只有 `llm_fallback_chain` 的链条目和主链合并路径会读取 per-provider 的值。
   `_chat_override`（`llm/service.py`）、`switch_to_provider_default`
   （`agent/llm_control.py`）两条路径只读全局值。
3. `llm/providers/nvidia.py` 硬编码 `trust_env=False`，完全忽略配置。

## 1. 目标

- `agent_config.json` 可以按 provider 配置代理开关。
- `providers.json` 的 `providers.<name>.trust_env` 同样生效。
- 两处同时配置同一 provider 时，**`providers.json` 优先**。
- nvidia 改为读取配置；未配置时保持现有行为（直连）。
- 所有 LLM 调用路径（主链、override、运行时切换）结果一致。
- 未配置时的默认行为与改动前完全一致（保守、opt-in）。

## 2. 优先级（从高到低）

1. 链条目显式写的 `trust_env`（`llm_fallback_chain[i]`，任一文件）
2. `providers.json` 的 `providers.<name>.trust_env`
3. `agent_config.json` 的 `llm_network.provider_trust_env.<name>`
4. `llm_network.trust_env`（全局，显式配置时生效）
5. provider 内置默认值（目前仅 `nvidia: false`，其余为 `true`）

注意第 4 条：全局默认值由 `True` 改为 `None`（"未设置"）。这样 nvidia 才能区分
"用户没写，用内置默认直连"与"用户显式写了 true"。

## 3. 配置写法

agent_config.json（推荐：全局直连，仅 agnes 走代理）：

```json
"llm_network": {
  "trust_env": false,
  "provider_trust_env": { "agnes": true }
}
```

providers.json（等价写法，且优先级更高）：

```json
"providers": {
  "agnes": { "api_keys": ["..."], "trust_env": true }
}
```

## 4. 代码改动清单

| 文件 | 改动 |
|---|---|
| `config/models.py` | `LLMNetworkConfig.trust_env` 改为 `Optional[bool] = None`；新增 `provider_trust_env: dict` |
| `config/loader.py` | 把 `providers.json` 的 `providers.<name>.trust_env` 折叠进 `llm_network.provider_trust_env`（providers.json 覆盖 agent_config） |
| `llm/base.py` | `resolve_trust_env(cfg, provider=None, item=None)` 实现上述优先级；新增 `PROVIDER_DEFAULT_TRUST_ENV = {"nvidia": False}`；`LLMConfig.from_app_config` 改用新解析 |
| `llm/client_pool.py` | `_build_llm_config` 传入 provider 与 item |
| `llm/service.py` | `_chat_override` 按目标 provider 解析 |
| `agent/llm_control.py` | `switch_to_provider_default` 按目标 provider 解析 |
| `llm/providers/nvidia.py` | 去掉硬编码 `trust_env=False`，读取 `config.trust_env` |

`LLMConfig.trust_env` 的数据类默认值保持 `True`（只影响直接构造 `LLMConfig` 的代码，
与线上行为无关）。

## 5. 测试

- 更新 `tests/test_llm_network_trust_env.py`：默认值断言改为解析结果；新增优先级用例
  （链条目 > providers.json > agent_config provider 映射 > 全局 > 内置默认）。
- 新增 override / 运行时切换路径的 per-provider 用例。
- 更新 `tests/test_nvidia.py`：改为断言"配置决定 trust_env"，并新增 nvidia 内置默认直连用例。

## 6. 文档

- 新增 `docs/llm-proxy-trust-env-guide.md`（面向使用者）。
- 更新 `providers.json.example`、`providers.json.agnes.example`。
- `next_doc/README.md` 索引追加本计划与实施记录。
- 实施完成后补充 `next_doc/llm_provider_trust_env_implementation_record.md`。

## 7. 不做的事

- 不改动 `llm_use_proxy` / 代理池（socks5 节点）机制，它与本计划是两套独立能力。
- 不改动 web_search、webhook 等非 LLM 网络调用。
