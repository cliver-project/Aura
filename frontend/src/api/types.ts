export interface ServiceStatus {
  name: string;
  status: "ok" | "error" | "off" | string;
  detail: string;
  url: string;
}

export interface Health {
  status: string;
  services: ServiceStatus[];
}

export type ProjectKind = "code" | "harness";

export interface Project {
  id: string;
  name: string;
  slug: string;
  description: string;
  repo_owner: string;
  repo_name: string;
  default_branch: string;
  template: string;
  kind: ProjectKind;
  pipeline_template: string;
  status: string;
  ragflow_dataset_ids: string[];
  created_at: string;
  updated_at: string;
  requirement_count: number;
  repo_url: string;
}

export interface ProjectPipelineStep {
  id: string;
  title: string;
  description: string;
}

export interface ProjectPipeline {
  name: string;
  title: string;
  kind: ProjectKind;
  description: string;
  steps: ProjectPipelineStep[];
}

export interface ProjectCreate {
  name: string;
  slug?: string;
  description?: string;
  template: string;
  kind: ProjectKind;
  pipeline_template?: string;
  version?: string;
  target?: ExportRecipeTarget;
}

export type RequirementStatus =
  | "draft"
  | "in_review"
  | "specified"
  | "ready"
  | "in_progress"
  | "verified"
  | "verification_failed"
  | "done"
  | "reported"
  | "rejected"
  | string;

export interface Requirement {
  id: string;
  project_id: string;
  key: string;
  title: string;
  status: RequirementStatus;
  initial_idea: string;
  current_version: number;
  branch_name?: string | null;
  pr_number?: number | null;
  pr_url?: string | null;
  ci_status?: string | null;
  ci_target_url?: string | null;
  created_at: string;
  updated_at: string;
}

export interface RequirementVersion {
  id: string;
  requirement_id: string;
  version: number;
  content_md: string;
  source: string;
  author: string;
  git_commit?: string | null;
  created_at: string;
}

export interface Artifact {
  id: string;
  project_id: string;
  requirement_id: string;
  pipeline_run_id?: string | null;
  kind: string;
  title: string;
  path: string;
  version: number;
  content: string;
  created_at: string;
}

export interface Agent {
  id: string;
  name: string;
  role_key: string;
  description: string;
  system_prompt: string;
  model: string;
  allowed_tools: string[];
  skill_names: string[];
  mcp_server_ids: string[];
  env: Record<string, string>;
  enabled: boolean;
  is_builtin: boolean;
  created_at: string;
  updated_at: string;
}

export interface Skill {
  name: string;
  description: string;
  path: string;
  source: string;
  enabled: boolean;
  read_only: boolean;
}

