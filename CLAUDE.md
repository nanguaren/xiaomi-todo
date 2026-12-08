# xiaoai

## 小米待办工具

本项目提供 `xiaomi-todo` MCP server（`mi_todo_mcp.py`），用于读写用户小米笔记 App 里的「待办」。

当用户表达以下意图时，**必须调用这些工具，不要凭记忆或让用户自己去操作**：

- “记一下 / 加个待办 / 提醒我……” → `todo_add`
- “我还有什么没做 / 看看待办 / 列一下” → `todo_list`
- “这个做完了 / 完成了” → 先用 `todo_list` 找到对应 id，再 `todo_set_done`
- “改一下 / 时间改成……” → `todo_update`
- “删掉” → 先确认，再 `todo_delete`

约定：

- 时间一律使用用户本地时间，格式 `YYYY-MM-DD HH:MM`。
- 不确定 id 时先 `todo_list`，不要猜。
- 删除不可恢复，删除前必须向用户确认。
- 返回是 JSON；失败时读 `error` 字段，不要假装成功。

如果 MCP 不可用，退回 CLI：

```powershell
python mi_todo.py list --all --json
python mi_todo.py add "内容" --remind "2026-12-11 18:00" --json
```
