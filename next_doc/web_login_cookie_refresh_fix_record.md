# 看板刷新后需要重新登录的修复记录

- **现象**：开启 `--require-login` 后，登录成功、侧边栏显示"已登录"，但浏览器里没有
  `mini_agent_web_auth` cookie，刷新页面需要重新登录。
- **涉及文件**：`src/mini_agent/web_auth/gate.py`（看板与其它 Streamlit 应用共用的门禁）

## 根因（两处，均已用真实 Chrome 复现并验证）

1. **写入时机错误（cookie 从未写入）**
   登录成功分支里，`_cookie_set(...)` 写在 `with page.container():` 内部，紧接着执行
   `page.empty()`。同一轮里写 Cookie 的组件被替换掉，从未挂载到浏览器，前端的
   `setItem` 不会执行。
   修复：先记下 `(token, exp)`，在容器外先 `page.empty()`，再调用 `_cookie_set`。

2. **读取时使用了陈旧快照（刷新后读不到 cookie）**
   `CookieManager.__init__` 读取的是 `getAll` 组件的快照，刷新后第一轮为空。
   门禁把 manager 缓存在 `session_state` 里，组件回传后触发的下一轮 rerun 仍复用旧对象，
   永远读不到 cookie。
   修复：每次 `render_login_gate` 运行都重新创建 manager（与看板 `_get_cookie_manager`
   的说明一致）。

## 验证

- 单元测试：`tests/test_web_auth.py`、`tests/test_web_app_login.py`、
  `tests/test_kanban_session_management.py` 共 50 个用例全部通过。
- 真实浏览器（Chrome headless + playwright），隔离的账户目录：
  - 看板（`--require-login`）：登录 → 刷新 → 保持已登录，且无登录表单；全新上下文仍要求登录；
    点击"退出登录"后 cookie 被清除，刷新回到登录页。
  - 最小门禁应用（仅 `require_login`）：同样的刷新结果。
- 对照实验：单独的 `CookieManager.set` 在按钮点击后可以写入；写入后紧接 `st.rerun()` 则不能；
  写入位于随后被 `empty()` 清空的容器内则不能。

## 注意

- 如果部署在 HTTPS 反向代理后面，建议把 `_cookie_set` 的 `secure` 设为 True（当前未设置）。
- 本次只改动门禁的 cookie 时机与读取方式，未改变 token 的签发、会话有效期（12 小时）与校验逻辑。
