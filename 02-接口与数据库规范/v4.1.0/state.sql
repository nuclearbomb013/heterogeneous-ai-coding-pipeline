-- 异构 AI 编码管线 V4.1.0 · SQLite 状态机建表脚本
-- 运行约束（针对 Windows + SQLite 3.50.4 / F-DB-01/02/04/06）：
--   1. 所有连接统一设置: PRAGMA journal_mode=WAL; PRAGMA busy_timeout=30000;
--      PRAGMA synchronous=FULL; PRAGMA foreign_keys=ON;
--   2. 所有写事务必须显式 BEGIN IMMEDIATE；
--   3. 在 SQLite < 3.50.7 / 3.51.3 的本机环境，强制由单调度器进程单连接执行写与检查点；
--   4. 备份必须使用 sqlite3.Connection.backup() 在线备份 API，严禁只拷贝主 .db 文件 (F-DB-04/T10)。

-- 1. 根需求计划表：管理准入背压 (F-QTA-07/T23) 与不可重置的总预算/截止时间 (P1-3)
CREATE TABLE IF NOT EXISTS plans (
    plan_id             TEXT PRIMARY KEY,
    title               TEXT NOT NULL,
    admission_state     TEXT NOT NULL CHECK (admission_state IN (
                            'PENDING_ADMISSION', 'ADMITTED', 'PAUSED_BACKPRESSURE', 'COMPLETED', 'NEEDS_HUMAN', 'ABORTED'
                        )),
    fast_path           INTEGER NOT NULL DEFAULT 0 CHECK (fast_path IN (0, 1)),
    fast_path_revoked   INTEGER NOT NULL DEFAULT 0 CHECK (fast_path_revoked IN (0, 1)),
    base_sha            TEXT NOT NULL,
    base_tree_sha       TEXT NOT NULL,
    contract_version    TEXT NOT NULL,
    root_max_attempts   INTEGER NOT NULL CHECK (root_max_attempts >= 1),
    root_attempts_used  INTEGER NOT NULL DEFAULT 0 CHECK (root_attempts_used >= 0),
    root_deadline_at    REAL NOT NULL,
    replan_count        INTEGER NOT NULL DEFAULT 0 CHECK (replan_count >= 0),
    created_at          REAL NOT NULL,
    updated_at          REAL NOT NULL
);

