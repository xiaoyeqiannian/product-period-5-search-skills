# 提醒生成与抑制规则（可复用参考）

本文件给出幂等提醒的精确规则，保证重跑不产生二次推送。

## 1. 提醒键

`reminder_key = case_id + "#" + query + "#" + window.start + "#" + window.end + "#" + stable_key + "#" + classification`

- 统一用 `#` 拼接成**单个字符串**存入每条 `results[].reminder`，并把同一串持久化到 `change_record.reminder_keys`。
- 同一提醒键**最多一条**提醒。

## 2. 抑制规则（哪些不提醒）

| classification | 是否提醒 |
|---|---|
| `new` | 提醒 |
| `version_update` | 提醒（与新发现分开、单列） |
| `correction_or_retraction` | 提醒（与新发现分开、单列） |
| `previously_seen` | **抑制** |
| `uncertain` | **抑制** |

- 同键多来源只提醒一次（合并后按规范键提醒）。
- 已发出的提醒键写入 `change_record.reminder_keys`；重跑同一输入时这些键不再发出 → 零二次推送（幂等）。

## 3. 幂等自检

重跑前后比对：若 `case_id`/`query`/`window`/快照 id/来源指纹任一变化，则这不再是「同一输入」，须在 `status` 或 `change_record` 说明，不得装作同一增量；此时 `rerun_note` 写 `replayable` 或 `non_replayable` 及原因。