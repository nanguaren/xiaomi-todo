# 小米笔记 · 待办 的 AI Agent 工具

把小米笔记 App 里的「待办」变成 agent 可读写的工具：零第三方依赖。

**第一次用请先看 → [使用教程](TUTORIAL.md)**（安装、扫码登录、接入 Claude Code / Cursor、常见问题）。

| 文件 | 作用 |
|---|---|
| `mi_login.py` | 扫码登录一次，之后自动续期 |
| `mi_auth.py` | passToken / serviceToken 登录态管理 |
| `mi_todo.py` | 核心库 + 命令行（人用/agent 直接 shell 调用） |
| `mi_todo_mcp.py` | MCP stdio server（Claude Code、Cursor、Cherry Studio 等客户端直接接入） |
| `agent_tools.py` | 给 function calling 用的工具定义 + 执行器（OpenAI/Anthropic/DeepSeek） |
| `selftest.py` | 只读自检：检查登录态和接口是否可用 |
| `tools_schema.openai.json` | 已导出的 OpenAI 兼容 tools 定义，可直接粘贴 |
| `tools_schema.anthropic.json` | 已导出的 Anthropic tools 定义 |
| `.mcp.json.example` | MCP 配置模板（复制成 `.mcp.json` 后改路径） |

> 非官方接口：是从 `https://i.mi.com/note` 前端 JS 还原的同步 API（`/todo/v1/user/records`），
> 小米可能随时改动。仅建议用于自己的账号、低频调用。

---

## 1. 登录（扫码一次，之后自动续期）

在项目目录下运行（Python 3.8+，无第三方依赖）：

```powershell
python mi_login.py
```

会生成并打开二维码，用小米手机「设置 → 小米账号 → 扫一扫」确认。
凭据保存在同目录的 `.mi_auth.json`（含长期 `passToken`），之后 `serviceToken`
过期时会自动静默续期，不用再扫码。

- 只生成二维码：`python mi_login.py --qr-only`
- 手动续期：`python mi_login.py --refresh`
- `passToken` 最终失效（通常几个月）后，重新扫码即可。

> `.mi_auth.json` 等同于账号权限，不要提交、不要分享。项目已带 `.gitignore`。

备用的临时方式（不推荐长期使用）：

```powershell
$env:MI_SERVICE_TOKEN="..."
$env:MI_USER_ID="..."
```

验证：

```powershell
python mi_todo.py list
```

自检（只读，不会改动数据）：

```powershell
python selftest.py
```

---

## 2. 给 agent 用：MCP（推荐）

### Claude Code

把 `.mcp.json.example` 复制成 `.mcp.json`，把 `args` 里的路径改成 `mi_todo_mcp.py` 的绝对路径，
然后在项目目录下启动 Claude Code，批准该 MCP server 即可。配置里不含任何密钥。

### 其他 MCP 客户端

等价配置：

```json
{
  "mcpServers": {
    "xiaomi-todo": {
      "command": "python",
      "args": ["/absolute/path/to/mi_todo_mcp.py"]
    }
  }
}
```

客户端不需要配置 token：MCP 进程会自动读取同目录的 `.mi_auth.json`，
并且会自己续期。只有想临时覆盖时才在配置的 `env` 里写
`MI_SERVICE_TOKEN`（注意别泄露配置文件）。

### 暴露的工具

| 工具 | 参数 | 说明 |
|---|---|---|
| `todo_list` | `include_done?: bool` | 列出待办，默认只列未完成 |
| `todo_add` | `text`, `remind?`, `subtasks?` | 新建，`remind` 格式 `2026-12-11 18:00` |
| `todo_get` | `id` | 读取单条 |
| `todo_update` | `id`, `text?`, `remind?`, `clear_remind?` | 改文字/提醒 |
| `todo_set_done` | `id`, `done` | 完成/取消完成 |
| `todo_delete` | `id` | 删除（不可恢复） |

返回统一为 JSON 文本：

```json
{
  "ok": true,
  "items": [
    {
      "id": "14669330629066816",
      "localId": 15,
      "syncId": "14669330629066816",
      "text": "买牛奶",
      "done": false,
      "subtasks": [],
      "remindTime": "2026-12-11 18:00",
      "finishTime": null,
      "encrypted": false
    }
  ]
}
```

> `id` 是 int64 的长数字字符串，**原样使用，不要转成数字**——超过 JS 安全整数会丢精度。
> `localId` 只是小米客户端的本地序号，不唯一，不要拿它当 id 用。

失败时 `{ "ok": false, "error": "..." }`，MCP 层 `isError=true`。

### 建议给 agent 的系统提示

```text
你可以通过 xiaomi-todo 工具读写用户的小米待办。
- 用户说“记一下 / 加个待办 / 提醒我…”：调用 todo_add。
- 用户问“我还有什么没做 / 看看待办”：调用 todo_list。
- 用户说“做完了 / 完成了”：先 todo_list 找到对应 id，再 todo_set_done。
- 不确定 id 时先 list，不要猜；删除前必须和用户确认。
- 时间一律使用用户本地时间，格式 YYYY-MM-DD HH:MM。
```

