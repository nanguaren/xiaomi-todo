# 使用教程

从零开始，把小米笔记里的「待办」接到 AI 上。全程大约 5 分钟。

---

## 0. 你需要什么

- 一台电脑（Windows / macOS / Linux 都行）
- Python 3.8 或更高版本（`python --version` 能显示版本即可）
- 一部登录了你小米账号的手机（用来扫码）
- 一个支持 MCP 或函数调用的 AI 客户端（Claude Code、Cursor、Cherry Studio 等）

不需要安装任何第三方 Python 包。

---

## 1. 拿到代码

```powershell
git clone https://github.com/<你的用户名>/<仓库名>.git
cd <仓库名>
```

或者直接下载 ZIP 解压，进入文件夹。

后面所有命令都在这个文件夹里执行。

---

## 2. 扫码登录（只做一次）

```powershell
python mi_login.py
```

会发生三件事：

1. 终端打印一个二维码图片的路径；
2. 图片自动打开（没打开就手动打开那个路径）；
3. 用手机「设置 → 小米账号 → 扫一扫」扫描并确认。

看到下面这行就成功了：

```
登录成功，凭据已写入：.../.mi_auth.json
```

### 关于登录态

- 凭据保存在项目目录的 `.mi_auth.json`；
- 里面有一个长期有效的 `passToken`，短期的 `serviceToken` 过期后会自动用它换新的；
- 正常情况下**几个月都不用再扫码**；
- 只有 `passToken` 失效时，才需要重新运行 `python mi_login.py`。

> `.mi_auth.json` 等同于你的账号登录权限。不要发给别人，不要上传，不要提交到 git。
> 项目自带的 `.gitignore` 已经排除了它。

---

## 3. 验证一下

```powershell
python selftest.py
```

成功会打印：

```
OK, records: 3
[ ] 买牛奶  (id=14669330629066816)  remind=2026-12-11 18:00
...
只读自检完成。
```

这个命令是**只读**的，不会修改任何数据。如果提示未登录，回到第 2 步。

也可以直接看列表：

```powershell
python mi_todo.py list
```

---

## 4. 接给 AI 用

### 方式 A：Claude Code（最省事）

1. 把配置模板复制一份：

   ```powershell
   copy .mcp.json.example .mcp.json
   ```

2. 打开 `.mcp.json`，把 `args` 里的路径改成 `mi_todo_mcp.py` 的**绝对路径**：

   ```json
   {
     "mcpServers": {
       "xiaomi-todo": {
         "command": "python",
         "args": ["D:/xiaoai/mi_todo_mcp.py"]
       }
     }
   }
   ```

3. 在这个文件夹里启动 Claude Code，第一次会询问是否信任该 MCP server，选允许。

4. 输入 `/mcp` 应该能看到 `xiaomi-todo` 和 6 个工具。

然后就可以直接说：

> 帮我记一下，周五下午 6 点前交季度报告

### 方式 B：其他 MCP 客户端

Cursor、Cherry Studio、Claude Desktop、Windsurf、Cline 等，配置格式相同：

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

常见配置文件位置：

| 客户端 | 位置 |
|---|---|
| Claude Desktop | `%APPDATA%\Claude\claude_desktop_config.json` |
| Cursor | `%USERPROFILE%\.cursor\mcp.json` 或项目内 `.cursor/mcp.json` |
| Cherry Studio | 设置 → MCP 服务器 → 添加（stdio） |

改完重启客户端。**配置里不需要写 token**，服务会自动读同目录的 `.mi_auth.json`。

### 方式 C：任何能执行命令的 AI / 脚本

用命令行 + `--json`，输出永远是 JSON：

```powershell
python mi_todo.py list --all --json
python mi_todo.py add "周五交报告" --remind "2026-12-11 18:00" --json
python mi_todo.py done 14669330629066816 --json
```

退出码：`0` 成功，`1` 业务或网络错误，`2` 登录态失效。

### 方式 D：写代码调用（OpenAI / Anthropic 函数调用）

```python
import json
import agent_tools

tools = agent_tools.openai_tools()   # Anthropic 用 agent_tools.anthropic_tools()

# 把 tools 传给模型；模型返回 tool_calls 后：
result = agent_tools.execute_tool(
    tool_call.function.name,
    tool_call.function.arguments,
)
print(json.dumps(result, ensure_ascii=False))
```

不想写代码、只想贴 JSON 的平台，直接用 `tools_schema.openai.json`
或 `tools_schema.anthropic.json`。

---

## 5. 日常怎么用

接好 MCP 后，用自然语言就行：

| 你说 | AI 会做 |
|---|---|
| 记一下，明天上午 10 点开会 | `todo_add("开会", remind="2026-12-09 10:00")` |
| 加个待办：买菜，牛奶、鸡蛋 | `todo_add("买菜", subtasks=["牛奶", "鸡蛋"])` |
| 我还有什么事没做 | `todo_list()` |
| 那个报告做完了 | 先 `todo_list()` 找到 id，再 `todo_set_done(id, true)` |
| 把开会改到下午 3 点 | `todo_update(id, remind="... 15:00")` |
| 删掉那条测试 | 先确认，再 `todo_delete(id)` |

命令行也能做同样的事：

```powershell
python mi_todo.py add "买菜" --sub "牛奶" --sub "鸡蛋"
python mi_todo.py list --all
python mi_todo.py update <id> --text "新内容" --remind "2026-12-11 18:00"
python mi_todo.py done <id>
python mi_todo.py undone <id>
python mi_todo.py delete <id>
```

> `id` 是十几位的长数字，**原样复制**，不要转成数字。

---

## 6. 常见问题

| 现象 | 原因 / 处理 |
|---|---|
| 提示「没有 passToken」 | 还没登录，运行 `python mi_login.py` |
| 接口返回 401 | 工具会自动续期一次；仍失败说明 `passToken` 过期，重新扫码 |
| 二维码没弹出来 | 手动打开终端打印的图片路径 |
| 二维码过期 | 默认 5 分钟，重新运行 `python mi_login.py` |
| `python` 找不到 | Windows 试试 `py mi_login.py`，或把 Python 加进 PATH |
| 中文乱码 | 用 `--json` 输出；或把终端编码设为 UTF-8 |
| 手机上没马上出现 | 打开一次小米笔记 App 触发同步，通常几秒内到 |
| 待办显示成密文（`encrypted: true`） | 账号开了笔记加密，本工具无法解密 |

---

## 7. 注意事项

- 这是**非官方接口**，从小米网页前端还原，小米更新后可能失效；
- 只建议用于自己的账号，低频使用，不要批量轮询；
- 删除不可恢复，给 AI 用时建议在提示词里要求「删除前先确认」；
- 不要把 `.mi_auth.json`、`MI_SERVICE_TOKEN` 发给任何人或提交到仓库；
- 每个使用者都要用**自己的**小米账号扫码，不能共用凭据。
