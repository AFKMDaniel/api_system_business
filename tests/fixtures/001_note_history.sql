-- PostgreSQL only. Stop application writers and back up the database.
-- This replaces the earlier combined-history migration, NOT an additional
-- migration after it. The original task_comments chat is never modified.
BEGIN;

-- Fail safely if the earlier erroneous combined-history migration was used.
-- The old combined 'comment' type cannot distinguish chat from workflow notes.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_attribute
        WHERE attrelid = 'task_comments'::regclass
          AND attname = 'kind' AND NOT attisdropped
    ) THEN
        RAISE EXCEPTION
            'Mixed task_comments schema detected. STOP: see README.md; do not guess which rows are chat.';
    END IF;
END $$;

-- Convert the previous one-row-per-team schema in place.
CREATE TABLE IF NOT EXISTS team_configs (
    id serial PRIMARY KEY,
    team_id integer REFERENCES teams(id) ON DELETE CASCADE,
    name varchar(100) NOT NULL,
    enabled boolean NOT NULL,
    CONSTRAINT uq_team_config_flag UNIQUE(team_id, name)
);
LOCK TABLE team_configs IN ACCESS EXCLUSIVE MODE;
DO $$
DECLARE pk_name text;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid='team_configs'::regclass
               AND attname='comments_enabled' AND NOT attisdropped) THEN
        SELECT conname INTO pk_name FROM pg_constraint
        WHERE conrelid='team_configs'::regclass AND contype='p';
        EXECUTE format('ALTER TABLE team_configs DROP CONSTRAINT %I', pk_name);
        ALTER TABLE team_configs ALTER COLUMN team_id DROP NOT NULL;
        ALTER TABLE team_configs RENAME COLUMN comments_enabled TO enabled;
        ALTER TABLE team_configs ALTER COLUMN enabled DROP DEFAULT;
        ALTER TABLE team_configs ADD COLUMN id serial PRIMARY KEY;
        ALTER TABLE team_configs ADD COLUMN name varchar(100) NOT NULL DEFAULT 'task.workflow_notes';
        ALTER TABLE team_configs ALTER COLUMN name DROP DEFAULT;
        ALTER TABLE team_configs ADD CONSTRAINT uq_team_config_flag UNIQUE(team_id, name);
    END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS uq_server_flag ON team_configs(name) WHERE team_id IS NULL;

CREATE TABLE IF NOT EXISTS task_workflow_notes (
    id serial CONSTRAINT pk_task_workflow_notes PRIMARY KEY,
    task_id integer NOT NULL
        CONSTRAINT fk_task_workflow_notes_task_id_tasks REFERENCES tasks(id) ON DELETE CASCADE,
    user_id integer
        CONSTRAINT fk_task_workflow_notes_user_id_users REFERENCES users(id) ON DELETE SET NULL,
    kind varchar(14) NOT NULL
        CONSTRAINT ck_task_workflow_notes_workflow_note_kind
        CHECK (kind IN ('latest_comment', 'return_reason')),
    text varchar(2000) NOT NULL,
    created_at timestamptz NOT NULL,
    CONSTRAINT ck_task_workflow_notes_workflow_note_text_not_empty
        CHECK (length(btrim(text)) > 0)
);

LOCK TABLE teams, team_configs, tasks, task_workflow_notes, task_stage_events
    IN ACCESS EXCLUSIVE MODE;

-- Drop dependent slot constraints automatically. No notes are deleted.
ALTER TABLE task_workflow_notes DROP COLUMN IF EXISTS slot;

ALTER TABLE tasks ADD COLUMN IF NOT EXISTS change_stage_at timestamptz;

-- Migrate only old scalar notes. They had neither reliable author nor date.
-- Use NULL author and the available approximate task timestamp.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_attribute
        WHERE attrelid = 'tasks'::regclass AND attname = 'latest_comment'
          AND NOT attisdropped
    ) THEN
        EXECUTE $m$
            INSERT INTO task_workflow_notes (task_id, user_id, kind, text, created_at)
            SELECT id, NULL, 'latest_comment', latest_comment,
                   COALESCE(change_stage_at, created_at, now())
            FROM tasks
            WHERE latest_comment IS NOT NULL AND btrim(latest_comment) <> ''
        $m$;
        ALTER TABLE tasks DROP COLUMN latest_comment;
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_attribute
        WHERE attrelid = 'tasks'::regclass AND attname = 'return_reason'
          AND NOT attisdropped
    ) THEN
        EXECUTE $m$
            INSERT INTO task_workflow_notes (task_id, user_id, kind, text, created_at)
            SELECT id, NULL, 'return_reason', return_reason,
                   COALESCE(change_stage_at, created_at, now())
            FROM tasks
            WHERE return_reason IS NOT NULL AND btrim(return_reason) <> ''
        $m$;
        ALTER TABLE tasks DROP COLUMN return_reason;
    END IF;
END $$;

-- Backfill only databases with the older nullable timestamp.
DO $$
BEGIN
IF EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid='tasks'::regclass
           AND attname='change_stage_at' AND NOT attnotnull) THEN
-- Existing onupdate timestamps were not reliable. Use the stage event log.
WITH latest AS (
    SELECT task_id, max((payload->>'changed_at')::timestamptz) AS changed_at
    FROM task_stage_events
    WHERE payload->>'changed_at' IS NOT NULL
    GROUP BY task_id
)
UPDATE tasks AS t
SET change_stage_at = COALESCE(
    (SELECT changed_at FROM latest WHERE task_id = t.id),
    t.created_at
)
WHERE t.change_stage_at IS DISTINCT FROM COALESCE(
    (SELECT changed_at FROM latest WHERE task_id = t.id),
    t.created_at
);

ALTER TABLE tasks ALTER COLUMN change_stage_at SET DEFAULT now();
ALTER TABLE tasks ALTER COLUMN change_stage_at SET NOT NULL;

END IF;
END $$;

DROP INDEX IF EXISTS ix_workflow_notes_task_created;
CREATE INDEX IF NOT EXISTS ix_workflow_notes_task_kind_created
    ON task_workflow_notes(task_id, kind, created_at, id);
CREATE INDEX IF NOT EXISTS ix_tasks_team_change_stage_at_id
    ON tasks(team_id, change_stage_at DESC, id DESC) WHERE deleted_at IS NULL;
COMMIT;