---

## 3. 不用 MCP：CLI + JSON

任何 agent 只要能执行 shell，就可以直接用：

```powershell
python mi_todo.py list --all --json
python mi_todo.py add "周五交报告" --remind "2026-12-11 18:00" --json
python mi_todo.py add "购物" --sub "牛奶" --sub "鸡蛋" --json
python mi_todo.py get 14669330629066816 --json
python mi_todo.py update 14669330629066816 --text "周五交季度报告" --json
python mi_todo.py done 14669330629066816 --json
python mi_todo.py undone 14669330629066816 --json
python mi_todo.py delete 14669330629066816 --json
```

退出码：`0` 成功；`1` 业务/网络错误；`2` 登录态失效。

---

## 4. 交给其他 AI（MCP 之外）

### 4.1 其他 MCP 客户端

同一个 `mi_todo_mcp.py` 可以直接给 Claude Desktop、Cursor、Cherry Studio、Windsurf、Cline 等用：

```json
{
  "mcpServers": {
    "xiaomi-todo": {
      "command": "python",
      "args": ["/absolute/path/to/mi_todo_mcp.py"]
    }
  }
}
```

常见配置位置：

- Claude Desktop：`%APPDATA%\Claude\claude_desktop_config.json`
- Cursor：`%USERPROFILE%\.cursor\mcp.json` 或项目内 `.cursor/mcp.json`
- Cherry Studio：设置 → MCP 服务器 → 添加（选 stdio，命令同上）

正常不需要设置环境变量（读同目录 `.mi_auth.json`）。只有想临时覆盖时才在配置里加
`env`（注意别提交）：

```json
"env": { "MI_SERVICE_TOKEN": "你的token", "MI_USER_ID": "你的userId" }
```

### 4.2 OpenAI / Anthropic / DeepSeek 等函数调用

`agent_tools.py` 已经封装好工具定义和执行器：

```python
import json
import agent_tools

tools = agent_tools.openai_tools()      # Anthropic 用 agent_tools.anthropic_tools()

# 把 tools 传给你的模型；模型返回 tool_calls 后：
result = agent_tools.execute_tool(
    tool_call.function.name,
    tool_call.function.arguments,       # 可以是 JSON 字符串或 dict
)
# result 是 {"ok": true/false, ...}，直接 json.dumps 回给模型
```

不想写代码、只想贴 JSON 的平台，直接用：

- OpenAI / DeepSeek / 通义兼容：`tools_schema.openai.json`
- Anthropic：`tools_schema.anthropic.json`

重新导出：

```powershell
python agent_tools.py openai > tools.openai.json
python agent_tools.py anthropic > tools.anthropic.json
```

### 4.3 只会执行命令的 agent（LangChain、n8n、AutoGPT…）

用 CLI + `--json`，stdout 永远是 JSON：

```powershell
python mi_todo.py list --all --json
python mi_todo.py add "内容" --remind "2026-12-11 18:00" --json
python mi_todo.py done 14669330629066816 --json
```

退出码：`0` 成功；`1` 业务/网络错误；`2` 登录态失效。

> 每个使用者必须用**自己的**小米账号扫码登录（生成自己的 `.mi_auth.json`）；
> 不要把你的凭据文件打包进工具分给别人。

## 5. 已知限制

- **非官方接口**，字段或路径可能随小米前端更新而失效。
- **端到端加密**：如果账号在小米笔记里开启了加密/隐私密码，待办内容会以密文返回（`encrypted: true`），本工具无法解密；这种账号建议改用 Playwright 驱动网页的方式。
- **提醒**：`todo_add(..., remind="YYYY-MM-DD HH:MM")` 会写入与手机端一致的
  `remindType=2 / remindTime / firstRemindTime / expireTime`。但通知由手机上的小米笔记
  在同步后调度，需允许通知、关闭省电限制，不保证准点。目前只支持**单次提醒**，
  每天/每周等重复提醒尚未实现。
- **token 轮换**：`serviceToken` 短则几小时就会失效，但工具会自动用 `.mi_auth.json`
  里的 `passToken` 静默续期（遇到 401 自动重试一次），不用手动换。
  只有 `passToken` 本身失效（通常几个月）时才需要重新 `python mi_login.py` 扫码。
- **同步延迟**：写入后手机端通常几秒内出现；若没出现，可打开一次小米笔记触发同步。
- **频率**：不要高频轮询/批量写，避免触发风控。
- 删除不可恢复；给 agent 用时建议在提示词里要求删除前确认。

## 6. 故障排查

| 现象 | 处理 |
|---|---|
| 提示未登录 / 没有 passToken | 运行 `python mi_login.py` 扫码一次 |
| 登录态无效 / `code 401` | 一般会自动续期；仍失败说明 `passToken` 失效，重新 `python mi_login.py` 扫码 |
| `接口返回的不是 JSON` | 网络被劫持/需要重新登录，检查是否返回了登录页 HTML |
| 排序记录更新失败 | 不影响待办本身，手机端下次同步会自动重排 |
| 中文乱码 | 确保终端为 UTF-8；或直接用 `--json` 交给 agent 解析 |
