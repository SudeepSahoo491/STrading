/** Shapes returned by admin-api (generated contract: backend/openapi/admin-api-v1.json). */

export interface Money {
  amount_paise: number;
  display: string;
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

export interface StaffSession {
  staff: { staff_id: string; username: string; role: "SUPER_ADMIN" | "ADMIN" };
  capabilities: string[];
  session_id: string;
  csrf_token: string;
  absolute_expires_at: string;
  idle_timeout_seconds: number;
  step_up_valid_until: string | null;
  pending_recoveries: {
    recovery_id: string;
    operation: string;
    status: string;
    requested_at: string;
    effective_at: string;
  }[];
}

export interface FlowState {
  flow_token?: string;
  next_step: string | null;
  completed_steps: string[];
  expires_at: string;
}

export interface FirebaseWebConfig {
  project_id: string | null;
  api_key: string | null;
  auth_domain: string | null;
  emulator_url: string | null;
}

export interface AuthConfig {
  firebase: FirebaseWebConfig;
  idle_timeout_seconds: number;
  absolute_lifetime_seconds: number;
  step_up_seconds: number;
}

export type Row = Record<string, unknown>;
