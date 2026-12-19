# LLM 按 provider 代理开关（trust_env）实施记录

- **对应计划**: `llm_provider_trust_env_plan.md`
- **使用指南**: `docs/llm-proxy-trust-env-guide.md`

---

## 1. 落地的改动

| 文件 | 改动 |
|---|---|
| `src/mini_agent/config/models.py` | `LLMNetworkConfig.trust_env` 默认由 `True` 改为 `None`（未设置）；新增 `provider_trust_env: dict` |
| `src/mini_agent/config/loader.py` | 将 `providers.json` 的 `providers.<name>.trust_env` 折叠进 `llm_network.provider_trust_env`，覆盖 agent_config 的同名值 |
| `src/mini_agent/llm/base.py` | 新增 `PROVIDER_DEFAULT_TRUST_ENV`（`nvidia: false`）；`resolve_trust_env(cfg, provider, item)` 实现五级优先级；`from_app_config` 改用它 |
| `src/mini_agent/llm/client_pool.py` | `_build_llm_config` 传入 provider 与链条目 |
| `src/mini_agent/llm/service.py` | `_chat_override` 按目标 provider 解析，不再复用全局值 |
| `src/mini_agent/agent/llm_control.py` | `switch_to_provider_default` 按目标 provider 解析 |
| `src/mini_agent/llm/providers/nvidia.py` | 去掉硬编码 `trust_env=False`，读取 `config.trust_env`；`verify=False` 保留 |
| `tests/test_llm_network_trust_env.py` | 更新两处默认值断言；新增 provider 级优先级与 nvidia 默认直连用例 |
| `tests/test_nvidia.py` | 该用例显式传入 `trust_env=False`，断言改为"配置决定 trust_env" |
| `docs/llm-proxy-trust-env-guide.md` | 新增使用指南 |
| `providers.json.example` | 增加 `_comment_trust_env` 说明 |
| `providers.json.agnes.example` | agnes 增加 `"trust_env": true` 示例 |
| `next_doc/README.md` | 登记计划与本记录 |

## 2. 与计划的偏差

- 计划中提到"启动时打印每条链条目生效的 trust_env 来源"，本次未实现，留作后续。
- 仓库自带的 `agent_config.json` 中全局值仍为 `false`，未修改；需要 agnes 走代理时，
  在自己的配置中加一行 `provider_trust_env` 即可。

## 3. 验证

- 单元测试：`tests/test_llm_network_trust_env.py`、`tests/test_nvidia.py` 全部通过，
  仅余 2 个 `tool_call` 相关用例失败，在改动前的原始代码上同样失败，与本次改动无关。
- 端到端：用临时项目目录同时放置 `agent_config.json` 与 `providers.json`，经
  `load_config()` 加载后检查：
  - 全局 false，`providers.json` 中 openai / agnes 为 true → 链条目分别为 true、true；
  - 未配置的 nvidia → false；
  - `agent_config` 写 `openai: false` 而 `providers.json` 写 `openai: true` → 结果为 true（providers.json 优先）；
  - override 路径对 agnes 解析为 true、对 anthropic 解析为 false。
- 全量测试与改动前基线对比，见本文末尾的"全量回归"小节。

## 4. 已知限制

- `LLMConfig` 数据类本身的默认值仍为 `True`。直接手动构造 `LLMConfig` 而不经过
  配置加载的代码不会自动套用 nvidia 的内置直连默认值。线上路径（配置加载、链构建、
  override、运行时切换）均经过解析，不受影响。
- 本功能只控制 LLM provider 的 HTTP 请求，不影响 web_search 等其它网络调用。

## 5. 全量回归

在同一环境下分别对改动后的代码和改动前的原始代码运行全部测试（`--continue-on-collection-errors`）：

| | passed | failed | errors |
|---|---|---|---|
| 改动前（原始） | 6768 | 339 | 33 |
| 改动后 | 6770 | 342 | 33 |

- 改动后多出的 3 个失败（`test_skill_propose.py` 的部分用例）与 1 个失败（`test_terminal.py` 的 SIGWINCH 去抖用例）
  在单独运行时两棵树均全部通过，判定为测试间的状态/时序不稳定，与本次改动无关。
- 改动前后相同的失败集合主要来自环境缺失项（如 `pyyaml`、`fastapi` 相关路径）及既有问题，
  本次未扩大其范围。
