-- 异构 AI 编码管线 V4.0 · SQLite 状态机建表脚本
-- 运行前建议开启：PRAGMA journal_mode = WAL; PRAGMA foreign_keys = ON;

-- 1. 任务表：保存 DAG、父子两级关系、当前 DFA 状态与熔断计数
CREATE TABLE IF NOT EXISTS tasks (
    task_id           TEXT PRIMARY KEY,
    plan_id           TEXT NOT NULL,
    parent_task_id    TEXT,                       -- NULL 表示 L1；非空表示 L2 子任务
    depth             INTEGER NOT NULL CHECK (depth IN (1, 2)),
    state             TEXT NOT NULL,              -- PENDING/READY/RUNNING/CORE_PRECHECK/WAIT_CHILDREN/LOCAL_VERIFY/INTEGRATING/WAIT_REVIEW_QUOTA/REVIEWING/COUNTEREXAMPLE_VERIFY/ELIGIBLE/NEEDS_HUMAN/ABORTED
    risk              TEXT NOT NULL CHECK (risk IN ('routine', 'feature', 'critical')),
    assigned_profile  TEXT NOT NULL,              -- 控制器终审后的执行档位
    strategy          TEXT,                       -- DIRECT / DELEGATE / TEMPLATE
    deps_json         TEXT NOT NULL,              -- JSON array of dependency task_ids
    reads_json        TEXT NOT NULL,
    writes_json       TEXT NOT NULL,
    resources_json    TEXT NOT NULL,
    base_sha          TEXT NOT NULL,              -- L1 为主干 SHA；L2 为不可变 Core SHA
    core_sha          TEXT,                       -- Astra 冻结的 Core SHA
    candidate_sha     TEXT,                       -- 通过验证的最终有效净补丁 SHA
    estimated_minutes INTEGER NOT NULL,
    local_repairs     INTEGER NOT NULL DEFAULT 0,
    replan_count      INTEGER NOT NULL DEFAULT 0,
    expand_count      INTEGER NOT NULL DEFAULT 0,
    review_rounds     INTEGER NOT NULL DEFAULT 0,
    ce_self_fix       INTEGER NOT NULL DEFAULT 0,
    enqueued_at       REAL NOT NULL,              -- 用于 Aging 防饥饿提级
    updated_at        REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_plan_state ON tasks(plan_id, state);
CREATE INDEX IF NOT EXISTS idx_tasks_parent ON tasks(parent_task_id);

-- 2. 运行表：记录每次尝试、传输模式、worktree 路径、心跳与统计指标
CREATE TABLE IF NOT EXISTS runs (
    run_id            TEXT PRIMARY KEY,
    task_id           TEXT NOT NULL REFERENCES tasks(task_id),
    epoch             INTEGER NOT NULL,           -- 超时重派时递增，拒收旧 epoch 的迟到结果
    phase             TEXT NOT NULL,              -- PLAN / CODE / REVIEW / COUNTEREXAMPLE
    profile           TEXT NOT NULL,
    transport         TEXT NOT NULL CHECK (transport IN ('cli', 'bridge')),
    session_id        TEXT NOT NULL,              -- 用于强校验审查与作者会话独立性
    worktree_path     TEXT,
    status            TEXT NOT NULL,              -- RUNNING / SUCCEEDED / FAILED / TIMED_OUT / STALE
    started_at        REAL NOT NULL,
    heartbeat_at      REAL NOT NULL,
    finished_at       REAL,
    duration_sec      REAL,
    error_excerpt     TEXT
);

CREATE INDEX IF NOT EXISTS idx_runs_task_epoch ON runs(task_id, epoch);

-- 3. 租约与配额预约表：文件/资源排他锁 + 三订阅池额度预约
CREATE TABLE IF NOT EXISTS leases (
    lease_id          TEXT PRIMARY KEY,
    kind              TEXT NOT NULL CHECK (kind IN ('file_write', 'file_read', 'resource', 'quota_soft', 'quota_hard')),
    target_key        TEXT NOT NULL,              -- 归一化小写路径 / 资源名 / pool:window
    owner_task_id     TEXT NOT NULL REFERENCES tasks(task_id),
    owner_epoch       INTEGER NOT NULL,
    reserved_points   REAL NOT NULL DEFAULT 0,    -- 仅 quota_* 使用，单位为对应窗口百分点
    expires_at        REAL NOT NULL,
    released_at       REAL
);

CREATE INDEX IF NOT EXISTS idx_leases_active ON leases(kind, target_key) WHERE released_at IS NULL;

-- 4. 证据表：落库门禁结果、锁定测试哈希、反例沙箱执行日志与最终签核
CREATE TABLE IF NOT EXISTS evidence (
    evidence_id       TEXT PRIMARY KEY,
    task_id           TEXT NOT NULL REFERENCES tasks(task_id),
    kind              TEXT NOT NULL CHECK (kind IN ('core_precheck', 'local_gate', 'locked_tests', 'integration', 'review', 'counterexample', 'attestation')),
    bound_digest      TEXT NOT NULL,              -- SHA-256 绑定摘要
    passed            INTEGER NOT NULL CHECK (passed IN (0, 1)),
    payload_json      TEXT NOT NULL,              -- 完整结构化证据 JSON
    created_at        REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_evidence_task_kind ON evidence(task_id, kind);
