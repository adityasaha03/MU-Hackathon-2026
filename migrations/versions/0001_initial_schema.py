"""Initial PostgreSQL 16+ schema matching approved docs/DB_SCHEMA.md (Rev 2).

Revision ID: 0001_initial_schema
Revises: None
Create Date: 2026-12-04 20:02:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ------------------------------------------------------------------
    # §2 Core Reference, Auth & Telemetry Tables (P0)
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE services (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            owning_team TEXT NOT NULL,
            on_edge_path BOOLEAN NOT NULL DEFAULT false,
            control_plane_objects JSONB NOT NULL DEFAULT '[]'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );

        CREATE TABLE service_dependencies (
            id BIGSERIAL PRIMARY KEY,
            run_scope TEXT NOT NULL DEFAULT 'default',
            caller_service_id TEXT NOT NULL REFERENCES services(id),
            callee_service_id TEXT NOT NULL REFERENCES services(id),
            route_pattern TEXT NULL,
            is_edge_critical BOOLEAN NOT NULL DEFAULT true
        );
        CREATE UNIQUE INDEX uq_service_dependencies_scope_pair
            ON service_dependencies (
                run_scope,
                caller_service_id,
                callee_service_id,
                COALESCE(route_pattern, '')
            );

        CREATE TABLE demo_actors (
            actor_id TEXT PRIMARY KEY,
            role TEXT NOT NULL CHECK (
                role IN (
                    'sre',
                    'platform_engineer',
                    'service_owner',
                    'engineering_manager',
                    'viewer',
                    'security_reviewer'
                )
            ),
            display_name TEXT NOT NULL,
            owned_teams JSONB NOT NULL DEFAULT '[]'::jsonb
        );

        CREATE TABLE slo_configs (
            id TEXT PRIMARY KEY,
            service TEXT UNIQUE NOT NULL REFERENCES services(id),
            objective NUMERIC(8,6) NOT NULL DEFAULT 0.999000
                CHECK (objective > 0 AND objective < 1),
            window_days INTEGER NOT NULL DEFAULT 30 CHECK (window_days > 0),
            exclusions JSONB NOT NULL,
            page_burn_rate NUMERIC(10,4) NOT NULL DEFAULT 14.4,
            page_windows JSONB NOT NULL,
            latency_target_ms INTEGER NOT NULL DEFAULT 500 CHECK (latency_target_ms > 0),
            low_traffic_min_requests INTEGER NOT NULL DEFAULT 100
                CHECK (low_traffic_min_requests >= 0),
            strategy TEXT NOT NULL DEFAULT 'occurrences'
                CHECK (strategy IN ('occurrences', 'timeslices')),
            config_version INTEGER NOT NULL DEFAULT 1 CHECK (config_version > 0),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );

        CREATE TABLE slo_config_history (
            slo_id TEXT NOT NULL REFERENCES slo_configs(id),
            config_version INTEGER NOT NULL CHECK (config_version > 0),
            config_snapshot JSONB NOT NULL,
            changed_by TEXT NOT NULL,
            effective_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (slo_id, config_version)
        );

        CREATE TABLE fixture_runs (
            run_id TEXT PRIMARY KEY,
            scenario_code TEXT NOT NULL,
            adapter_mode TEXT NOT NULL CHECK (adapter_mode IN ('fixture', 'live')),
            window_start TIMESTAMPTZ NOT NULL,
            window_end TIMESTAMPTZ NOT NULL,
            source_digest TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CHECK (window_end >= window_start)
        );

        CREATE TABLE request_observations (
            id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL REFERENCES fixture_runs(run_id),
            raw_req_id TEXT NOT NULL,
            request_identity TEXT NULL,
            timestamp TIMESTAMPTZ NOT NULL,
            route TEXT NOT NULL,
            service TEXT NOT NULL,
            is_known_service BOOLEAN NOT NULL DEFAULT true,
            outcome TEXT NOT NULL CHECK (outcome IN ('success', 'error')),
            attempt_number INTEGER NOT NULL CHECK (attempt_number >= 1),
            is_canary BOOLEAN NOT NULL DEFAULT false,
            mesh_rejected BOOLEAN NOT NULL DEFAULT false,
            latency_ms INTEGER NOT NULL CHECK (latency_ms >= 0),
            merchant_id TEXT NULL,
            UNIQUE (run_id, raw_req_id)
        );
        CREATE INDEX ix_request_observations_run_service_ts
            ON request_observations (run_id, service, timestamp);

        CREATE TABLE metric_series (
            id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL REFERENCES fixture_runs(run_id),
            name TEXT NOT NULL,
            labels JSONB NOT NULL DEFAULT '{}'::jsonb,
            window_start TIMESTAMPTZ NOT NULL,
            window_end TIMESTAMPTZ NOT NULL,
            value NUMERIC(20,6) NOT NULL,
            source_adapter TEXT NOT NULL DEFAULT 'fixture'
                CHECK (source_adapter IN ('fixture', 'prometheus')),
            CHECK (window_end >= window_start)
        );
        CREATE INDEX ix_metric_series_run_name_start
            ON metric_series (run_id, name, window_start);
        CREATE INDEX ix_metric_series_labels_gin
            ON metric_series USING GIN (labels);

        CREATE TABLE log_lines (
            id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL REFERENCES fixture_runs(run_id),
            timestamp TIMESTAMPTZ NOT NULL,
            service TEXT NOT NULL,
            level TEXT NOT NULL,
            message TEXT NOT NULL,
            restricted_cipher BYTEA NULL,
            restricted_nonce BYTEA NULL,
            restricted_key_id TEXT NULL,
            trace_id TEXT NULL,
            request_id TEXT NULL,
            injection_flagged BOOLEAN NOT NULL DEFAULT false,
            CHECK (
                (restricted_cipher IS NULL AND restricted_nonce IS NULL AND restricted_key_id IS NULL)
                OR (
                    restricted_cipher IS NOT NULL
                    AND restricted_nonce IS NOT NULL
                    AND restricted_key_id IS NOT NULL
                    AND octet_length(restricted_nonce) = 12
                )
            )
        );
        CREATE INDEX ix_log_lines_trace_id ON log_lines (trace_id);
        CREATE INDEX ix_log_lines_run_service_ts ON log_lines (run_id, service, timestamp);

        CREATE TABLE trace_spans (
            id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL REFERENCES fixture_runs(run_id),
            trace_id TEXT NOT NULL,
            span_id TEXT NOT NULL,
            parent_span_id TEXT NULL,
            service TEXT NOT NULL,
            span_kind TEXT NOT NULL CHECK (span_kind IN ('CLIENT', 'SERVER', 'INTERNAL')),
            status_code INTEGER NOT NULL,
            response_flags TEXT NULL,
            attributes JSONB NOT NULL DEFAULT '{}'::jsonb
        );
        CREATE INDEX ix_trace_spans_trace_id ON trace_spans (trace_id);
        CREATE INDEX ix_trace_spans_run_trace_id ON trace_spans (run_id, trace_id);

        CREATE TABLE config_revisions (
            id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL REFERENCES fixture_runs(run_id),
            external_id TEXT NOT NULL,
            source_type TEXT NOT NULL DEFAULT 'git'
                CHECK (source_type IN ('git', 'gitops', 'k8s_audit', 'feature_flag')),
            repository TEXT NOT NULL,
            path TEXT NOT NULL,
            object_kind TEXT NOT NULL,
            object_name TEXT NOT NULL,
            field TEXT NOT NULL,
            previous_value TEXT NULL,
            current_value TEXT NOT NULL,
            commit_sha TEXT NOT NULL,
            author TEXT NOT NULL,
            merger TEXT NULL,
            service_account TEXT NULL,
            committed_at TIMESTAMPTZ NOT NULL,
            merged_at TIMESTAMPTZ NULL,
            synced_at TIMESTAMPTZ NULL,
            message TEXT NOT NULL,
            is_emergency BOOLEAN NOT NULL DEFAULT false,
            emergency_change_id TEXT NULL,
            self_heal_enabled BOOLEAN NOT NULL DEFAULT false,
            controller_type TEXT NULL
                CHECK (controller_type IS NULL OR controller_type IN ('argocd', 'flux', 'none'))
        );
        CREATE INDEX ix_config_revisions_lookup
            ON config_revisions (run_id, object_kind, object_name, synced_at);
        """
    )

    # ------------------------------------------------------------------
    # §3 Incident Lifecycle, Remediation, Events & Learning Tables (P0)
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE incidents (
            id TEXT PRIMARY KEY,
            source_incident_id TEXT NULL,
            run_id TEXT NULL REFERENCES fixture_runs(run_id),
            service_id TEXT NOT NULL,
            summary TEXT NOT NULL,
            severity TEXT NOT NULL
                CHECK (severity IN ('SEV-1', 'SEV-2', 'SEV-3', 'UNATTRIBUTED')),
            severity_reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'DETECTED'
                CHECK (
                    status IN (
                        'DETECTED',
                        'ATTRIBUTING',
                        'ATTRIBUTED',
                        'NEEDS_REVIEW',
                        'PLANNING',
                        'AWAITING_APPROVAL',
                        'EXECUTING',
                        'VERIFYING',
                        'RESOLVED',
                        'ESCALATED'
                    )
                ),
            decision_state TEXT NOT NULL DEFAULT 'UNCONFIRMED'
                CHECK (decision_state IN ('UNCONFIRMED', 'CONFIRMED', 'OVERRIDDEN', 'DECLINED')),
            autonomy_level TEXT NOT NULL DEFAULT 'L1'
                CHECK (autonomy_level IN ('L0', 'L1', 'L2', 'L3')),
            kill_switch_active BOOLEAN NOT NULL DEFAULT false,
            attributed_cause JSONB NULL,
            blast_radius JSONB NOT NULL DEFAULT '{}'::jsonb,
            error_budget_consumed NUMERIC(18,6) NOT NULL DEFAULT 0,
            error_budget_remaining NUMERIC(18,6) NOT NULL,
            parent_incident_id TEXT NULL REFERENCES incidents(id),
            version INTEGER NOT NULL DEFAULT 1 CHECK (version > 0),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE UNIQUE INDEX uq_incidents_run_source_id
            ON incidents (run_id, source_incident_id)
            WHERE run_id IS NOT NULL AND source_incident_id IS NOT NULL;
        CREATE INDEX ix_incidents_run_created ON incidents (run_id, created_at);
        CREATE INDEX ix_incidents_status_updated ON incidents (status, updated_at);
        CREATE INDEX ix_incidents_service_created ON incidents (service_id, created_at);

        CREATE TABLE query_records (
            id TEXT PRIMARY KEY,
            incident_id TEXT NULL REFERENCES incidents(id),
            backend TEXT NOT NULL CHECK (backend IN ('prometheus', 'loki', 'tempo', 'fixture')),
            query_text TEXT NOT NULL,
            scope JSONB NOT NULL,
            result_count INTEGER NOT NULL DEFAULT 0 CHECK (result_count >= 0),
            result_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            gap_reason TEXT NULL,
            executed_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_query_records_incident_executed
            ON query_records (incident_id, executed_at);

        CREATE TABLE incident_observations (
            incident_id TEXT NOT NULL REFERENCES incidents(id),
            observation_kind TEXT NOT NULL
                CHECK (observation_kind IN ('request', 'metric', 'log', 'span', 'revision')),
            observation_id TEXT NOT NULL,
            linked_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (incident_id, observation_kind, observation_id)
        );

        CREATE TABLE attributions (
            id TEXT PRIMARY KEY,
            incident_id TEXT NOT NULL REFERENCES incidents(id),
            object_kind TEXT NULL,
            object_name TEXT NULL,
            field TEXT NULL,
            previous_value TEXT NULL,
            current_value TEXT NULL,
            change_event TEXT NULL,
            evidence_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            ruled_out JSONB NOT NULL DEFAULT '[]'::jsonb,
            candidates JSONB NOT NULL DEFAULT '[]'::jsonb,
            sources_searched JSONB NOT NULL DEFAULT '[]'::jsonb,
            missing_evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
            operator_question TEXT NULL,
            actor TEXT NOT NULL,
            is_confirmed BOOLEAN NOT NULL DEFAULT false,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_attributions_incident_created
            ON attributions (incident_id, created_at);

        CREATE TABLE remediation_plans (
            id TEXT PRIMARY KEY,
            incident_id TEXT NOT NULL REFERENCES incidents(id),
            ladder_level TEXT NOT NULL,
            approval_state TEXT NOT NULL DEFAULT 'PENDING'
                CHECK (
                    approval_state IN (
                        'PENDING',
                        'APPROVED',
                        'EDITED',
                        'REJECTED',
                        'NOT_REQUIRED',
                        'ESCALATED'
                    )
                ),
            safety_verdict JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (id, incident_id)
        );
        CREATE INDEX ix_remediation_plans_incident_created
            ON remediation_plans (incident_id, created_at);

        CREATE TABLE remediation_actions (
            id TEXT PRIMARY KEY,
            plan_id TEXT NOT NULL REFERENCES remediation_plans(id),
            incident_id TEXT NOT NULL REFERENCES incidents(id),
            ladder_level TEXT NOT NULL,
            action TEXT NOT NULL,
            target TEXT NOT NULL,
            args JSONB NOT NULL DEFAULT '{}'::jsonb,
            args_digest TEXT NOT NULL,
            idempotency_key TEXT UNIQUE NOT NULL,
            idempotency_class TEXT NOT NULL
                CHECK (idempotency_class IN ('idempotent', 'non_idempotent', 'irreversible')),
            reversibility TEXT NOT NULL,
            blast_radius JSONB NOT NULL,
            requires_approval BOOLEAN NOT NULL,
            precondition_version TEXT NULL,
            execution_state TEXT NOT NULL DEFAULT 'PROPOSED'
                CHECK (
                    execution_state IN (
                        'PROPOSED',
                        'QUEUED',
                        'EXECUTED',
                        'REFUSED',
                        'FAILED',
                        'COMPENSATED'
                    )
                ),
            outcome_payload JSONB NULL,
            external_op_ref TEXT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            FOREIGN KEY (plan_id, incident_id) REFERENCES remediation_plans(id, incident_id),
            UNIQUE (id, plan_id)
        );
        CREATE INDEX ix_remediation_actions_incident_state
            ON remediation_actions (incident_id, execution_state);

        CREATE TABLE approvals (
            id TEXT PRIMARY KEY,
            plan_id TEXT NOT NULL REFERENCES remediation_plans(id),
            action_id TEXT NULL REFERENCES remediation_actions(id),
            args_digest TEXT NOT NULL,
            target_version TEXT NULL,
            decision TEXT NOT NULL
                CHECK (decision IN ('approved', 'edited', 'rejected', 'escalated')),
            approver_actor TEXT NOT NULL,
            approver_role TEXT NOT NULL,
            rationale TEXT NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            decided_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            FOREIGN KEY (action_id, plan_id) REFERENCES remediation_actions(id, plan_id)
        );
        CREATE INDEX ix_approvals_plan_decided ON approvals (plan_id, decided_at);
        CREATE INDEX ix_approvals_action_decided ON approvals (action_id, decided_at);

        CREATE TABLE verifications (
            id TEXT PRIMARY KEY,
            incident_id TEXT NOT NULL REFERENCES incidents(id),
            cause_removed BOOLEAN NOT NULL,
            symptom_resolved BOOLEAN NOT NULL,
            hold_seconds INTEGER NOT NULL CHECK (hold_seconds >= 0),
            coverage_pct NUMERIC(6,2) NOT NULL CHECK (coverage_pct BETWEEN 0 AND 100),
            before_sli NUMERIC(10,6) NOT NULL,
            after_sli NUMERIC(10,6) NOT NULL,
            metastable_storm BOOLEAN NOT NULL DEFAULT false,
            verified_by TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_verifications_incident_created
            ON verifications (incident_id, created_at);

        CREATE TABLE audit_sequence_state (
            singleton_id SMALLINT PRIMARY KEY CHECK (singleton_id = 1),
            last_seq BIGINT NOT NULL CHECK (last_seq >= 0)
        );
        INSERT INTO audit_sequence_state (singleton_id, last_seq)
        VALUES (1, 0)
        ON CONFLICT (singleton_id) DO NOTHING;

        CREATE TABLE domain_events (
            audit_seq BIGINT UNIQUE NOT NULL CHECK (audit_seq > 0),
            id TEXT PRIMARY KEY,
            stream_id TEXT NOT NULL,
            stream_seq INTEGER NOT NULL CHECK (stream_seq > 0),
            entity_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            stage TEXT NOT NULL,
            actor TEXT NOT NULL,
            role TEXT NOT NULL,
            timestamp TIMESTAMPTZ NOT NULL DEFAULT now(),
            note TEXT NOT NULL,
            before_value JSONB NULL,
            after_value JSONB NULL,
            evidence_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            UNIQUE (stream_id, stream_seq),
            UNIQUE (id, audit_seq)
        );
        CREATE INDEX ix_domain_events_entity_seq ON domain_events (entity_id, audit_seq);

        CREATE TABLE agent_trajectories (
            id BIGSERIAL PRIMARY KEY,
            incident_id TEXT NOT NULL REFERENCES incidents(id),
            step_number INTEGER NOT NULL CHECK (step_number > 0),
            input_digest TEXT NOT NULL,
            reasoning_summary TEXT NOT NULL,
            tool_name TEXT NOT NULL,
            tool_args JSONB NOT NULL,
            tool_result JSONB NOT NULL,
            guardrail_decisions JSONB NOT NULL,
            duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0),
            token_count INTEGER NOT NULL DEFAULT 0 CHECK (token_count >= 0),
            model_version TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_agent_trajectories_incident_step
            ON agent_trajectories (incident_id, step_number);

        CREATE TABLE outbox_jobs (
            id TEXT PRIMARY KEY,
            dispatch_key TEXT UNIQUE NOT NULL,
            job_type TEXT NOT NULL CHECK (
                job_type IN (
                    'execute_action',
                    'replay_otel',
                    'send_notification',
                    'anchor_batch',
                    'approval_receipt',
                    'register_model'
                )
            ),
            event_id TEXT NOT NULL REFERENCES domain_events(id),
            payload JSONB NOT NULL,
            state TEXT NOT NULL DEFAULT 'PENDING'
                CHECK (state IN ('PENDING', 'LEASED', 'DONE', 'FAILED')),
            lease_owner TEXT NULL,
            lease_expires_at TIMESTAMPTZ NULL,
            lease_token BIGINT NOT NULL DEFAULT 0 CHECK (lease_token >= 0),
            last_error TEXT NULL,
            completed_at TIMESTAMPTZ NULL,
            attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CHECK (
                (state = 'LEASED' AND lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)
                OR (state <> 'LEASED' AND lease_owner IS NULL AND lease_expires_at IS NULL)
            )
        );
        CREATE INDEX ix_outbox_jobs_pending
            ON outbox_jobs (available_at, id)
            WHERE state = 'PENDING';
        CREATE INDEX ix_outbox_jobs_leased
            ON outbox_jobs (lease_expires_at, id)
            WHERE state = 'LEASED';

        CREATE TABLE operator_corrections (
            id TEXT PRIMARY KEY,
            incident_id TEXT NOT NULL REFERENCES incidents(id),
            service_id TEXT NOT NULL,
            failure_mechanism TEXT NOT NULL,
            previous_claim JSONB NOT NULL,
            corrected_claim JSONB NOT NULL,
            rationale TEXT NOT NULL,
            actor TEXT NOT NULL,
            policy_version TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_operator_corrections_lookup
            ON operator_corrections (service_id, failure_mechanism, created_at);

        CREATE TABLE worker_heartbeats (
            worker_id TEXT PRIMARY KEY,
            last_seen_at TIMESTAMPTZ NOT NULL,
            queue_depth INTEGER NOT NULL CHECK (queue_depth >= 0),
            oldest_job_age_sec INTEGER NOT NULL CHECK (oldest_job_age_sec >= 0)
        );

        CREATE TABLE self_alerts (
            id TEXT PRIMARY KEY,
            alert_name TEXT NOT NULL,
            state TEXT NOT NULL CHECK (state IN ('FIRING', 'CLEARED')),
            condition_detail TEXT NOT NULL,
            fired_at TIMESTAMPTZ NOT NULL,
            cleared_at TIMESTAMPTZ NULL
        );

        CREATE TABLE notifications (
            id TEXT PRIMARY KEY,
            event_id TEXT NOT NULL REFERENCES domain_events(id),
            kind TEXT NOT NULL,
            recipient_alias TEXT NOT NULL,
            dispatch_key TEXT UNIQUE NOT NULL,
            channel TEXT NOT NULL,
            state TEXT NOT NULL CHECK (state IN ('PENDING', 'SENT', 'FAILED', 'BLOCKED')),
            attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            payload_digest TEXT NOT NULL,
            last_error TEXT NULL,
            time_basis TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_notifications_state_created ON notifications (state, created_at);

        CREATE TABLE security_events (
            id TEXT PRIMARY KEY,
            rule_id TEXT NOT NULL,
            actor TEXT NOT NULL,
            stage TEXT NOT NULL,
            destination_category TEXT NOT NULL,
            outcome TEXT NOT NULL CHECK (outcome IN ('ALLOWED', 'DENIED', 'KEY_ERROR')),
            masked_detail TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );

        CREATE TABLE restricted_payloads (
            id TEXT PRIMARY KEY,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            field_name TEXT NOT NULL,
            schema_version INTEGER NOT NULL CHECK (schema_version > 0),
            ciphertext BYTEA NOT NULL,
            nonce BYTEA NOT NULL CHECK (octet_length(nonce) = 12),
            key_id TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (entity_type, entity_id, field_name, schema_version)
        );
        """
    )

    # ------------------------------------------------------------------
    # §4 P1 Extension Tables (E01-E05; schema present, flags control activation)
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE twin_runs (
            id TEXT PRIMARY KEY,
            incident_id TEXT NOT NULL REFERENCES incidents(id),
            snapshot_id TEXT NOT NULL,
            target_revision TEXT NOT NULL,
            input_digest TEXT NOT NULL,
            baseline_metrics JSONB NOT NULL,
            candidate_metrics JSONB NOT NULL,
            risk_result TEXT NOT NULL CHECK (risk_result IN ('PASS', 'RISK', 'INCONCLUSIVE')),
            assumptions JSONB NOT NULL,
            seeds JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_twin_runs_incident ON twin_runs (incident_id, created_at);

        CREATE TABLE checkpoints (
            id TEXT PRIMARY KEY,
            action_id TEXT NOT NULL REFERENCES remediation_actions(id),
            target_id TEXT NOT NULL,
            previous_revision TEXT NOT NULL,
            expected_after_revision TEXT NOT NULL,
            before_cipher BYTEA NOT NULL,
            before_nonce BYTEA NOT NULL CHECK (octet_length(before_nonce) = 12),
            key_id TEXT NOT NULL,
            diff_digest TEXT NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL
        );
        CREATE INDEX ix_checkpoints_action ON checkpoints (action_id);

        CREATE TABLE progress_steps (
            id TEXT PRIMARY KEY,
            checkpoint_id TEXT NOT NULL REFERENCES checkpoints(id),
            step_number INTEGER NOT NULL CHECK (step_number > 0),
            scope TEXT NOT NULL,
            args_digest TEXT NOT NULL,
            status TEXT NOT NULL,
            hold_seconds INTEGER NOT NULL DEFAULT 0 CHECK (hold_seconds >= 0),
            outcome JSONB NULL,
            compensation_ref TEXT NULL,
            UNIQUE (checkpoint_id, step_number)
        );

        CREATE TABLE model_versions (
            id TEXT PRIMARY KEY,
            family TEXT NOT NULL CHECK (family IN ('RL', 'FL')),
            version INTEGER NOT NULL CHECK (version > 0),
            sha256 TEXT NOT NULL,
            metrics_digest TEXT NULL,
            artifact_path TEXT NOT NULL,
            feature_schema_digest TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('CANDIDATE', 'APPROVED', 'FROZEN', 'RETIRED')),
            promotion_event_id TEXT NULL UNIQUE REFERENCES domain_events(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (family, version)
        );

        CREATE TABLE rl_transitions (
            id TEXT PRIMARY KEY,
            model_version_id TEXT NULL REFERENCES model_versions(id),
            state_key TEXT NOT NULL,
            action_id TEXT NOT NULL REFERENCES remediation_actions(id),
            reward_components JSONB NOT NULL,
            next_state_key TEXT NOT NULL,
            terminal BOOLEAN NOT NULL,
            policy_version TEXT NOT NULL,
            verification_id TEXT NOT NULL REFERENCES verifications(id),
            ranking_before JSONB NULL,
            ranking_after JSONB NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (action_id, verification_id, policy_version)
        );

        CREATE TABLE model_evaluations (
            id TEXT PRIMARY KEY,
            model_version_id TEXT NOT NULL REFERENCES model_versions(id),
            evaluation_scope TEXT NOT NULL,
            client_alias TEXT NULL,
            evaluation_kind TEXT NOT NULL,
            sample_count INTEGER NOT NULL CHECK (sample_count >= 0),
            metrics JSONB NOT NULL,
            evaluation_digest TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_model_evaluations_version ON model_evaluations (model_version_id);

        CREATE TABLE fl_training_runs (
            id TEXT PRIMARY KEY,
            initial_model_version_id TEXT NULL REFERENCES model_versions(id),
            feature_schema_digest TEXT NOT NULL,
            expected_clients INTEGER NOT NULL DEFAULT 3 CHECK (expected_clients > 0),
            min_quorum INTEGER NOT NULL DEFAULT 3
                CHECK (min_quorum > 0 AND min_quorum <= expected_clients),
            status TEXT NOT NULL CHECK (status IN ('PENDING', 'RUNNING', 'COMPLETED', 'FAILED')),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            completed_at TIMESTAMPTZ NULL
        );

        CREATE TABLE fl_clients (
            id TEXT PRIMARY KEY,
            client_name TEXT UNIQUE NOT NULL,
            enabled BOOLEAN NOT NULL DEFAULT true,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );

        CREATE TABLE fl_rounds (
            round_id SERIAL PRIMARY KEY,
            training_run_id TEXT NOT NULL REFERENCES fl_training_runs(id),
            round_number INTEGER NOT NULL CHECK (round_number > 0),
            status TEXT NOT NULL CHECK (status IN ('PENDING', 'COLLECTING', 'AGGREGATED', 'FAILED')),
            input_model_digest TEXT NOT NULL,
            global_accuracy NUMERIC NULL CHECK (global_accuracy BETWEEN 0 AND 1),
            global_f1 NUMERIC NULL CHECK (global_f1 BETWEEN 0 AND 1),
            participant_count INTEGER NOT NULL DEFAULT 0 CHECK (participant_count >= 0),
            artifact_sha256 TEXT NULL,
            model_version_id TEXT NULL REFERENCES model_versions(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (training_run_id, round_number)
        );

        CREATE TABLE fl_client_metrics (
            id TEXT PRIMARY KEY,
            round_id INTEGER NOT NULL REFERENCES fl_rounds(round_id),
            client_id TEXT NOT NULL REFERENCES fl_clients(id),
            client_name TEXT NOT NULL,
            sample_count INTEGER NOT NULL CHECK (sample_count >= 0),
            evaluation_sample_count INTEGER NOT NULL CHECK (evaluation_sample_count >= 0),
            local_accuracy NUMERIC NULL CHECK (local_accuracy BETWEEN 0 AND 1),
            local_f1 NUMERIC NULL CHECK (local_f1 BETWEEN 0 AND 1),
            confusion_counts JSONB NULL,
            evaluation_metrics JSONB NOT NULL,
            UNIQUE (round_id, client_id)
        );

        CREATE TABLE fl_client_updates (
            id TEXT PRIMARY KEY,
            round_id INTEGER NOT NULL REFERENCES fl_rounds(round_id),
            client_id TEXT NOT NULL REFERENCES fl_clients(id),
            update_digest TEXT NOT NULL,
            input_model_digest TEXT NOT NULL,
            schema_digest TEXT NOT NULL,
            sample_count INTEGER NOT NULL CHECK (sample_count > 0),
            validation_status TEXT NOT NULL CHECK (validation_status IN ('ACCEPTED', 'REJECTED')),
            rejection_code TEXT NULL,
            received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (round_id, client_id, update_digest)
        );
        CREATE UNIQUE INDEX uq_fl_client_updates_accepted
            ON fl_client_updates (round_id, client_id)
            WHERE validation_status = 'ACCEPTED';

        CREATE TABLE audit_batches (
            batch_id TEXT PRIMARY KEY,
            schema_version INTEGER NOT NULL CHECK (schema_version > 0),
            first_seq BIGINT UNIQUE NOT NULL CHECK (first_seq > 0),
            last_seq BIGINT UNIQUE NOT NULL CHECK (last_seq >= first_seq),
            previous_batch_digest TEXT NULL,
            batch_digest TEXT UNIQUE NOT NULL,
            salt_cipher BYTEA NOT NULL,
            salt_nonce BYTEA NOT NULL CHECK (octet_length(salt_nonce) = 12),
            key_id TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            status TEXT NOT NULL DEFAULT 'PENDING'
                CHECK (status IN ('PENDING', 'ANCHORED', 'FAILED', 'MISMATCH')),
            tx_hash TEXT NULL,
            block_number BIGINT NULL CHECK (block_number >= 0),
            chain_id BIGINT NOT NULL CHECK (chain_id > 0),
            contract_address TEXT NOT NULL,
            confirmed_at TIMESTAMPTZ NULL,
            verification_status TEXT NULL
                CHECK (verification_status IN ('MATCH', 'MISMATCH', 'NOT_ANCHORED', 'UNAVAILABLE')),
            verified_at TIMESTAMPTZ NULL,
            last_error TEXT NULL
        );
        CREATE INDEX ix_audit_batches_status_seq ON audit_batches (status, first_seq);

        CREATE TABLE audit_batch_events (
            batch_id TEXT NOT NULL REFERENCES audit_batches(batch_id),
            event_id TEXT UNIQUE NOT NULL REFERENCES domain_events(id),
            audit_seq BIGINT UNIQUE NOT NULL REFERENCES domain_events(audit_seq),
            event_digest TEXT NOT NULL,
            PRIMARY KEY (batch_id, event_id),
            FOREIGN KEY (event_id, audit_seq) REFERENCES domain_events(id, audit_seq)
        );

        CREATE TABLE approval_receipts (
            receipt_id TEXT PRIMARY KEY,
            decision_event_id TEXT UNIQUE NOT NULL REFERENCES domain_events(id),
            approval_id TEXT NULL UNIQUE REFERENCES approvals(id),
            kind_code SMALLINT NOT NULL CHECK (kind_code BETWEEN 1 AND 5),
            digest TEXT NOT NULL,
            salt_cipher BYTEA NOT NULL,
            salt_nonce BYTEA NOT NULL CHECK (octet_length(salt_nonce) = 12),
            key_id TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            status TEXT NOT NULL DEFAULT 'PENDING'
                CHECK (status IN ('PENDING', 'ANCHORED', 'FAILED', 'MISMATCH')),
            tx_hash TEXT NULL,
            block_number BIGINT NULL CHECK (block_number >= 0),
            chain_id BIGINT NOT NULL CHECK (chain_id > 0),
            contract_address TEXT NOT NULL,
            confirmed_at TIMESTAMPTZ NULL,
            verification_status TEXT NULL
                CHECK (verification_status IN ('MATCH', 'MISMATCH', 'NOT_ANCHORED', 'UNAVAILABLE')),
            verified_at TIMESTAMPTZ NULL,
            last_error TEXT NULL
        );
        CREATE INDEX ix_approval_receipts_status_created
            ON approval_receipts (status, created_at);

        CREATE TABLE model_registry_entries (
            model_id TEXT PRIMARY KEY,
            model_version_id TEXT UNIQUE NOT NULL REFERENCES model_versions(id),
            family_code SMALLINT NOT NULL CHECK (family_code IN (1, 2)),
            version INTEGER NOT NULL CHECK (version > 0),
            artifact_digest TEXT NOT NULL,
            metrics_digest TEXT NOT NULL,
            promotion_receipt_id TEXT UNIQUE NOT NULL
                REFERENCES approval_receipts(receipt_id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            status TEXT NOT NULL DEFAULT 'PENDING'
                CHECK (status IN ('PENDING', 'ANCHORED', 'FAILED', 'MISMATCH')),
            tx_hash TEXT NULL,
            block_number BIGINT NULL CHECK (block_number >= 0),
            chain_id BIGINT NOT NULL CHECK (chain_id > 0),
            contract_address TEXT NOT NULL,
            confirmed_at TIMESTAMPTZ NULL,
            verification_status TEXT NULL
                CHECK (verification_status IN ('MATCH', 'MISMATCH', 'NOT_ANCHORED', 'UNAVAILABLE')),
            verified_at TIMESTAMPTZ NULL,
            last_error TEXT NULL
        );
        CREATE INDEX ix_model_registry_status_created
            ON model_registry_entries (status, created_at);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS model_registry_entries;
        DROP TABLE IF EXISTS approval_receipts;
        DROP TABLE IF EXISTS audit_batch_events;
        DROP TABLE IF EXISTS audit_batches;
        DROP TABLE IF EXISTS fl_client_updates;
        DROP TABLE IF EXISTS fl_client_metrics;
        DROP TABLE IF EXISTS fl_rounds;
        DROP TABLE IF EXISTS fl_clients;
        DROP TABLE IF EXISTS fl_training_runs;
        DROP TABLE IF EXISTS model_evaluations;
        DROP TABLE IF EXISTS rl_transitions;
        DROP TABLE IF EXISTS model_versions;
        DROP TABLE IF EXISTS progress_steps;
        DROP TABLE IF EXISTS checkpoints;
        DROP TABLE IF EXISTS twin_runs;

        DROP TABLE IF EXISTS restricted_payloads;
        DROP TABLE IF EXISTS security_events;
        DROP TABLE IF EXISTS notifications;
        DROP TABLE IF EXISTS self_alerts;
        DROP TABLE IF EXISTS worker_heartbeats;
        DROP TABLE IF EXISTS operator_corrections;
        DROP TABLE IF EXISTS outbox_jobs;
        DROP TABLE IF EXISTS agent_trajectories;
        DROP TABLE IF EXISTS domain_events;
        DROP TABLE IF EXISTS audit_sequence_state;
        DROP TABLE IF EXISTS verifications;
        DROP TABLE IF EXISTS approvals;
        DROP TABLE IF EXISTS remediation_actions;
        DROP TABLE IF EXISTS remediation_plans;
        DROP TABLE IF EXISTS attributions;
        DROP TABLE IF EXISTS incident_observations;
        DROP TABLE IF EXISTS query_records;
        DROP TABLE IF EXISTS incidents;

        DROP TABLE IF EXISTS config_revisions;
        DROP TABLE IF EXISTS trace_spans;
        DROP TABLE IF EXISTS log_lines;
        DROP TABLE IF EXISTS metric_series;
        DROP TABLE IF EXISTS request_observations;
        DROP TABLE IF EXISTS fixture_runs;
        DROP TABLE IF EXISTS slo_config_history;
        DROP TABLE IF EXISTS slo_configs;
        DROP TABLE IF EXISTS demo_actors;
        DROP TABLE IF EXISTS service_dependencies;
        DROP TABLE IF EXISTS services;
        """
    )