-- 2. 任务卡表：仅负责生产已验证补丁 (PATCH_READY) 或协调 L2 展开，不直接发布候选 (P0-1/F-ORC-01/03)
CREATE TABLE IF NOT EXISTS tasks (
    task_id             TEXT PRIMARY KEY,
    plan_id             TEXT NOT NULL REFERENCES plans(plan_id),
    parent_task_id      TEXT REFERENCES tasks(task_id),   -- NULL=L1；非空=L2 子卡
    depth               INTEGER NOT NULL CHECK (depth IN (1, 2)),
    state               TEXT NOT NULL CHECK (state IN (
                            'PENDING', 'READY', 'WAITING_SUBMISSION', 'DISPATCHING', 'RUNNING',
                            'INGESTING', 'CORE_PRECHECK', 'WAIT_CHILDREN', 'LOCAL_VERIFY',
                            'PATCH_READY', 'STALE_REVERIFY', 'DIAGNOSING', 'DONE', 'NEEDS_HUMAN', 'ABORTED'
                        )),
    risk                TEXT NOT NULL CHECK (risk IN ('routine', 'feature', 'critical')),
    assigned_profile    TEXT NOT NULL,
    strategy            TEXT CHECK (strategy IN ('DIRECT', 'DELEGATE', 'TEMPLATE')),
    strategy_locked     INTEGER NOT NULL DEFAULT 0 CHECK (strategy_locked IN (0, 1)), -- 整批驳回续接时锁定 DIRECT
    current_generation  INTEGER NOT NULL DEFAULT 1 CHECK (current_generation >= 1),   -- 代次递增防旧尝试篡改 (F-DB-05/F-ORC-01)
    active_attempt_id   TEXT,
    deps_json           TEXT NOT NULL,
    dep_digests_json    TEXT NOT NULL DEFAULT '{}',       -- 上游依赖产物摘要，用于反向失效级联 (F-ORC-03/T21)
    reads_json          TEXT NOT NULL,
    writes_json         TEXT NOT NULL,
    path_types_json     TEXT NOT NULL DEFAULT '{}',       -- 文件/目录类型声明防前缀冲突 (F-GIT-09/T05)
    resources_json      TEXT NOT NULL,
    frozen_core_json    TEXT NOT NULL DEFAULT '[]',
    expected_children_json TEXT NOT NULL DEFAULT '{}',    -- {"A": 1, "B": 1} 记录精确成员及当前代次 (F-ORC-01/T17)
    base_sha            TEXT NOT NULL,
    base_tree_sha       TEXT NOT NULL,
    core_sha            TEXT,
    core_tree_sha       TEXT,
    patch_commit_sha    TEXT,
    patch_tree_sha      TEXT,
    patch_digest        TEXT,
    estimated_minutes   INTEGER NOT NULL CHECK (estimated_minutes >= 1),
    local_repairs       INTEGER NOT NULL DEFAULT 0,
    expand_count        INTEGER NOT NULL DEFAULT 0 CHECK (expand_count IN (0, 1)),
    enqueued_at         REAL NOT NULL,
    updated_at          REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_plan_state ON tasks(plan_id, state);
CREATE INDEX IF NOT EXISTS idx_tasks_parent ON tasks(parent_task_id);

-- 3. 尝试级收件与幂等表：实现 P0-3 回调令牌、代次校验、幂等提交与崩溃对账 (T24/F-DB-03/05)
CREATE TABLE IF NOT EXISTS attempts (
    attempt_id          TEXT PRIMARY KEY,
    task_id             TEXT NOT NULL REFERENCES tasks(task_id),
    plan_id             TEXT NOT NULL REFERENCES plans(plan_id),
    generation          INTEGER NOT NULL CHECK (generation >= 1),
    phase               TEXT NOT NULL CHECK (phase IN ('PLAN', 'CODE', 'DIAGNOSE', 'REVIEW', 'COUNTEREXAMPLE')),
    profile             TEXT NOT NULL,
    transport           TEXT NOT NULL CHECK (transport IN ('cli', 'bridge')),
    session_id          TEXT NOT NULL,
    identity_trust      TEXT NOT NULL CHECK (identity_trust IN ('controller_verified', 'human_declared')),
    handoff_dir         TEXT NOT NULL UNIQUE,             -- .orch/attempts/<attempt_id>/
    worktree_path       TEXT,
    expected_base_tree  TEXT NOT NULL,
    contract_hash       TEXT NOT NULL,
    pid                 INTEGER,
    runner_session_ref  TEXT,                             -- CLI 服务端会话 ID，用于 F-CLI-06/08 归属核验
    outcome             TEXT NOT NULL CHECK (outcome IN (
                            'PREPARED', 'WAITING_SUBMISSION', 'RUNNING', 'COMPLETED',
                            'WAITING_HUMAN', 'FAILED', 'UNKNOWN', 'TIMED_OUT', 'STALE_LATE', 'CONFLICT_REJECTED'
                        )),
    content_sha256      TEXT,                             -- 首次接收结果哈希，用于幂等重放 vs 冲突拒收
    result_tree_sha     TEXT,                             -- 控制器固化计算得到的不可变结果树
    receipt_seq         INTEGER UNIQUE,                   -- 单调收件序号，用于在线备份对账 (F-DB-04)
    receipt_json        TEXT,                             -- 幂等返回原收据
    started_at          REAL NOT NULL,
    heartbeat_at        REAL NOT NULL,
    expires_at          REAL NOT NULL,
    finished_at         REAL,
    duration_sec        REAL,
    error_excerpt       TEXT
);

CREATE INDEX IF NOT EXISTS idx_attempts_task_gen ON attempts(task_id, generation);
CREATE INDEX IF NOT EXISTS idx_attempts_outcome ON attempts(outcome);

-- 4. 唯一交付组装、审核与签核表：解决 P0-1/P0-4/F-ORC-01/F-GIT-10/T24 唯一组装与显式人工签核
CREATE TABLE IF NOT EXISTS deliveries (
    delivery_id         TEXT PRIMARY KEY,
    plan_id             TEXT NOT NULL REFERENCES plans(plan_id),
    delivery_generation INTEGER NOT NULL DEFAULT 1 CHECK (delivery_generation >= 1),
    state               TEXT NOT NULL CHECK (state IN (
                            'COLLECTING', 'ASSEMBLING', 'INTEGRATION_VERIFY',
                            'WAIT_REVIEW_QUOTA', 'REVIEWING', 'COUNTEREXAMPLE_VERIFY',
                            'WAIT_HUMAN_APPROVAL', 'ELIGIBLE', 'DELIVERED', 'NEEDS_HUMAN', 'SUPERSEDED'
                        )),
    assembler_claim_id  TEXT UNIQUE,                      -- 条件更新选出的唯一组装者令牌 (P0-1/T24)
    manifest_json       TEXT NOT NULL,                    -- 冻结的成员列表 [{"task_id","generation","patch_tree_sha"}]
    manifest_digest     TEXT NOT NULL,
    required_base_sha   TEXT NOT NULL,                    -- 预期目标基线 SHA，最后一跳合入前必验 (F-GIT-10/T04)
    candidate_sha       TEXT,
    candidate_tree_sha  TEXT,
    evidence_digest     TEXT,                             -- SHA-256 绑定全部证据
    author_sessions_json TEXT NOT NULL DEFAULT '[]',      -- 全量写者会话集合，禁止任何作者投票 (F-AGT-07/T15)
    review_rounds       INTEGER NOT NULL DEFAULT 0,
    ce_self_fix         INTEGER NOT NULL DEFAULT 0,
    human_approved      INTEGER NOT NULL DEFAULT 0 CHECK (human_approved IN (0, 1)),
    created_at          REAL NOT NULL,
    updated_at          REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_deliveries_plan_state ON deliveries(plan_id, state);

-- 5. 三类解耦资源租约表：计算槽 / 文件与资源写锁 / 软硬额度占位（强制带所有者+尝试+代次谓词 F-DB-05）
CREATE TABLE IF NOT EXISTS leases (
    lease_id            TEXT PRIMARY KEY,
    kind                TEXT NOT NULL CHECK (kind IN (
                            'compute_slot', 'file_write', 'file_read', 'resource_lock', 'quota_soft', 'quota_hard'
                        )),
    target_key          TEXT NOT NULL,                    -- 如 slot:go:1 / path:src/a.py / res:port:8000 / pool:go:rolling
    owner_task_id       TEXT NOT NULL REFERENCES tasks(task_id),
    owner_attempt_id    TEXT NOT NULL,
    owner_generation    INTEGER NOT NULL CHECK (owner_generation >= 1),
    reserved_points     REAL NOT NULL DEFAULT 0 CHECK (reserved_points >= 0),
    dedup_key           TEXT UNIQUE,                      -- 用于防止软转硬双扣与并发重复预约 (F-QTA-05/T25)
    expires_at          REAL NOT NULL,
    released_at         REAL
);

CREATE INDEX IF NOT EXISTS idx_leases_active ON leases(kind, target_key) WHERE released_at IS NULL;

-- 6. 订阅池多窗口本地账本：确保所有必需窗口原子扣减与全失败回滚 (F-QTA-04/05/T16/T25/T26)
CREATE TABLE IF NOT EXISTS quota_windows (
    pool                TEXT NOT NULL,                    -- go / astra / neon
    window_name         TEXT NOT NULL,                    -- rolling / weekly / monthly
    status              TEXT NOT NULL CHECK (status IN ('ok', 'rate_limited', 'unknown', 'paused_billing')),
    used_percent        INTEGER CHECK (used_percent IS NULL OR (used_percent >= 0 AND used_percent <= 100)),
    remaining_points    REAL NOT NULL DEFAULT 0 CHECK (remaining_points >= 0),
    soft_reserved       REAL NOT NULL DEFAULT 0 CHECK (soft_reserved >= 0),
    hard_reserved       REAL NOT NULL DEFAULT 0 CHECK (hard_reserved >= 0),
    use_balance_enabled INTEGER CHECK (use_balance_enabled IN (0, 1)), -- 1 或 NULL 时严格订阅模式暂停自动派单 (F-QTA-06)
    observed_at         REAL NOT NULL,
    PRIMARY KEY (pool, window_name)
);

-- 7. 证据表：落库所有门禁、锁定测试哈希、反例双跑归因与最终签核凭证
CREATE TABLE IF NOT EXISTS evidence (
    evidence_id         TEXT PRIMARY KEY,
    plan_id             TEXT NOT NULL REFERENCES plans(plan_id),
    task_id             TEXT REFERENCES tasks(task_id),
    delivery_id         TEXT REFERENCES deliveries(delivery_id),
    attempt_id          TEXT REFERENCES attempts(attempt_id),
    kind                TEXT NOT NULL CHECK (kind IN (
                            'core_precheck', 'local_gate', 'locked_tests', 'integration',
                            'review', 'counterexample', 'human_approval', 'attestation', 'quarantine_audit'
                        )),
    bound_digest        TEXT NOT NULL,
    passed              INTEGER NOT NULL CHECK (passed IN (0, 1)),
    payload_json        TEXT NOT NULL,
    created_at          REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_evidence_delivery ON evidence(delivery_id, kind);
CREATE INDEX IF NOT EXISTS idx_evidence_task ON evidence(task_id, kind);
