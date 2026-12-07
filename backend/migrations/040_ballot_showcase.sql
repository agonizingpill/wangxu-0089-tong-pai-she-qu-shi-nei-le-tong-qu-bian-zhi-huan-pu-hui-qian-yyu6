-- 排练后导赏：评委对本人原票公开的授权，以及每次授权变化后定格的两张样票。
-- 授权按 (评委, 单调序号) 追加；序号只进不退，迟到的旧序号记录不能覆盖新状态。
CREATE TABLE ballot_consents(
    rehearsal_code text NOT NULL REFERENCES rehearsals(code),
    evaluator_code text NOT NULL,
    consent boolean NOT NULL,
    decision_seq bigint NOT NULL CHECK(decision_seq > 0),
    received_at timestamptz NOT NULL DEFAULT now(),
    recorded_by text NOT NULL REFERENCES users(username),
    PRIMARY KEY(rehearsal_code, evaluator_code),
    UNIQUE(rehearsal_code, evaluator_code, decision_seq)
);

-- 每次提交（同意或撤回）都原子重算并定格一对样票；授权不足两人时样票留空。
CREATE TABLE ballot_showcases(
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    rehearsal_code text NOT NULL REFERENCES rehearsals(code),
    showcase_revision bigint NOT NULL,
    decided_by text NOT NULL,
    decision_seq bigint NOT NULL,
    consent boolean NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    snapshot jsonb NOT NULL,
    UNIQUE(rehearsal_code, showcase_revision)
);