export interface McpServer {
  id: string;
  name: string;
  description: string;
  transport: "stdio" | "http" | "sse" | string;
  command: string;
  args: string[];
  env: Record<string, string>;
  url: string;
  headers: Record<string, string>;
  enabled: boolean;
  source_type: string;
  source_url: string;
  version: string;
  license: string;
  health_check: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface ExportRecipeTarget {
  platform?: string;
  marketplaces?: string[];
  [key: string]: unknown;
}

export interface ExportRecipe {
  name: string;
  version: string;
  description: string;
  source: string;
  skill_name: string;
  target: ExportRecipeTarget;
  mcp_servers: string[];
  local_mcp_servers: string[];
  knowledge: string[];
  valid: boolean;
  error: string | null;
}

export interface ExportBundle {
  id: string;
  name: string;
  version: string;
  status: string;
  sha256: string;
  download_url: string;
  manifest: Record<string, unknown>;
  error: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface HarnessSummary extends ExportRecipe {
  editable: boolean;
  project_id: string | null;
  repo_url: string;
}

export interface HarnessValidationRecord {
  valid: boolean;
  error: string | null;
  checks: string[];
  checked_at: string;
  stale?: boolean;
}

export interface HarnessEvalCaseResult {
  name: string;
  status: string;
  failures: string[];
}

export interface HarnessEvalRun {
  status: string;
  passed: number;
  failed: number;
  cases: HarnessEvalCaseResult[];
  summary?: Record<string, unknown> | null;
  error: string | null;
  checked_at: string;
  exit_code?: number | null;
  output?: string;
  stale?: boolean;
}

export interface HarnessBuilder {
  schema_version: string;
  template: string;
  created_at: string;
  updated_at: string;
  last_validation: HarnessValidationRecord | null;
  last_eval_run: HarnessEvalRun | null;
}

export interface HarnessServer {
  name: string;
  directory: string;
  entrypoint: string;
  source: string;
  requirements: string;
  readme: string;
}

export interface HarnessEval {
  name: string;
  input: Record<string, unknown>;
  expected: Record<string, unknown>;
  error: string | null;
}

export interface HarnessMcpTool {
  name: string;
  title: string;
  description: string;
  input_schema: Record<string, unknown>;
}

export interface HarnessMcpResource {
  uri: string;
  name: string;
  description: string;
  mime_type: string;
}

export interface HarnessMcpPrompt {
  name: string;
  description: string;
  arguments: string[];
}

export interface HarnessMcpServerInfo {
  name: string;
  title: string;
  version: string;
  description: string;
  instructions: string;
}

export interface HarnessMcpServer {
  name: string;
  directory: string;
  entrypoint: string;
  transport: string;
  port: number;
  endpoint: string;
  standalone: string;
  router: boolean;
  standalone_app: boolean;
  server_info: HarnessMcpServerInfo;
  tools: HarnessMcpTool[];
  resources: HarnessMcpResource[];
  prompts: HarnessMcpPrompt[];
  error: string | null;
}

export interface HarnessMcpIntegration {
  client: string;
  target: string;
  language: string;
  content: string;
}

export interface HarnessMcpView {
  servers: HarnessMcpServer[];
  external_servers: string[];
  integrations: HarnessMcpIntegration[];
}

export interface HarnessFile {
  path: string;
  size: number;
}

export interface HarnessStep {
  id: string;
  complete: boolean;
}

export interface HarnessDetail extends ExportRecipe {
  editable: boolean;
  project_id: string | null;
  repo_url: string;
  builder: HarnessBuilder | null;
  skill_md: string;
  pipeline: Record<string, unknown> | null;
  input_schema: Record<string, unknown> | null;
  result_schema: Record<string, unknown> | null;
  local_servers: HarnessServer[];
  evals: HarnessEval[];
  files: HarnessFile[];
  steps: HarnessStep[];
}

export interface HarnessCreate {
  name: string;
  template: string;
  description?: string;
  version?: string;
  target?: ExportRecipeTarget;
}

export interface HarnessServerUpdate {
  name: string;
  source?: string;
  requirements?: string;
}

export interface HarnessEvalUpdate {
  name: string;
  input: Record<string, unknown>;
  expected: Record<string, unknown>;
}

export interface HarnessUpdate {
  version?: string;
  description?: string;
  target?: ExportRecipeTarget;
  skill_md?: string;
  pipeline?: Record<string, unknown>;
  input_schema?: Record<string, unknown>;
  result_schema?: Record<string, unknown>;
  local_servers?: HarnessServerUpdate[];
  evals?: HarnessEvalUpdate[];
}

export interface HarnessValidation {
  valid: boolean;
  error: string | null;
  checks: string[];
  checked_at: string;
  output: string;
}

export interface AgentEvent {
  seq?: number;
  type: string;
  data: Record<string, unknown>;
}

export interface ModelUsage {
  inputTokens?: number;
  outputTokens?: number;
  cacheReadInputTokens?: number;
  cacheCreationInputTokens?: number;
  costUSD?: number;
  canonicalModel?: string;
  provider?: string;
}

export interface AgentRun {
  id: string;
  project_id: string;
  requirement_id?: string | null;
  stage_run_id?: string | null;
  agent_profile_id?: string | null;
  stage: string;
  status: string;
  prompt: string;
  system_prompt: string;
  command: string;
  workspace: string;
  pid?: number | null;
  exit_code?: number | null;
  session_id?: string | null;
  cost_usd?: number | null;
  model_usage: Record<string, ModelUsage>;
  total_tokens: number;
  result_text?: string | null;
  error?: string | null;
  log_path?: string | null;
  created_at: string;
  started_at?: string | null;
  finished_at?: string | null;
}

export interface StageRun {
  id: string;
  pipeline_run_id: string;
  stage: string;
  title?: string;
  position?: number;
  status: string;
  agent_profile_id?: string | null;
  agent_run_id?: string | null;
  attempt: number;
  summary?: string | null;
  error?: string | null;
  cost_usd: number;
  total_tokens: number;
  started_at?: string | null;
  finished_at?: string | null;
}

export interface PipelineRun {
  id: string;
  project_id: string;
  requirement_id: string;
  status: string;
  current_stage?: string | null;
  kind: "code" | "skill";
  template?: string | null;
  commit_sha?: string | null;
  auto_mode: boolean;
  error?: string | null;
  total_cost_usd: number;
  total_tokens: number;
  created_at: string;
  started_at?: string | null;
  finished_at?: string | null;
  stages: StageRun[];
}

export interface PipelineTemplateStep {
  name: string;
  title: string;
  skill: string;
  deliverable: string;
}

export interface PipelineTemplate {
  name: string;
  description: string;
  runner: string;
  tools: string;
  mcp: string;
  commit: boolean;
  result_status: string;
  steps: PipelineTemplateStep[];
  source: string;
  valid: boolean;
  error?: string | null;
}

export interface PipelineTemplateDetail extends PipelineTemplate {
  content: string;
  notes: string;
}

export interface SettingsResponse {
  values: Record<string, unknown>;
  sources: Record<string, string>;
  warnings: string[];
}

export interface OnboardingSuggested {
  username: string;
  full_name: string;
  email: string;
}

export interface OnboardingGiteaInfo {
  username: string;
  exists: boolean;
  full_name: string;
  email: string;
  ssh_key_count: number;
  error: string;
}

export interface OnboardingGitInfo {
  user_name: string;
  user_email: string;
  matches_gitea: boolean;
}

export interface OnboardingSshKey {
  path: string;
  type: string;
  comment: string;
  fingerprint: string;
  registered: boolean;
}

export interface OnboardingSshInfo {
  keys: OnboardingSshKey[];
  any_registered: boolean;
}

export interface OnboardingRagflowInfo {
  url: string;
  web_url: string;
  account_email: string;
  account_password_configured: boolean;
  api_key_configured: boolean;
  key_valid: boolean;
  healthy: boolean;
  error: string;
}

export interface KnowledgeDataset {
  id: string;
  name?: string;
  description?: string;
  document_count?: number;
  chunk_count?: number;
}

export interface KnowledgeStatus {
  url: string;
  web_url: string;
  configured: boolean;
  healthy: boolean;
  key_valid: boolean;
  dataset_count: number;
  error: string;
}

export interface OnboardingStatus {
  completed: boolean;
  os_user: string;
  suggested: OnboardingSuggested;
  gitea: OnboardingGiteaInfo;
  git: OnboardingGitInfo;
  ssh: OnboardingSshInfo;
  ragflow: OnboardingRagflowInfo;
  missing: string[];
}
