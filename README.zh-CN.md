# reliable-ai-jobs

[English](README.md) | 简体中文

[![CI](https://github.com/alanye-hub/reliable-ai-jobs/actions/workflows/ci.yml/badge.svg)](https://github.com/alanye-hub/reliable-ai-jobs/actions/workflows/ci.yml)

一个 FastAPI 参考服务，用来运行耗时长、按次计费的 AI 任务，做到**不重复扣费**、**慢调用不拖垮 API**、**不让 LLM 改动用户的文字**。

## 为什么做这个

我开发并运营着三个微信小程序（AI 配音和视频文案提取）。它们的后端要调用又慢、又不稳定、还要付费的第三方服务。用户在信号差的手机网络下会连点，客户端会重试，供应商会超时，进程也会在任务中途重启。

这个仓库用通用的方式和假的供应商，重新实现了我在这些后端里用到的模式，几分钟就能读完、跑起来、测一遍。生产代码因为包含供应商对接和用户数据，所以不公开。

## 快速开始

```bash
docker compose up --build        # 或者：make dev
```

首次启动会创建一个演示用户（id `1`，1000 积分）。每个任务消耗 40 积分。

```bash
# 提交任务。执行两次：第二次返回同一个任务，只扣一次费。
curl -s localhost:8000/jobs -H 'X-User-Id: 1' -H 'Idempotency-Key: demo-0001' \
  -H 'Content-Type: application/json' \
  -d '{"text": "The storm hit at dawn. By noon the harbor was empty."}'

# 强制让供应商失败：任务失败，积分退回，而且只退一次。
curl -s localhost:8000/jobs -H 'X-User-Id: 1' -H 'Idempotency-Key: demo-0002' \
  -H 'Content-Type: application/json' -d '{"text": "This one fails [tts-fail]."}'

# 余额和流水。credits 始终等于 ledger_total。
curl -s localhost:8000/users/1
```

## 一个任务的流程

```mermaid
sequenceDiagram
    participant C as 客户端
    participant API as FastAPI
    participant DB as SQLite (WAL)
    participant UP as 上游线程池
    C->>API: POST /jobs (Idempotency-Key)
    API->>DB: 重放检查（只读）
    API->>API: 获取合成槽位（满了返回 429，不扣费）
    API->>DB: BEGIN IMMEDIATE：再次检查 key、扣积分、写入任务和流水、COMMIT
    API->>UP: 文本分段 (LLM) + 合成 (TTS)，期间不持有事务
    alt 成功
        API->>DB: 标记成功（仅当仍在运行中）
    else 失败
        API->>DB: 标记失败并退款（仅当尚未退款）
    end
    API-->>C: 任务
```

更多细节：[docs/architecture.md](docs/architecture.md)（英文）。

## 故障场景

| 场景 | 结果 | 测试 |
|---|---|---|
| 客户端用同一个 key 重试 | 返回同一个任务（`200`，`replayed: true`），只扣一次费 | `test_idempotency.py::test_same_key_charges_once_and_returns_the_same_job` |
| 10 个相同请求同时到达 | 一个任务、一次扣费，另外九个是重放 | `test_idempotency.py::test_concurrent_retries_with_one_key_charge_once` |
| 同一个 key，请求体不同 | `409`，不扣费 | `test_idempotency.py::test_same_key_with_a_different_body_is_rejected` |
| 供应商失败 | 任务 `failed`，积分退回，流水里有预扣和退款两条记录 | `test_refunds.py::test_upstream_failure_refunds_the_user` |
| 16 个线程同时触发退款 | 只退一次 | `test_refunds.py::test_refund_happens_exactly_once_under_concurrency` |
| 退款之后才迟到的成功结果 | 被忽略，任务保持失败 | `test_refunds.py::test_settle_after_refund_is_ignored` |
| 任务中途进程被杀 | 下次启动时把它标记失败并退款，只退一次 | `test_refunds.py::test_startup_recovers_jobs_interrupted_by_a_crash` |
| 处理过程中出现意外 bug | 用户拿到退款，错误仍以 `500` 暴露出来 | `test_refunds.py::test_unexpected_bug_still_refunds_but_returns_500` |
| 所有合成槽位都满了 | 返回 `429` 和 `Retry-After`，不扣费 | `test_capacity.py::test_full_service_returns_429_without_charging` |
| 慢任务占满线程 | 使用隔离线程池后 `/health` 依然很快 | `test_capacity.py` |
| 模型丢 id、重复 id、打乱顺序、返回垃圾或报错 | 该批次回退到按句子规则分段，文字不变 | `test_segmentation.py` |

运行方式：`make test`（65 个测试，约 6 秒）。

## 不让模型碰文字

为 TTS 切分长文本需要语义判断，但如果直接让 LLM “把这段文字切开”，它可能会漏字、重复或改写。这里模型从不返回文字：

1. 代码先把文本切成带编号的单元（句子，按中英文标点规则切）。
2. 模型只返回单元 id 的分组：`{"segments": [{"unit_ids": [1, 2]}, {"unit_ids": [3]}]}`。
3. 只有当分组恰好按顺序覆盖每个 id 一次、且不超过长度限制时，代码才接受；否则该批次回退到确定性的按句子边界分组。
4. 最后再检查一遍：拼接后的分段与原文逐字符完全一致。

模型决定在*哪里*断开，代码保证输出的*内容*。见 [ADR 0004](docs/decisions/0004-llm-returns-ids-not-text.md)（英文）。

设置 `LLM_PROVIDER=openai`，并配置 `LLM_BASE_URL`、`LLM_API_KEY` 和 `LLM_MODEL`，就能接入任何 OpenAI 兼容接口。默认是一个确定性的假模型，可以切换失败模式（`FAKE_LLM_BEHAVIOR=drop|reorder|overlong|error|garbage`）。

## 实测：慢调用 vs. 短请求

`make demo` 会把真实服务启动两次，并发发送 60 个任务（假 TTS 会让一个线程阻塞 3 秒），同时每 100 毫秒探测一次 `/health`：

| 模式 | 成功任务 | 总耗时 | /health p50 | /health p95 | /health 最大值 | 流水 |
|---|---|---|---|---|---|---|
| 共用默认线程池 | 60/60 | 6.2 秒 | 74 ms | 2748 ms | 3007 ms | 平衡 |
| 隔离线程池 | 60/60 | 12.2 秒 | 4 ms | 12 ms | 75 ms | 平衡 |

测试环境为 2 vCPU 的 Linux 容器（Python 3.13）。你的数字会不同，可以重新运行 `make demo` 验证。

取舍一目了然：隔离线程池（16 个线程）跑完这批任务比 40 线程的默认池更慢，但短请求从不需要等待。慢任务的吞吐量变成了一个明确的配置（`UPSTREAM_THREADS`），而不是偶然的结果。

## 设计决策

- [0001 先用 WAL 模式的 SQLite](docs/decisions/0001-sqlite-wal-first.md)
- [0002 写事务里不做网络调用](docs/decisions/0002-network-calls-outside-transactions.md)
- [0003 为慢的上游调用单独设线程池](docs/decisions/0003-capacity-pools-for-slow-calls.md)
- [0004 LLM 返回 id，而不是文字](docs/decisions/0004-llm-returns-ids-not-text.md)

（决策记录均为英文。）

## 局限，以及规模变大后我会怎么改

- **单写者。** SQLite 的写入是串行的。这里的事务只有几毫秒，在这个规模下没有问题。当锁等待、恢复时间目标或多节点部署成为瓶颈时，我会迁移到 PostgreSQL，并把它当作一次并发模型的迁移（行锁、`SELECT ... FOR UPDATE` 或条件更新、序列化失败时重试），而不只是换个连接串。
- **限制只在单进程内。** 槽位和线程池都在进程内。多个 worker 进程时各有一份；要做全局上限，需要共享计数器（例如放在 Redis 或数据库里）。
- **同步任务。** 请求会一直等到任务完成。对于更长的任务，我会返回 `202`，让 worker 通过租约和心跳拉取任务。
- **只保证本地。** “只扣一次费”指的是本服务自己的流水，无法阻止供应商对重试请求重复计费；那需要在供应商支持时使用其幂等 key。
- **演示用鉴权。** `X-User-Id` 只是真实鉴权的替身。

## 项目结构

```
app/
  api/            jobs、accounts（演示用）、health
  domain/ledger.py   reserve / settle / fail_and_refund / recover_stale_jobs
  workers/        capacity.py（上游线程池）、slots.py（准入控制）
  segmentation/   units、validate、fallback、segment()
  providers/      假 TTS、假模型 + OpenAI 兼容的分组模型
  db.py           SQLite WAL、表结构、短事务
tests/            65 个测试：幂等、退款、容量、分段
scripts/load_demo.py
docs/             架构文档和决策记录
```

## 背景

作者 Alan Ye，资深 Python 后端工程师。流水、幂等、容量线程池和分段这些模式来自我在生产环境中的小程序后端和我的 AI 内容工作台。启动时的恢复扫描和流水表上的部分唯一索引是在这个参考版本中新增的。

MIT 许可证。
